import glob
import os
import shutil
from datetime import datetime, timedelta
from typing import List, Optional
from fastapi import FastAPI, Depends, HTTPException, Request, Response, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

import db
import schemas
import rules
import ai_service
from app import auth
from app.config import BASE_DIR, settings, validate_settings
from app.logging_config import setup_logging
from app.services import audit_service, storage_service

logger = setup_logging()
validate_settings()

db.Base.metadata.create_all(bind=db.engine)
os.makedirs(settings.evidence_dir, exist_ok=True)
os.makedirs(settings.uploaded_videos_dir, exist_ok=True)
logger.info("AWSP application initialized (env=%s, storage=%s)", settings.app_env, settings.storage_backend)


def load_runtime_settings(database: Session) -> None:
    rows = database.query(db.SystemSetting).all()
    for row in rows:
        if row.key == "yolo_conf":
            settings.yolo_conf = float(row.value)
        elif row.key == "yolo_iou":
            settings.yolo_iou = float(row.value)
        elif row.key == "yolo_imgsz":
            settings.yolo_imgsz = int(row.value)
        elif row.key == "frame_stride":
            settings.frame_stride = int(row.value)
        elif row.key == "inactivity_threshold_sec":
            settings.inactivity_threshold_sec = int(row.value)
        elif row.key == "jitter_tolerance_px":
            settings.jitter_tolerance_px = float(row.value)


def seed_default_data():
    database = db.SessionLocal()
    try:
        auth.ensure_default_owner(database)
        load_runtime_settings(database)
        cam = database.query(db.CamStatus).filter(db.CamStatus.id == 1).first()
        if not cam:
            cam = db.CamStatus(id=1, name="Main Camera", status="online", last_heartbeat=datetime.utcnow())
            database.add(cam)
            database.commit()
            if not settings.database_url.startswith("sqlite"):
                database.execute(
                    text("SELECT setval(pg_get_serial_sequence('cam_status', 'id'), COALESCE((SELECT MAX(id) FROM cam_status), 1))")
                )
                database.commit()

        default_path = os.path.join("aitrackingsystem", "aitrackingsystem", "video.mp4")
        if os.path.exists(default_path) and database.query(db.VideoSource).count() == 0:
            database.add(
                db.VideoSource(
                    name="فيديو المصنع الافتراضي (video.mp4)",
                    file_path=default_path,
                    camera_id=1,
                )
            )
            database.commit()
    finally:
        database.close()


seed_default_data()

app = FastAPI(title="AWSP - Worker Tracking & Behavioral Analytics API")

_cors_origins = ["*"] if settings.app_env == "local" else settings.cors_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _get_client_ip(request: Request) -> str:
    """Resolve client IP, trusting X-Forwarded-For only behind Nginx in non-local environments."""
    if settings.app_env != "local":
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
    return request.client.host if request.client else "unknown"


@app.get("/")
def health_check():
    return {"status": "online", "service": "AWSP Backend API"}


@app.get("/health")
def health(database: Session = Depends(db.get_db)):
    try:
        database.execute(text("SELECT 1"))
        return {"status": "ok", "db": "ok"}
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error", "db": "error"})


@app.get("/dashboard")
def serve_dashboard():
    return FileResponse(os.path.join(BASE_DIR, "dashboard.html"))


# ================= 0. المصادقة =================
@app.post("/api/auth/login", response_model=schemas.TokenResponse)
def login(
    data: schemas.LoginRequest,
    request: Request,
    response: Response,
    database: Session = Depends(db.get_db),
):
    client_ip = _get_client_ip(request)
    auth.check_login_rate_limit(client_ip)

    user = database.query(db.User).filter(db.User.username == data.username, db.User.is_active == True).first()
    if not user or not auth.verify_password(data.password, user.password_hash):
        auth.record_failed_login(client_ip)
        raise HTTPException(status_code=401, detail="Invalid username or password")

    auth.clear_login_failures(client_ip)
    token = auth.create_access_token(username=user.username, role=user.role)
    auth.set_auth_cookies(response, token)
    return schemas.TokenResponse(access_token=token, username=user.username, role=user.role)


@app.post("/api/auth/logout")
def logout(response: Response, current_user: db.User = Depends(auth.get_current_user)):
    auth.clear_auth_cookies(response)
    return {"message": "Logged out"}


@app.get("/api/auth/me", response_model=schemas.UserResponse)
def get_me(current_user: db.User = Depends(auth.get_current_user)):
    return current_user


