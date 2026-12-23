from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from typing import Any

from .db import get_setting
from .db import set_setting


SESSION_COOKIE = "lx_session"
PASSWORD_KEY = "admin_password_hash"


def validate_password(password: Any) -> str:
    if not isinstance(password, str):
        raise ValueError("口令格式不正确。")
    if len(password) < 10:
        raise ValueError("管理口令至少需要 10 个字符。")
    if len(password) > 256:
        raise ValueError("管理口令过长（最多 256 个字符）。")
    return password


def hash_password(password: str) -> str:
    password = validate_password(password)
    n, r, p = 2**14, 8, 1
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )
    return "scrypt${}${}${}${}${}".format(
        n,
        r,
        p,
        base64.urlsafe_b64encode(salt).decode("ascii"),
        base64.urlsafe_b64encode(digest).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    if not isinstance(password, str) or not stored:
        return False
    try:
        scheme, n_raw, r_raw, p_raw, salt_raw, digest_raw = stored.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n_raw), int(r_raw), int(p_raw)
        salt = base64.urlsafe_b64decode(salt_raw.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_raw.encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=64 * 1024 * 1024,
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def has_admin(conn) -> bool:
    return bool(get_setting(conn, PASSWORD_KEY))


def set_admin_password(conn, password: str) -> None:
    set_setting(conn, PASSWORD_KEY, hash_password(password))


def verify_admin_password(conn, password: str) -> bool:
    stored = get_setting(conn, PASSWORD_KEY)
    return bool(stored) and verify_password(password, stored)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, ttl_seconds: int) -> tuple[str, str, int]:
    now = int(time.time())
    expires_at = now + ttl_seconds
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    conn.execute(
        "INSERT INTO sessions(token_hash, csrf_token, created_at, expires_at, last_seen_at) "
        "VALUES(?, ?, ?, ?, ?)",
        (_token_hash(token), csrf, now, expires_at, now),
    )
    conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    return token, csrf, expires_at


def get_session(conn, token: str | None) -> dict[str, Any] | None:
    if not token or len(token) > 256:
        return None
    now = int(time.time())
    token_hash = _token_hash(token)
    row = conn.execute("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,)).fetchone()
    if row is None:
        return None
    if row["expires_at"] <= now:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        return None
    if now - int(row["last_seen_at"]) > 60:
        conn.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", (now, token_hash))
    return {
        "token_hash": token_hash,
        "csrf_token": row["csrf_token"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
    }


def delete_session(conn, token: str | None) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def delete_other_sessions(conn, keep_token_hash: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash <> ?", (keep_token_hash,))


def session_cookie(token: str, max_age: int, secure: bool) -> tuple[str, str]:
    parts = [
        f"{SESSION_COOKIE}={token}",
        "Path=/",
        "HttpOnly",
        "SameSite=Lax",
        f"Max-Age={max(0, int(max_age))}",
    ]
    if secure:
        parts.append("Secure")
    return ("Set-Cookie", "; ".join(parts))


class LoginLimiter:
    """Small in-memory shield: five bad passwords trigger a fifteen minute pause."""

    def __init__(self, max_failures: int = 5, window_seconds: int = 600, lock_seconds: int = 900):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def retry_after(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(key, 0.0)
            return max(0, int(until - now + 0.999)) if until > now else 0

    def register_failure(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            failures = self._failures.setdefault(key, deque())
            while failures and now - failures[0] > self.window_seconds:
                failures.popleft()
            failures.append(now)
            if len(failures) >= self.max_failures:
                self._locked_until[key] = now + self.lock_seconds
                failures.clear()
            if len(self._failures) > 2048:
                cutoff = now - self.window_seconds
                self._failures = {
                    k: v for k, v in self._failures.items() if v and v[-1] > cutoff
                }

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._locked_until.pop(key, None)
