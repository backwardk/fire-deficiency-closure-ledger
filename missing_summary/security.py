from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError


SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
PASSWORD_HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2)
SESSION_COOKIE = "missing_summary_session"
SESSION_HOURS = 12


def now_iso() -> str:
    """返回带上海时区的高精度 ISO 时间，供并发版本校验使用。"""
    return datetime.now(SHANGHAI_TZ).isoformat(timespec="microseconds")


def expires_iso(hours: int = SESSION_HOURS) -> str:
    return (datetime.now(SHANGHAI_TZ) + timedelta(hours=hours)).isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return PASSWORD_HASHER.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def validate_password(password: str) -> None:
    if len(password) < 10:
        raise ValueError("密码至少需要 10 个字符。")
    if len(password) > 256:
        raise ValueError("密码不能超过 256 个字符。")
    if not any(char.isalpha() for char in password) or not any(char.isdigit() for char in password):
        raise ValueError("密码必须同时包含字母和数字。")


def random_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def cookie_token(headers: Any) -> str:
    raw = headers.get("Cookie", "")
    cookie = SimpleCookie()
    try:
        cookie.load(raw)
    except Exception:
        return ""
    morsel = cookie.get(SESSION_COOKIE)
    return morsel.value if morsel else ""


def session_cookie_header(token: str, max_age: int = SESSION_HOURS * 3600) -> str:
    return (
        f"{SESSION_COOKIE}={token}; Path=/; Max-Age={max_age}; "
        "HttpOnly; SameSite=Strict"
    )


def clear_session_cookie_header() -> str:
    return f"{SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"
