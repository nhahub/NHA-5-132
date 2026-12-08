import logging
import os
from datetime import datetime
from io import BytesIO
from typing import Tuple

from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from app.config import settings

logger = logging.getLogger("awsp.storage")


def _get_s3_client():
    if not settings.s3_bucket:
        raise HTTPException(status_code=500, detail="S3_BUCKET must be configured when STORAGE_BACKEND=s3")
    import boto3

    kwargs = {}
    if settings.aws_region:
        kwargs["region_name"] = settings.aws_region
    return boto3.client("s3", **kwargs)


def _build_s3_key(filename: str) -> str:
    prefix = settings.s3_prefix.strip("/")
    return f"{prefix}/{filename}" if prefix else filename


def delete_file_safe(file_path: str) -> None:
    """Remove a file from disk if it exists, ignoring missing-file errors."""
    try:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
    except OSError:
        pass


def delete_evidence(storage_backend: str, file_path: str) -> None:
    """Delete an evidence object from the backend where it is stored."""
    if not file_path:
        return
    if storage_backend == "local":
        delete_file_safe(file_path)
        return
    if storage_backend == "s3":
        try:
            client = _get_s3_client()
            client.delete_object(Bucket=settings.s3_bucket, Key=file_path)
        except Exception as exc:
            logger.warning("Failed to delete S3 evidence %s: %s", file_path, exc)
        return
    logger.warning("Unsupported storage backend during delete: %s", storage_backend)


def save_evidence_bytes(incident_id: int, data: bytes, ext: str = ".jpg") -> Tuple[str, str, int]:
    """Save raw evidence bytes to configured storage backend and return (backend, path, size_bytes)."""
    safe_ext = (ext if ext.startswith(".") else f".{ext}").lower()
    if safe_ext not in settings.allowed_evidence_exts:
        raise HTTPException(status_code=400, detail=f"Unsupported evidence file extension: {safe_ext}")
    if len(data) > settings.max_evidence_bytes:
        raise HTTPException(status_code=413, detail="Evidence file exceeds maximum allowed size")

    filename = f"incident_{incident_id}_{int(datetime.utcnow().timestamp() * 1000)}{safe_ext}"

    if settings.storage_backend == "local":
        os.makedirs(settings.evidence_dir, exist_ok=True)
        dest_path = os.path.join(settings.evidence_dir, filename)
        with open(dest_path, "wb") as f:
            f.write(data)
        return "local", dest_path, len(data)

    if settings.storage_backend == "s3":
        client = _get_s3_client()
        key = _build_s3_key(filename)
        try:
            client.put_object(
                Bucket=settings.s3_bucket,
                Key=key,
                Body=data,
                ServerSideEncryption="AES256",
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to store evidence in S3: {exc}")
        return "s3", key, len(data)

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {settings.storage_backend}")


def save_evidence_upload(incident_id: int, upload: UploadFile) -> Tuple[str, str, str, int]:
    """Validate extension/size and save an uploaded evidence file."""
    ext = os.path.splitext(upload.filename or "")[1].lower()
    if ext not in settings.allowed_evidence_exts:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid evidence file type. Allowed: {', '.join(settings.allowed_evidence_exts)}",
        )

    filename = f"incident_{incident_id}_{int(datetime.utcnow().timestamp() * 1000)}{ext}"
    media_type = upload.content_type or "application/octet-stream"

    if settings.storage_backend == "local":
        os.makedirs(settings.evidence_dir, exist_ok=True)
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

        return "local", dest_path, media_type, total_bytes

    if settings.storage_backend == "s3":
        client = _get_s3_client()
        key = _build_s3_key(filename)
        buf = BytesIO()
        total_bytes = 0
        while True:
            chunk = upload.file.read(65536)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > settings.max_evidence_bytes:
                raise HTTPException(status_code=413, detail="Evidence file exceeds maximum allowed size")
            buf.write(chunk)
        try:
            client.put_object(
                Bucket=settings.s3_bucket,
                Key=key,
                Body=buf.getvalue(),
                ContentType=media_type,
                ServerSideEncryption="AES256",
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to store evidence in S3: {exc}")
        return "s3", key, media_type, total_bytes

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {settings.storage_backend}")


def serve_evidence_file(storage_backend: str, file_path: str, media_type: str):
    """Return a protected FileResponse (local) or presigned 302 RedirectResponse (s3)."""
    if storage_backend == "local":
        abs_base = os.path.abspath(settings.evidence_dir)
        abs_target = os.path.abspath(file_path)
        if not abs_target.startswith(abs_base) or not os.path.exists(abs_target):
            raise HTTPException(status_code=404, detail="Evidence file not found on disk")
        return FileResponse(abs_target, media_type=media_type or "application/octet-stream")

    if storage_backend == "s3":
        client = _get_s3_client()
        try:
            url = client.generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.s3_bucket, "Key": file_path},
                ExpiresIn=300,
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Failed to generate S3 evidence URL: {exc}")
        return RedirectResponse(url=url, status_code=302)

    raise HTTPException(status_code=500, detail=f"Unsupported storage backend: {storage_backend}")
