"""Core API, auth, rate-limit, config validation, and local storage tests."""

import importlib
import io
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from starlette.datastructures import UploadFile

from app.config import Settings, validate_settings


@pytest.fixture(scope="module")
def app_client(tmp_path_factory):
    """Create a FastAPI TestClient backed by an isolated temporary SQLite database."""
    tmp_dir: Path = tmp_path_factory.mktemp("awsp_test")
    db_file = tmp_dir / "test_awsp.db"
    evidence_dir = tmp_dir / "evidence_files"
    videos_dir = tmp_dir / "uploaded_videos"

    os.environ["APP_ENV"] = "local"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    os.environ["EVIDENCE_DIR"] = str(evidence_dir)
    os.environ["UPLOADED_VIDEOS_DIR"] = str(videos_dir)
    os.environ["STORAGE_BACKEND"] = "local"
    os.environ["ADMIN_USERNAME"] = "testadmin"
    os.environ["JWT_SECRET"] = "test-secret-key-at-least-32-chars-long"

    from app.auth import hash_password

    os.environ["ADMIN_PASSWORD_HASH"] = hash_password("TestPass123456!")

    for mod in ("app.config", "db", "app.auth", "app.services.storage_service", "main"):
        if mod in sys.modules:
            importlib.reload(sys.modules[mod])

    import main

    with TestClient(main.app) as client:
        yield client, main


def test_health_ok(app_client):
    client, _ = app_client
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_health_db_failure_returns_503(app_client, monkeypatch):
    client, main = app_client

    class BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise RuntimeError("DB down")

        def close(self):
            pass

    def broken_get_db():
        yield BrokenSession()

    main.app.dependency_overrides[main.db.get_db] = broken_get_db
    try:
        resp = client.get("/health")
        assert resp.status_code == 503
        assert resp.json()["status"] == "error"
    finally:
        main.app.dependency_overrides.pop(main.db.get_db, None)


def test_login_success_failure_and_rate_limit(app_client):
    client, main = app_client
    main.auth._FAILED_LOGINS.clear()

    # Failure
    bad = client.post("/api/auth/login", json={"username": "testadmin", "password": "wrong"})
    assert bad.status_code == 401

    # Success resets failure counter
    ok = client.post("/api/auth/login", json={"username": "testadmin", "password": "TestPass123456!"})
    assert ok.status_code == 200
    assert ok.json()["username"] == "testadmin"
    assert "access_token" in ok.json()

    # Trigger rate limit (default 5 attempts)
    for _ in range(5):
        r = client.post("/api/auth/login", json={"username": "testadmin", "password": "wrong"})
        assert r.status_code == 401

    limited = client.post("/api/auth/login", json={"username": "testadmin", "password": "wrong"})
    assert limited.status_code == 429
    main.auth._FAILED_LOGINS.clear()


def test_validate_settings_fails_fast_in_production():
    bad_cfg = Settings(
        app_env="production",
        database_url="sqlite:///./awsp_factory.db",
        jwt_secret="short",
        admin_password_hash="",
    )
    with pytest.raises(RuntimeError) as exc_info:
        validate_settings(bad_cfg)
    msg = str(exc_info.value)
    assert "JWT_SECRET" in msg
    assert "ADMIN_PASSWORD_HASH" in msg
    assert "DATABASE_URL" in msg

    good_cfg = Settings(
        app_env="production",
        database_url="postgresql+psycopg2://user:pass@localhost:5432/awsp",
        jwt_secret="a" * 32,
        admin_password_hash="pbkdf2_sha256$00112233445566778899aabbccddeeff$deadbeef",
    )
    validate_settings(good_cfg)


def test_storage_service_local_backend(app_client, tmp_path):
    _, main = app_client
    storage = main.storage_service

    # Save raw bytes
    backend, path, size = storage.save_evidence_bytes(42, b"fake-jpeg-bytes", ".jpg")
    assert backend == "local"
    assert size == len(b"fake-jpeg-bytes")
    assert os.path.exists(path)

    # Serve file
    resp = storage.serve_evidence_file("local", path, "image/jpeg")
    assert resp.status_code == 200

    # Path traversal blocked
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")
    with pytest.raises(main.HTTPException) as exc:
        storage.serve_evidence_file("local", str(outside), "text/plain")
    assert exc.value.status_code == 404

    # Delete evidence
    storage.delete_evidence("local", path)
    assert not os.path.exists(path)

    # Save upload
    upload = UploadFile(filename="clip.jpg", file=io.BytesIO(b"upload-bytes"))
    u_backend, u_path, _mt, u_size = storage.save_evidence_upload(43, upload)
    assert u_backend == "local"
    assert u_size == len(b"upload-bytes")
    assert os.path.exists(u_path)
    storage.delete_evidence("local", u_path)
    assert not os.path.exists(u_path)
