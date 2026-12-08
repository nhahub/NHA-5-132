import os
os.environ["SQLALCHEMY_NO_CYTHON"] = "1"

from datetime import datetime
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    create_engine,
    event,
    true,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from app.config import settings

DATABASE_URL = settings.database_url

if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(DATABASE_URL)

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=1800,
        pool_size=5,
        max_overflow=5,
    )
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()


class CamStatus(Base):
    __tablename__ = "cam_status"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    status = Column(String, default="offline")
    is_enabled = Column(Boolean, default=True, nullable=False, server_default=true())
    last_heartbeat = Column(DateTime, nullable=True)


class RedZone(Base):
    __tablename__ = "red_zone"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    zone_type = Column(String, nullable=False)
    points = Column(JSON, nullable=False)
    max_dwell_seconds = Column(Integer, nullable=True)
    is_active = Column(Boolean, default=True)


class TrackingLog(Base):
    __tablename__ = "tracking_logs"
    id = Column(Integer, primary_key=True)
    camera_id = Column(Integer, ForeignKey("cam_status.id"), nullable=False)
    track_id = Column(Integer, nullable=False)
    position = Column(JSON, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)


class Incident(Base):
    __tablename__ = "incidents"
    id = Column(Integer, primary_key=True)
    camera_id = Column(Integer, ForeignKey("cam_status.id"), nullable=False)
    zone_id = Column(Integer, ForeignKey("red_zone.id"), nullable=True)
    track_id = Column(Integer, nullable=True)
    event_type = Column(String, nullable=False)
    status = Column(String, default="open")
    evidence_path = Column(String, nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow)
    evidence_items = relationship("EvidenceItem", back_populates="incident", cascade="all, delete-orphan")


class EvidenceItem(Base):
    __tablename__ = "evidence_items"
    id = Column(Integer, primary_key=True)
    incident_id = Column(Integer, ForeignKey("incidents.id"), nullable=False, index=True)
    storage_backend = Column(String, default="local", nullable=False)
    file_path = Column(String, nullable=False)
    media_type = Column(String, default="image/jpeg", nullable=False)
    file_size_bytes = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    incident = relationship("Incident", back_populates="evidence_items")


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False, index=True)
    password_hash = Column(String, nullable=False)
    role = Column(String, default="admin", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key = Column(String, primary_key=True)
    value = Column(String, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id = Column(Integer, primary_key=True)
    actor_user_id = Column(Integer, nullable=True)
    actor_username = Column(String, nullable=True)
    action = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=True)
    target_id = Column(String, nullable=True)
    details = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class VideoSource(Base):
    __tablename__ = "video_sources"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    file_path = Column(String, nullable=False)
    camera_id = Column(Integer, ForeignKey("cam_status.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)


if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    print("Tables created in DB_aws!")

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        