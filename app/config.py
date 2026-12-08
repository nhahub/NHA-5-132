import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Load env files in priority order; override=False ensures real OS/systemd env vars always win.
_env_candidates = []
_custom_env_file = os.getenv("ENV_FILE", "").strip()
if _custom_env_file:
    _env_candidates.append(_custom_env_file)
_env_candidates.extend(
    [
        os.path.join(BASE_DIR, ".env.aws"),
        os.path.join(BASE_DIR, ".env.local"),
        os.path.join(BASE_DIR, ".env"),
    ]
)
for _env_path in _env_candidates:
    if os.path.exists(_env_path):
        load_dotenv(_env_path, override=False)


def _parse_cors_origins(raw: str) -> List[str]:
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _parse_cookie_secure(app_env: str) -> bool:
    raw = os.getenv("COOKIE_SECURE", "").strip().lower()
    if raw:
        return raw in ("1", "true", "yes", "on")
    return app_env != "local"


def _default_yolo_model_path() -> str:
    env_val = os.getenv("YOLO_MODEL_PATH", "").strip()
    if env_val:
        return env_val
    candidate = os.path.join(BASE_DIR, "models", "yolov8n.pt")
    if os.path.exists(candidate):
        return candidate
    return "yolov8n.pt"


@dataclass
class Settings:
    app_env: str = os.getenv("APP_ENV", "local")
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./awsp_factory.db")

    storage_backend: str = os.getenv("STORAGE_BACKEND", "local")
    evidence_dir: str = os.getenv("EVIDENCE_DIR", "evidence_files")
    uploaded_videos_dir: str = os.getenv("UPLOADED_VIDEOS_DIR", "uploaded_videos")
    s3_bucket: str = os.getenv("S3_BUCKET", "")
    s3_prefix: str = os.getenv("S3_PREFIX", "evidence/")
    aws_region: str = os.getenv("AWS_REGION", "")

    cors_origins: List[str] = field(default_factory=lambda: _parse_cors_origins(os.getenv("CORS_ORIGINS", "")))
    cookie_secure: bool = field(default_factory=lambda: _parse_cookie_secure(os.getenv("APP_ENV", "local")))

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
    yolo_model_path: str = field(default_factory=_default_yolo_model_path)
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


def validate_settings(cfg: Settings | None = None) -> None:
    """Fail fast in non-local environments if critical production settings are missing or unsafe."""
    target = cfg or settings
    if target.app_env == "local":
        return

    errors = []
    jwt = target.jwt_secret.strip()
    if not jwt or jwt.startswith("replace-with") or jwt.lower() in ("changeme", "change_me", "secret"):
        errors.append("JWT_SECRET must be set to a strong non-placeholder value in non-local environments.")
    elif len(jwt) < 32:
        errors.append("JWT_SECRET must be at least 32 characters long in non-local environments.")

    pw_hash = target.admin_password_hash.strip()
    if not pw_hash or pw_hash.startswith("replace-with"):
        errors.append("ADMIN_PASSWORD_HASH must be set in non-local environments.")

    if target.database_url.strip().lower().startswith("sqlite"):
        errors.append("DATABASE_URL must point to PostgreSQL (not sqlite) in non-local environments.")

    if errors:
        raise RuntimeError("Invalid production configuration:\n- " + "\n- ".join(errors))


settings = Settings()