@app.post("/api/auth/change-password")
def change_password(
    data: schemas.ChangePasswordRequest,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    if not auth.verify_password(data.current_password, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if len(data.new_password) < 4:
        raise HTTPException(status_code=400, detail="New password must be at least 4 characters")
    current_user.password_hash = auth.hash_password(data.new_password)
    database.commit()
    audit_service.log_action(database, current_user, "change_password", "user", current_user.id)
    return {"message": "Password changed successfully"}


# ================= 0.5 إدارة المستخدمين والصلاحيات =================
@app.get("/api/users", response_model=List[schemas.UserResponse])
def list_users(
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    return database.query(db.User).order_by(db.User.id.asc()).all()


@app.post("/api/users", response_model=schemas.UserResponse)
def create_user(
    data: schemas.UserCreate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    if data.role not in ("admin", "supervisor", "security"):
        raise HTTPException(status_code=400, detail="Invalid role. Allowed: admin, supervisor, security")
    if data.role == "admin" and current_user.role != "owner":
        raise HTTPException(status_code=403, detail="Only the Owner can create admin users")
    if database.query(db.User).filter(db.User.username == data.username).first():
        raise HTTPException(status_code=409, detail="Username already exists")

    user = db.User(
        username=data.username,
        password_hash=auth.hash_password(data.password),
        role=data.role,
        is_active=True,
    )
    database.add(user)
    database.commit()
    database.refresh(user)
    audit_service.log_action(database, current_user, "create_user", "user", user.id, f"role={user.role}")
    return user


@app.patch("/api/users/{user_id}", response_model=schemas.UserResponse)
def update_user(
    user_id: int,
    data: schemas.UserUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    target = database.query(db.User).filter(db.User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if target.role == "owner":
        if current_user.role != "owner":
            raise HTTPException(status_code=403, detail="Cannot modify the Owner account")
        if data.is_active is False or (data.role is not None and data.role != "owner"):
            raise HTTPException(status_code=403, detail="Owner account cannot be deactivated or downgraded")

    if data.role is not None and target.role != "owner":
        if data.role not in ("admin", "supervisor", "security"):
            raise HTTPException(status_code=400, detail="Invalid role")
        if data.role == "admin" and current_user.role != "owner":
            raise HTTPException(status_code=403, detail="Only the Owner can assign admin role")
        target.role = data.role

    if data.is_active is not None and target.role != "owner":
        target.is_active = data.is_active

    if data.password:
        target.password_hash = auth.hash_password(data.password)

    database.commit()
    database.refresh(target)
    audit_service.log_action(database, current_user, "update_user", "user", target.id, f"role={target.role},active={target.is_active}")
    return target


@app.delete("/api/users/{user_id}")
def delete_user(
    user_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    target = database.query(db.User).filter(db.User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.role == "owner":
        raise HTTPException(status_code=403, detail="Owner account cannot be deleted")
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own active session account")
    database.delete(target)
    database.commit()
    audit_service.log_action(database, current_user, "delete_user", "user", user_id)
    return {"message": "User deleted"}


# ================= 1. الكاميرات =================
@app.post("/api/cameras/heartbeat")
def camera_heartbeat(
    data: schemas.CameraHeartbeat,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    cam = database.query(db.CamStatus).filter(db.CamStatus.id == data.camera_id).first()
    if not cam:
        cam = db.CamStatus(id=data.camera_id, name=data.name, status=data.status, last_heartbeat=datetime.utcnow())
        database.add(cam)
    else:
        cam.status = data.status
        cam.last_heartbeat = datetime.utcnow()
    database.commit()
    return {"message": "Camera status updated", "camera_id": data.camera_id}


@app.get("/api/cameras")
def list_cameras(
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    cameras = database.query(db.CamStatus).all()
    now = datetime.utcnow()
    for cam in cameras:
        if cam.last_heartbeat and (now - cam.last_heartbeat) > timedelta(seconds=30):
            cam.status = "offline"
    database.commit()
    for cam in cameras:
        database.refresh(cam)
    return cameras


@app.post("/api/cameras", response_model=schemas.CameraResponse)
def create_camera(
    data: schemas.CameraCreate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    cam = db.CamStatus(name=data.name, status=data.status, is_enabled=data.is_enabled)
    database.add(cam)
    database.commit()
    database.refresh(cam)
    audit_service.log_action(database, current_user, "create_camera", "camera", cam.id, f"name={cam.name}")
    return cam


@app.patch("/api/cameras/{camera_id}", response_model=schemas.CameraResponse)
def update_camera(
    camera_id: int,
    data: schemas.CameraUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    cam = database.query(db.CamStatus).filter(db.CamStatus.id == camera_id).first()
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")
    if data.name is not None:
        cam.name = data.name
    if data.status is not None:
        cam.status = data.status
    if data.is_enabled is not None:
        cam.is_enabled = data.is_enabled
    database.commit()
    database.refresh(cam)
    audit_service.log_action(database, current_user, "update_camera", "camera", cam.id, f"enabled={cam.is_enabled}")
    return cam


@app.delete("/api/cameras/{camera_id}")
def delete_camera(
    camera_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    cam = database.query(db.CamStatus).filter(db.CamStatus.id == camera_id).first()
    if not cam:
        raise HTTPException(status_code=404, detail="Camera not found")
    has_refs = (
        database.query(db.Incident).filter(db.Incident.camera_id == camera_id).first()
        or database.query(db.VideoSource).filter(db.VideoSource.camera_id == camera_id).first()
        or database.query(db.TrackingLog).filter(db.TrackingLog.camera_id == camera_id).first()
    )
    if has_refs:
        raise HTTPException(
            status_code=409,
            detail="Camera has historical records; disable it via PATCH /api/cameras/{id} instead.",
        )
    database.delete(cam)
    database.commit()
    audit_service.log_action(database, current_user, "delete_camera", "camera", camera_id)
    return {"message": "Camera deleted"}


# ================= 2. المناطق المحظورة =================
@app.post("/api/zones", response_model=schemas.ZoneResponse)
def create_zone(
    zone: schemas.ZoneCreate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    new_zone = db.RedZone(**zone.model_dump())
    database.add(new_zone)
    database.commit()
    database.refresh(new_zone)
    audit_service.log_action(database, current_user, "create_zone", "zone", new_zone.id, f"name={new_zone.name}")
    return new_zone


@app.get("/api/zones", response_model=List[schemas.ZoneResponse])
def get_zones(
    include_inactive: bool = False,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    q = database.query(db.RedZone)
    if not include_inactive:
        q = q.filter(db.RedZone.is_active == True)
    return q.all()


@app.patch("/api/zones/{zone_id}", response_model=schemas.ZoneResponse)
def update_zone(
    zone_id: int,
    data: schemas.ZoneUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    zone = database.query(db.RedZone).filter(db.RedZone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")
    for field, val in data.model_dump(exclude_unset=True).items():
        setattr(zone, field, val)
    database.commit()
    database.refresh(zone)
    audit_service.log_action(database, current_user, "update_zone", "zone", zone.id, f"active={zone.is_active}")
    return zone


@app.delete("/api/zones/{zone_id}")
def delete_zone(
    zone_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    zone = database.query(db.RedZone).filter(db.RedZone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")
    zone.is_active = False
    database.commit()
    audit_service.log_action(database, current_user, "disable_zone", "zone", zone_id)
    return {"message": "Zone disabled"}


# ================= 3. التتبع =================
@app.post("/api/tracking")
def log_tracking(
    track: schemas.TrackingCreate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    record = db.TrackingLog(**track.model_dump())
    database.add(record)
    database.commit()

    alerts = rules.evaluate_tracking_rules(
        database=database,
        camera_id=track.camera_id,
        track_id=track.track_id,
        position=track.position,
    )
    return {"status": "logged", "triggered_alerts": alerts}


# ================= 4. الحوادث والأدلة =================
@app.post("/api/incidents", response_model=schemas.IncidentResponse)
def create_incident(
    incident: schemas.IncidentCreate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    new_incident = db.Incident(**incident.model_dump())
    database.add(new_incident)
    database.commit()
    database.refresh(new_incident)
    return new_incident


@app.post("/api/incidents/{incident_id}/evidence")
def upload_evidence(
    incident_id: int,
    file: UploadFile = File(...),
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    incident = database.query(db.Incident).filter(db.Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    backend, path, media_type, size_bytes = storage_service.save_evidence_upload(incident_id, file)
    try:
        ev_item = db.EvidenceItem(
            incident_id=incident_id,
            storage_backend=backend,
            file_path=path,
            media_type=media_type,
            file_size_bytes=size_bytes,
        )
        database.add(ev_item)
        database.commit()
        database.refresh(ev_item)

        incident.evidence_path = f"/api/evidence/{ev_item.id}"
        database.commit()
    except Exception:
        database.rollback()
        storage_service.delete_evidence(backend, path)
        raise

    return {
        "message": "Evidence uploaded",
        "evidence_id": ev_item.id,
        "evidence_url": incident.evidence_path,
    }


@app.get("/api/evidence/{evidence_id}")
def get_evidence(
    evidence_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    ev = database.query(db.EvidenceItem).filter(db.EvidenceItem.id == evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evidence item not found")
    return storage_service.serve_evidence_file(ev.storage_backend, ev.file_path, ev.media_type)


@app.delete("/api/evidence/{evidence_id}")
def delete_evidence(
    evidence_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    ev = database.query(db.EvidenceItem).filter(db.EvidenceItem.id == evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evidence item not found")
    inc = database.query(db.Incident).filter(db.Incident.id == ev.incident_id).first()
    backend = ev.storage_backend
    file_path = ev.file_path
    database.delete(ev)
    database.commit()
    storage_service.delete_evidence(backend, file_path)
    if inc:
        remaining = database.query(db.EvidenceItem).filter(db.EvidenceItem.incident_id == inc.id).order_by(db.EvidenceItem.id.desc()).first()
        inc.evidence_path = f"/api/evidence/{remaining.id}" if remaining else None
        database.commit()
    audit_service.log_action(database, current_user, "delete_evidence", "evidence", evidence_id)
    return {"message": "Evidence deleted"}


@app.get("/api/incidents", response_model=List[schemas.IncidentResponse])
def get_incidents(
    status: Optional[str] = None,
    event_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    query = database.query(db.Incident)
    if status:
        query = query.filter(db.Incident.status == status)
    if event_type:
        query = query.filter(db.Incident.event_type == event_type)
    if date_from:
        try:
            query = query.filter(db.Incident.timestamp >= datetime.fromisoformat(date_from))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from format (use ISO YYYY-MM-DD)")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
            if len(date_to) == 10:
                dt_to = dt_to + timedelta(days=1)
            query = query.filter(db.Incident.timestamp < dt_to)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to format (use ISO YYYY-MM-DD)")
    return query.order_by(db.Incident.id.desc()).all()


@app.patch("/api/incidents/{incident_id}", response_model=schemas.IncidentResponse)
def update_incident_status(
    incident_id: int,
    data: schemas.IncidentUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    if data.status not in ("open", "acknowledged", "resolved", "closed"):
        raise HTTPException(status_code=400, detail="Invalid status. Allowed: open, acknowledged, resolved, closed")
    incident = database.query(db.Incident).filter(db.Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    incident.status = data.status
    database.commit()
    database.refresh(incident)
    audit_service.log_action(database, current_user, "update_incident_status", "incident", incident_id, f"status={data.status}")
    return incident


@app.patch("/api/incidents/{incident_id}/resolve")
def resolve_incident(
    incident_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    incident = database.query(db.Incident).filter(db.Incident.id == incident_id).first()
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    incident.status = "resolved"
    database.commit()
    audit_service.log_action(database, current_user, "resolve_incident", "incident", incident_id)
    return {"message": "Incident marked as resolved"}


# ================= 5. الفيديوهات والتحليل بالذكاء الاصطناعي =================
@app.get("/api/videos", response_model=List[schemas.VideoResponse])
def list_videos(
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    return database.query(db.VideoSource).order_by(db.VideoSource.id.desc()).all()


@app.post("/api/videos/upload", response_model=schemas.VideoResponse)
def upload_video(
    file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    camera_id: int = Form(1),
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in settings.allowed_video_exts:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid video file type. Allowed: {', '.join(settings.allowed_video_exts)}",
        )

    cam = database.query(db.CamStatus).filter(db.CamStatus.id == camera_id).first()
    if not cam:
        cam = db.CamStatus(id=camera_id, name=f"Camera {camera_id}", status="online", last_heartbeat=datetime.utcnow())
        database.add(cam)
        database.commit()

    safe_name = f"video_{int(datetime.utcnow().timestamp())}_{os.path.basename(file.filename)}"
    if not safe_name.lower().endswith(ext):
        safe_name += ext
    dest_path = os.path.join(settings.uploaded_videos_dir, safe_name)

    total_bytes = 0
    try:
        with open(dest_path, "wb") as buffer:
            while True:
                chunk = file.file.read(65536)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > settings.max_video_bytes:
                    raise HTTPException(status_code=413, detail="Video file exceeds maximum allowed size")
                buffer.write(chunk)
    except HTTPException:
        storage_service.delete_file_safe(dest_path)
        raise
    except Exception as exc:
        storage_service.delete_file_safe(dest_path)
        raise HTTPException(status_code=500, detail=f"Failed to save video: {exc}")

    try:
        video = db.VideoSource(
            name=name or file.filename,
            file_path=dest_path,
            camera_id=camera_id,
        )
        database.add(video)
        database.commit()
        database.refresh(video)
    except Exception:
        database.rollback()
        storage_service.delete_file_safe(dest_path)
        raise
    return video


@app.get("/api/videos/{video_id}/file")
def get_video_file(
    video_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    video = database.query(db.VideoSource).filter(db.VideoSource.id == video_id).first()
    if not video or not os.path.exists(video.file_path):
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(video.file_path, media_type="video/mp4")


@app.get("/api/videos/{video_id}/stream")
def stream_ai_video(
    video_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.get_current_user),
):
    video = database.query(db.VideoSource).filter(db.VideoSource.id == video_id).first()
    if not video or not os.path.exists(video.file_path):
        raise HTTPException(status_code=404, detail="Video not found")
    return StreamingResponse(
        ai_service.generate_ai_video_stream(video.file_path, video.camera_id),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.patch("/api/videos/{video_id}", response_model=schemas.VideoResponse)
def update_video(
    video_id: int,
    data: schemas.VideoUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    video = database.query(db.VideoSource).filter(db.VideoSource.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if data.name is not None:
        video.name = data.name
    if data.camera_id is not None:
        cam = database.query(db.CamStatus).filter(db.CamStatus.id == data.camera_id).first()
        if not cam:
            raise HTTPException(status_code=404, detail="Target camera not found")
        video.camera_id = data.camera_id
    database.commit()
    database.refresh(video)
    audit_service.log_action(database, current_user, "update_video", "video", video_id)
    return video


@app.delete("/api/videos/{video_id}")
def delete_video(
    video_id: int,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    video = database.query(db.VideoSource).filter(db.VideoSource.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")
    if video.file_path.startswith(settings.uploaded_videos_dir) and os.path.exists(video.file_path):
        os.remove(video.file_path)
    database.delete(video)
    database.commit()
    audit_service.log_action(database, current_user, "delete_video", "video", video_id)
    return {"message": "Video deleted"}


# ================= 6. إعدادات النظام وحالة السيرفر وسجل التدقيق =================
@app.get("/api/settings")
def get_system_settings(
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    return {
        "yolo_conf": settings.yolo_conf,
        "yolo_iou": settings.yolo_iou,
        "yolo_imgsz": settings.yolo_imgsz,
        "frame_stride": settings.frame_stride,
        "inactivity_threshold_sec": settings.inactivity_threshold_sec,
        "jitter_tolerance_px": settings.jitter_tolerance_px,
    }


@app.patch("/api/settings")
def update_system_settings(
    data: schemas.SystemSettingsUpdate,
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_owner),
):
    updates = data.model_dump(exclude_unset=True)
    for k, v in updates.items():
        setattr(settings, k, v)
        row = database.query(db.SystemSetting).filter(db.SystemSetting.key == k).first()
        if row:
            row.value = str(v)
        else:
            database.add(db.SystemSetting(key=k, value=str(v)))
    database.commit()
    audit_service.log_action(database, current_user, "update_system_settings", "settings", "global", str(updates))
    return get_system_settings(current_user)


@app.get("/api/system/status")
def get_system_status(
    database: Session = Depends(db.get_db),
    current_user: db.User = Depends(auth.require_admin_or_owner),
):
    db_integrity = "unknown"
    try:
        if settings.database_url.startswith("sqlite"):
            db_integrity = database.execute(text("PRAGMA integrity_check")).fetchone()[0]
        else:
            database.execute(text("SELECT 1"))
            db_integrity = "ok"
    except Exception:
        db_integrity = "error"

    backup_files = sorted(glob.glob(os.path.join(BASE_DIR, "backups", "*.db")))
    cameras = database.query(db.CamStatus).all()
    online_cams = sum(1 for c in cameras if c.status == "online")
    logs = database.query(db.AuditLog).order_by(db.AuditLog.id.desc()).limit(30).all()

    return {
        "status": "online",
        "app_env": settings.app_env,
        "storage_backend": settings.storage_backend,
        "db_integrity": db_integrity,
        "backup_count": len(backup_files),
        "latest_backup": os.path.basename(backup_files[-1]) if backup_files else None,
        "cameras_total": len(cameras),
        "cameras_online": online_cams,
        "audit_logs": [schemas.AuditLogResponse.model_validate(l).model_dump() for l in logs],
    }
