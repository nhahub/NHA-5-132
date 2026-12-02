from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime


class CameraHeartbeat(BaseModel):
    camera_id: int
    name: Optional[str] = "Main Camera"
    status: str = "online"


class CameraCreate(BaseModel):
    name: str
    status: str = "offline"
    is_enabled: bool = True


class CameraUpdate(BaseModel):
    name: Optional[str] = None
    status: Optional[str] = None
    is_enabled: Optional[bool] = None


class CameraResponse(BaseModel):
    id: int
    name: str
    status: str
    is_enabled: bool
    last_heartbeat: Optional[datetime] = None

    class Config:
        from_attributes = True


class ZoneCreate(BaseModel):
    name: str
    zone_type: str
    points: List[List[float]]
    max_dwell_seconds: Optional[int] = 60


class ZoneUpdate(BaseModel):
    name: Optional[str] = None
    zone_type: Optional[str] = None
    points: Optional[List[List[float]]] = None
    max_dwell_seconds: Optional[int] = None
    is_active: Optional[bool] = None


class ZoneResponse(ZoneCreate):
    id: int
    is_active: bool

    class Config:
        from_attributes = True


class TrackingCreate(BaseModel):
    camera_id: int
    track_id: int
    position: List[float]


class IncidentCreate(BaseModel):
    camera_id: int
    zone_id: Optional[int] = None
    track_id: Optional[int] = None
    event_type: str


class EvidenceItemResponse(BaseModel):
    id: int
    incident_id: int
    storage_backend: str
    media_type: str
    file_size_bytes: Optional[int] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class IncidentResponse(IncidentCreate):
    id: int
    status: str
    evidence_path: Optional[str] = None
    timestamp: Optional[datetime] = None
    evidence_items: List[EvidenceItemResponse] = []

    class Config:
        from_attributes = True


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str
    role: str


class UserResponse(BaseModel):
    id: int
    username: str
    role: str
    is_active: bool

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    username: str
    password: str
    role: str = "security"


class UserUpdate(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None
    password: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class IncidentUpdate(BaseModel):
    status: str


class VideoUpdate(BaseModel):
    name: Optional[str] = None
    camera_id: Optional[int] = None


class SystemSettingsUpdate(BaseModel):
    yolo_conf: Optional[float] = None
    yolo_iou: Optional[float] = None
    yolo_imgsz: Optional[int] = None
    frame_stride: Optional[int] = None
    inactivity_threshold_sec: Optional[int] = None
    jitter_tolerance_px: Optional[float] = None


class AuditLogResponse(BaseModel):
    id: int
    actor_user_id: Optional[int] = None
    actor_username: Optional[str] = None
    action: str
    target_type: Optional[str] = None
    target_id: Optional[str] = None
    details: Optional[str] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class VideoResponse(BaseModel):
    id: int
    name: str
    file_path: str
    camera_id: int
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True
        