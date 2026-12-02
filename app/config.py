import os
from dataclasses import dataclass
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Load .env.local first for local development, then fall back to .env
_env_local = os.path.join(BASE_DIR, ".env.local")
_env_default = os.path.join(BASE_DIR, ".env")
if os.path.exists(_env_local):
    load_dotenv(_env_local, override=False)
elif os.path.exists(_env_default):
    load_dotenv(_env_default, override=False)


@dataclass
class Settings:
    app_env: str = os.getenv("APP_ENV", "local")
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./awsp_factory.db")

    storage_backend: str = os.getenv("STORAGE_BACKEND", "local")
    evidence_dir: str = os.getenv("EVIDENCE_DIR", "evidence_files")
    uploaded_videos_dir: str = os.getenv("UPLOADED_VIDEOS_DIR", "uploaded_videos")
    max_evidence_bytes: int = int(os.getenv("MAX_EVIDENCE_BYTES", str(15 * 1024 * 1024)))
    max_video_bytes: int = int(os.getenv("MAX_VIDEO_BYTES", str(250 * 1024 * 1024)))
    allowed_evidence_exts: tuple = (".jpg", ".jpeg", ".png", ".webp", ".mp4")
    allowed_video_exts: tuple = (".mp4", ".avi", ".mov", ".mkv")
    login_rate_limit_attempts: int = int(os.getenv("LOGIN_RATE_LIMIT_ATTEMPTS", "5"))
    login_rate_limit_window_sec: int = int(os.getenv("LOGIN_RATE_LIMIT_WINDOW_SEC", "60"))

    inactivity_threshold_sec: int = int(os.getenv("INACTIVITY_THRESHOLD_SEC", "60"))
    jitter_tolerance_px: float = float(os.getenv("JITTER_TOLERANCE_PX", "5.0"))
    occlusion_grace_sec: float = float(os.getenv("OCCLUSION_GRACE_SEC", "3.0"))

    # Vision & tracking settings (Stage 1.5 Phase B)
    yolo_model_path: str = os.getenv(
        "YOLO_MODEL_PATH",
        os.path.join(BASE_DIR, "aitrackingsystem", "aitrackingsystem", "yolov8n.pt"),
    )
    yolo_conf: float = float(os.getenv("YOLO_CONF", "0.25"))
    yolo_iou: float = float(os.getenv("YOLO_IOU", "0.55"))
    yolo_imgsz: int = int(os.getenv("YOLO_IMGSZ", "960"))
    frame_stride: int = int(os.getenv("FRAME_STRIDE", "1"))
    tracker_config: str = os.getenv(
        "TRACKER_CONFIG",
        os.path.join(BASE_DIR, "configs", "trackers", "bytetrack_factory.yaml"),
    )
    enable_clahe: bool = os.getenv("ENABLE_CLAHE", "false").lower() == "true"

    admin_username: str = os.getenv("ADMIN_USERNAME", "admin")
    admin_password_hash: str = os.getenv("ADMIN_PASSWORD_HASH", "")
    jwt_secret: str = os.getenv("JWT_SECRET", "")
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "480"))


settings = Settings()
