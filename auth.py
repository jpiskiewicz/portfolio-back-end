#!/usr/bin/env python3

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import jsonify, request
from pwdlib import PasswordHash

from db import exec_query

password_hasher = PasswordHash.recommended()
SESSION_TTL_DAYS = 7
COOKIE_NAME = "admin_session"


def bootstrap_admin():
    existing = exec_query("SELECT id FROM admin_users WHERE id = 1", one=True)
    if existing:
        return
    password_hash = os.environ.get("ADMIN_PASSWORD_HASH")
    if not password_hash:
        print("ADMIN_PASSWORD_HASH is not set; admin login will return 503 until it is.")
        return
    username = os.environ.get("ADMIN_USERNAME", "admin")
    exec_query(
        """
        INSERT INTO admin_users (id, username, password_hash, created_at)
        VALUES (1, %s, %s, NOW())
        """,
        (username, password_hash),
        write=True,
    )


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _secure_cookie() -> bool:
    if os.environ.get("FLASK_ENV") == "development":
        return False
    origin = os.environ.get("ADMIN_ORIGIN", "")
    if origin.startswith("http://"):
        return False
    return True


def set_session_cookie(resp, token: str):
    resp.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=_secure_cookie(),
        samesite="Lax",
        path="/",
        max_age=SESSION_TTL_DAYS * 24 * 3600,
    )


def clear_session_cookie(resp):
    resp.set_cookie(
        COOKIE_NAME,
        "",
        httponly=True,
        secure=_secure_cookie(),
        samesite="Lax",
        path="/",
        max_age=0,
    )


def client_ip() -> str | None:
    return request.headers.get("X-Real-IP") or request.remote_addr


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(days=SESSION_TTL_DAYS)
    exec_query(
        """
        INSERT INTO sessions (token_hash, user_id, created_at, expires_at, ip, user_agent)
        VALUES (%s, %s, NOW(), %s, %s, %s)
        """,
        (
            hash_token(token),
            user_id,
            expires.strftime("%Y-%m-%d %H:%M:%S"),
            client_ip(),
            (request.headers.get("User-Agent") or "")[:255],
        ),
        write=True,
    )
    return token


def load_session():
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    row = exec_query(
        """
        SELECT s.token_hash, s.user_id, s.expires_at, u.username
        FROM sessions s
        JOIN admin_users u ON u.id = s.user_id
        WHERE s.token_hash = %s
        """,
        (hash_token(token),),
        one=True,
    )
    if not row:
        return None
    expires = row["expires_at"]
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    if expires <= now:
        exec_query("DELETE FROM sessions WHERE token_hash = %s", (row["token_hash"],), write=True)
        return None
    if expires - now < timedelta(hours=24):
        new_exp = now + timedelta(days=SESSION_TTL_DAYS)
        exec_query(
            "UPDATE sessions SET expires_at = %s WHERE token_hash = %s",
            (new_exp.strftime("%Y-%m-%d %H:%M:%S"), row["token_hash"]),
            write=True,
        )
    return {"username": row["username"], "user_id": row["user_id"], "token_hash": row["token_hash"]}


def csrf_ok() -> bool:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True
    allowed = {
        os.environ.get("ADMIN_ORIGIN", "https://admin.piskiewicz.org").rstrip("/"),
        "http://admin.localhost:5173",
        "https://admin.piskiewicz.org",
    }
    origin = request.headers.get("Origin")
    referer = request.headers.get("Referer")
    if origin:
        return origin.rstrip("/") in allowed
    if referer:
        return any(referer.startswith(a + "/") or referer.rstrip("/") == a for a in allowed)
    return False


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not os.environ.get("ADMIN_PASSWORD_HASH"):
            return jsonify({"error": "admin not configured"}), 503
        if not csrf_ok():
            return jsonify({"error": "csrf"}), 403
        session = load_session()
        if not session:
            return jsonify({"error": "unauthorized"}), 401
        request.admin = session
        return fn(*args, **kwargs)

    return wrapper


class RateLimiter:
    def __init__(self, limit: int, window_s: int):
        self.limit = limit
        self.window_s = window_s
        self.hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> bool:
        now = time_now()
        bucket = [t for t in self.hits.get(key, []) if now - t < self.window_s]
        if len(bucket) >= self.limit:
            self.hits[key] = bucket
            return False
        bucket.append(now)
        self.hits[key] = bucket
        return True


def time_now() -> float:
    return datetime.now(timezone.utc).timestamp()


login_limiter = RateLimiter(5, 15 * 60)
message_limiter = RateLimiter(5, 15 * 60)
