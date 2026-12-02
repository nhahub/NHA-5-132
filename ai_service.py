import os
import time
from datetime import datetime

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

import cv2
import numpy as np
from ultralytics import YOLO

import db
import rules
from app.config import settings
from app.services import storage_service

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = settings.yolo_model_path


def generate_ai_video_stream(video_path: str, camera_id: int):
    """
    تشغيل نموذج YOLOv8n على الفيديو وبث الإطارات بصيغة MJPEG
    مع رسم المناطق المحظورة وتقييم القواعد السلوكية وحفظ صور الأدلة تلقائياً.
    """
    model = YOLO(MODEL_PATH)
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    if fps <= 0 or fps > 60:
        fps = 25.0
    frame_delay = 1.0 / fps

    last_rule_check = {}
    active_zones = []
    last_detections = []
    frame_idx = 0

    try:
        while True:
            loop_start = time.time()
            ret, frame = cap.read()
            if not ret:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue

            frame_idx += 1
            now_ts = time.time()

            # تحديث المناطق النشطة من قاعدة البيانات كل 15 إطار
            if frame_idx == 1 or frame_idx % 15 == 0:
                database = db.SessionLocal()
                try:
                    active_zones = (
                        database.query(db.RedZone)
                        .filter(db.RedZone.is_active == True)
                        .all()
                    )
                finally:
                    database.close()

            # اكتشاف وتتبع الأشخاص بالإعدادات المعتمدة من Stage 1.5
            stride = max(1, settings.frame_stride)
            if stride == 1 or frame_idx % stride == 1:
                results = model.track(
                    frame,
                    persist=True,
                    classes=[0],
                    conf=settings.yolo_conf,
                    iou=settings.yolo_iou,
                    imgsz=settings.yolo_imgsz,
                    tracker=settings.tracker_config,
                    verbose=False,
                )
                boxes = results[0].boxes
                new_detections = []
                if boxes is not None and len(boxes) > 0:
                    for idx, box in enumerate(boxes):
                        x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                        track_id = int(box.id[0].item()) if box.id is not None else (idx + 1)
                        cx = float((x1 + x2) / 2.0)
                        cy = float((y1 + y2) / 2.0)
                        in_restricted = any(
                            z.zone_type == "restricted" and rules.is_point_in_polygon(cx, cy, z.points)
                            for z in active_zones
                        )
                        new_detections.append((x1, y1, x2, y2, track_id, cx, cy, in_restricted))
                last_detections = new_detections

            annotated = frame.copy()

            # رسم المناطق المحظورة ومناطق البقاء
            for zone in active_zones:
                pts = np.array(zone.points, dtype=np.int32)
                if len(pts) >= 3:
                    color = (0, 0, 255) if zone.zone_type == "restricted" else (0, 165, 255)
                    overlay = annotated.copy()
                    cv2.fillPoly(overlay, [pts], color)
                    cv2.addWeighted(overlay, 0.22, annotated, 0.78, 0, annotated)
                    cv2.polylines(annotated, [pts], isClosed=True, color=color, thickness=2)
                    cv2.putText(
                        annotated,
                        f"{zone.name} ({zone.zone_type})",
                        (int(pts[0][0]), max(25, int(pts[0][1]) - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.6,
                        color,
                        2,
                    )

            person_count = len(last_detections)
            frame_alert = False
            pending_evidence = []

            for (x1, y1, x2, y2, track_id, cx, cy, in_restricted) in last_detections:
                box_color = (0, 0, 255) if in_restricted else (0, 220, 0)
                if in_restricted:
                    frame_alert = True

                cv2.rectangle(annotated, (x1, y1), (x2, y2), box_color, 2)
                cv2.circle(annotated, (int(cx), int(cy)), 4, box_color, -1)
                label = f"Person ID:{track_id}" + (" [RESTRICTED]" if in_restricted else "")
                cv2.putText(
                    annotated,
                    label,
                    (x1, max(20, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    box_color,
                    2,
                )

                # تقييم القواعد وحفظ سجل التتبع كل ثانية لكل شخص
                if now_ts - last_rule_check.get(track_id, 0) >= 1.0:
                    last_rule_check[track_id] = now_ts
                    pending_evidence.append((track_id, [cx, cy]))

            cv2.putText(
                annotated,
                f"AI YOLOv8n | People: {person_count}",
                (16, 32),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (255, 255, 255),
                2,
            )

            if frame_alert:
                cv2.putText(
                    annotated,
                    "WARNING: UNAUTHORIZED ZONE ENTRY!",
                    (16, 68),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.85,
                    (0, 0, 255),
                    3,
                )

            # حفظ التتبع وتقييم القواعد وإرفاق صورة الدليل عند حدوث مخالفة
            if pending_evidence:
                database = db.SessionLocal()
                try:
                    for track_id, pos in pending_evidence:
                        database.add(
                            db.TrackingLog(
                                camera_id=camera_id,
                                track_id=track_id,
                                position=pos,
                            )
                        )
                        database.commit()

                        alerts = rules.evaluate_tracking_rules(
                            database=database,
                            camera_id=camera_id,
                            track_id=track_id,
                            position=pos,
                        )
                        if alerts:
                            ok_jpg, jpg_buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 85])
                            if ok_jpg:
                                inc = (
                                    database.query(db.Incident)
                                    .filter(
                                        db.Incident.camera_id == camera_id,
                                        db.Incident.track_id == track_id,
                                        db.Incident.status == "open",
                                    )
                                    .order_by(db.Incident.id.desc())
                                    .first()
                                )
                                if inc:
                                    backend, path, size_bytes = storage_service.save_evidence_bytes(
                                        inc.id, jpg_buf.tobytes(), ".jpg"
                                    )
                                    ev_item = db.EvidenceItem(
                                        incident_id=inc.id,
                                        storage_backend=backend,
                                        file_path=path,
                                        media_type="image/jpeg",
                                        file_size_bytes=size_bytes,
                                    )
                                    database.add(ev_item)
                                    database.commit()
                                    database.refresh(ev_item)
                                    inc.evidence_path = f"/api/evidence/{ev_item.id}"
                                    database.commit()
                finally:
                    database.close()

            # تصغير إطار العرض قبل الضغط لتسريع البث للمتصفح
            h, w = annotated.shape[:2]
            if w > 854:
                new_h = int(h * (854 / w))
                annotated = cv2.resize(annotated, (854, new_h), interpolation=cv2.INTER_LINEAR)

            ok, buffer = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 60])
            if not ok:
                continue

            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + buffer.tobytes() + b"\r\n"
            )
            elapsed = time.time() - loop_start
            if elapsed < frame_delay:
                time.sleep(frame_delay - elapsed)
    finally:
        cap.release()
