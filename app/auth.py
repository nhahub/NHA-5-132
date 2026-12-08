import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

import db
from app.config import settings

SESSION_COOKIE_NAME = "awsp_session"
CSRF_COOKIE_NAME = "awsp_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

_RUNTIME_SECRET = secrets.token_urlsafe(32)
# NOTE: In-memory per-IP login rate limiter; requires a single Uvicorn worker (--workers 1)
# so all requests share this process's state.
_FAILED_LOGINS: Dict[str, Deque[float]] = defaultdict(deque)

ROLE_LEVELS = {
    "security": 1,
    "supervisor": 2,
    "admin": 3,
    "owner": 4,
}


def _get_jwt_secret() -> bytes:
    secret = settings.jwt_secret.strip()
    if not secret or secret.startswith("replace-with"):
        if settings.app_env != "local":
            raise RuntimeError("JWT_SECRET must be configured in non-local environments")
        return _RUNTIME_SECRET.encode("utf-8")
    return secret.encode("utf-8")


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256."""
    salt_hex = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 100_000)
    return f"pbkdf2_sha256${salt_hex}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a PBKDF2-HMAC-SHA256 hash."""
    try:
        algo, salt_hex, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 100_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def check_login_rate_limit(client_ip: str) -> None:
    """Enforce per-IP login rate limiting."""
    now = time.time()
    window = settings.login_rate_limit_window_sec
    q = _FAILED_LOGINS[client_ip]
    while q and (now - q[0]) > window:
        q.popleft()
    if len(q) >= settings.login_rate_limit_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please wait and try again.",
        )


def record_failed_login(client_ip: str) -> None:
    _FAILED_LOGINS[client_ip].append(time.time())


def clear_login_failures(client_ip: str) -> None:
    _FAILED_LOGINS.pop(client_ip, None)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(username: str, role: str = "owner") -> str:
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode("utf-8"))
    now = int(time.time())
    payload_dict = {
        "sub": username,
        "role": role,
        "iat": now,
        "exp": now + settings.jwt_expire_minutes * 60,
    }
    payload = _b64url_encode(json.dumps(payload_dict).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid token format")
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Invalid signature")
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def set_auth_cookies(response: Response, jwt_token: str) -> str:
    """Set HttpOnly session cookie and readable CSRF double-submit cookie."""
    csrf_token = secrets.token_urlsafe(32)
    is_secure = settings.cookie_secure
    max_age = settings.jwt_expire_minutes * 60
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=jwt_token,
        httponly=True,
        samesite="lax",
        secure=is_secure,
        max_age=max_age,
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        httponly=False,
        samesite="lax",
        secure=is_secure,
        max_age=max_age,
        path="/",
    )
    return csrf_token


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")


def ensure_default_owner(database: Session) -> None:
    """Ensure the primary Owner account (id=1 / admin_username) exists and holds the owner role."""
    existing = database.query(db.User).filter(db.User.id == 1).first()
    if not existing:
        existing = database.query(db.User).filter(db.User.username == settings.admin_username).first()

    if existing:
        if existing.role != "owner":
            existing.role = "owner"
            database.commit()
        return

    pw_hash = settings.admin_password_hash.strip()
    if not pw_hash or pw_hash.startswith("replace-with"):
        if settings.app_env != "local":
            raise RuntimeError("ADMIN_PASSWORD_HASH must be set in non-local environments")
        pw_hash = hash_password(secrets.token_urlsafe(24))

    owner_user = db.User(
        username=settings.admin_username,
        password_hash=pw_hash,
        role="owner",
        is_active=True,
    )
    database.add(owner_user)
    database.commit()


def get_current_user(
    request: Request,
    database: Session = Depends(db.get_db),
) -> db.User:
    """Authenticate via Authorization: Bearer header or HttpOnly session cookie (with CSRF check)."""
    auth_header = request.headers.get("Authorization", "")
    raw_token = None
    used_cookie = False

    if auth_header.startswith("Bearer "):
        raw_token = auth_header[7:].strip()
    elif SESSION_COOKIE_NAME in request.cookies:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
        used_cookie = True

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if used_cookie and request.method in ("POST", "PUT", "PATCH", "DELETE"):
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME, "")
        csrf_header = request.headers.get(CSRF_HEADER_NAME, "")
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF token missing or invalid",
            )

    payload = decode_access_token(raw_token)
    username = payload.get("sub")
    user = database.query(db.User).filter(db.User.username == username, db.User.is_active == True).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    return user


def require_owner(current_user: db.User = Depends(get_current_user)) -> db.User:
    if current_user.role != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner privileges required")
    return current_user


def require_admin_or_owner(current_user: db.User = Depends(get_current_user)) -> db.User:
    if ROLE_LEVELS.get(current_user.role, 0) < ROLE_LEVELS["admin"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin or Owner privileges required")
    return current_user
