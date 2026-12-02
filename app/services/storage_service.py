import os
from datetime import datetime
from typing import Tuple

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

from app.config import settings


def delete_file_safe(file_path: str) -> None:
    """Remove a file from disk if it exists, ignoring missing-file errors."""
    try:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
    except OSError:
        pass


def save_evidence_bytes(incident_id: int, data: bytes, ext: str = ".jpg") -> Tuple[str, str, int]:
    """Save raw evidence bytes to configured storage backend and return (backend, path, size_bytes)."""
    safe_ext = (ext if ext.startswith(".") else f".{ext}").lower()
    if safe_ext not in settings.allowed_evidence_exts:
        raise HTTPException(status_code=400, detail=f"Unsupported evidence file extension: {safe_ext}")
    if len(data) > settings.max_evidence_bytes:
        raise HTTPException(status_code=413, detail="Evidence file exceeds maximum allowed size")

    os.makedirs(settings.evidence_dir, exist_ok=True)
    filename = f"incident_{incident_id}_{int(datetime.utcnow().timestamp() * 1000)}{safe_ext}"

    if settings.storage_backend == "local":
        dest_path = os.path.join(settings.evidence_dir, filename)
        with open(dest_path, "wb") as f:
            f.write(data)
        return "local", dest_path, len(data)

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {settings.storage_backend}")


def save_evidence_upload(incident_id: int, upload: UploadFile) -> Tuple[str, str, str, int]:
    """Validate extension/size and save an uploaded evidence file."""
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext not in settings.allowed_evidence_exts:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid evidence file type. Allowed: {', '.join(settings.allowed_evidence_exts)}",
        )

    os.makedirs(settings.evidence_dir, exist_ok=True)
    filename = f"incident_{incident_id}_{int(datetime.utcnow().timestamp() * 1000)}{ext}"

    if settings.storage_backend == "local":
        dest_path = os.path.join(settings.evidence_dir, filename)
        total_bytes = 0
        try:
            with open(dest_path, "wb") as buffer:
                while True:
                    chunk = upload.file.read(65536)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > settings.max_evidence_bytes:
                        raise HTTPException(status_code=413, detail="Evidence file exceeds maximum allowed size")
                    buffer.write(chunk)
        except HTTPException:
            delete_file_safe(dest_path)
            raise
        except Exception as exc:
            delete_file_safe(dest_path)
            raise HTTPException(status_code=500, detail=f"Failed to store evidence: {exc}")

        media_type = upload.content_type or "application/octet-stream"
        return "local", dest_path, media_type, total_bytes

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {settings.storage_backend}")


def serve_evidence_file(storage_backend: str, file_path: str, media_type: str) -> FileResponse:
    """Return a protected FileResponse for a stored evidence item."""
    if storage_backend == "local":
        abs_base = os.path.abspath(settings.evidence_dir)
        abs_target = os.path.abspath(file_path)
        if not abs_target.startswith(abs_base) or not os.path.exists(abs_target):
            raise HTTPException(status_code=404, detail="Evidence file not found on disk")
        return FileResponse(abs_target, media_type=media_type or "application/octet-stream")

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {storage_backend}")
