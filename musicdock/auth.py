"""本地账号、密码哈希与登录会话。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

COOKIE_NAME = "musicdock_session"
SESSION_TTL = 7 * 24 * 60 * 60
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL,
    username_key TEXT NOT NULL UNIQUE,
    nickname TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin', 'user')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);
"""


class DuplicateUsername(ValueError):
    """用户名已被占用。"""


class UserNotFound(ValueError):
    """用户不存在。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """用标准库 scrypt 生成带随机盐的慢哈希。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_text, r_text, p_text, salt_text, digest_text = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_text.encode("ascii"))
        expected = base64.urlsafe_b64decode(digest_text.encode("ascii"))
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_text),
            r=int(r_text),
            p=int(p_text),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError, MemoryError, OverflowError):
        return False


def normalize_username(raw: str) -> str:
    value = str(raw or "").strip()
    if not value:
        raise ValueError("用户名不能为空")
    if len(value) > 32:
        raise ValueError("用户名最多 32 个字符")
    if any(ch.isspace() or ch in "/\\" for ch in value) or any(ord(ch) < 32 for ch in value):
        raise ValueError("用户名不能包含空白或斜杠")
    return value


def normalize_nickname(raw: str) -> str:
    value = str(raw or "").strip()
    if not value:
        raise ValueError("昵称不能为空")
    if len(value) > 64:
        raise ValueError("昵称最多 64 个字符")
    return value


def validate_password(password: str) -> None:
    if not isinstance(password, str) or not password.strip():
        raise ValueError("密码不能为空")
    if len(password) < 8:
        raise ValueError("密码至少需要 8 位")


def public_user(user: dict[str, Any], *, include_id: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "username": user["username"],
        "nickname": user["nickname"],
        "role": user["role"],
    }
    if include_id:
        return {"id": user["id"], **data}
    return data


def cookie_secure() -> bool:
    return os.getenv("MUSICDOCK_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes", "on"}


class AuthStore:
    """users / sessions 表，与曲库共用同一个 SQLite 文件。"""

    def __init__(self, db_path: Path | str) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
        finally:
            conn.close()

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            conn.commit()

    def user_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS count FROM users").fetchone()
        return int(row["count"])

    def has_admin(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        return row is not None

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, nickname, role FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        key = str(username or "").strip().casefold()
        if not key:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id, username, nickname, password_hash, role, created_at "
                "FROM users WHERE username_key = ?",
                (key,),
            ).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, username, nickname, role FROM users ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_user(
        self,
        username: str,
        nickname: str,
        password: str,
        *,
        role: str = "user",
    ) -> dict[str, Any]:
        name = normalize_username(username)
        display = normalize_nickname(nickname)
        validate_password(password)
        if role not in {"admin", "user"}:
            raise ValueError("未知的角色")
        password_hash = hash_password(password)
        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    "INSERT INTO users "
                    "(username, username_key, nickname, password_hash, role, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (name, name.casefold(), display, password_hash, role, _now_iso()),
                )
                conn.commit()
                user_id = int(cursor.lastrowid)
        except sqlite3.IntegrityError as exc:
            raise DuplicateUsername("用户名已存在") from exc
        return self.get_user(user_id) or {}

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        row = self.get_user_by_username(username)
        if row is None or not verify_password(str(password or ""), row["password_hash"]):
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "nickname": row["nickname"],
            "role": row["role"],
        }

    def update_user(
        self,
        username: str,
        *,
        nickname: str | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        row = self.get_user_by_username(username)
        if row is None:
            raise UserNotFound("用户不存在")
        assignments: list[str] = []
        params: list[Any] = []
        password_changed = False
        if nickname is not None:
            assignments.append("nickname = ?")
            params.append(normalize_nickname(nickname))
        if password is not None and password != "":
            validate_password(password)
            assignments.append("password_hash = ?")
            params.append(hash_password(password))
            password_changed = True
        if not assignments:
            raise ValueError("请至少修改昵称或密码")
        params.append(row["id"])
        with self._connect() as conn:
            conn.execute(
                f"UPDATE users SET {', '.join(assignments)} WHERE id = ?",
                params,
            )
            if password_changed:
                conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
            conn.commit()
        return self.get_user(row["id"]) or {}

    def create_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT INTO sessions(token_hash, user_id, created_at, expires_at) "
                "VALUES (?, ?, ?, ?)",
                (_token_digest(token), user_id, now, now + SESSION_TTL),
            )
            conn.commit()
        return token

    def get_session_user(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        now = int(time.time())
        with self._connect() as conn:
            row = conn.execute(
                "SELECT u.id, u.username, u.nickname, u.role "
                "FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash = ? AND s.expires_at > ?",
                (_token_digest(token), now),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token: str | None) -> None:
        if not token:
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_digest(token),))
            conn.commit()

    def delete_sessions_for_user(self, user_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            conn.commit()


def bootstrap_admin(store: AuthStore) -> str | None:
    """空用户表时按环境变量建唯一管理员，返回登录页要显示的初始化提示。"""
    if store.user_count() > 0:
        return None
    username = (os.getenv("MUSICDOCK_ADMIN_USERNAME") or "").strip() or "admin"
    nickname = (os.getenv("MUSICDOCK_ADMIN_NICKNAME") or "").strip() or "管理员"
    password = os.getenv("MUSICDOCK_ADMIN_PASSWORD") or ""
    if not password:
        message = "尚未初始化管理员：请设置环境变量 MUSICDOCK_ADMIN_PASSWORD（至少 8 位）后重启服务。"
        logger.warning(message)
        return message
    try:
        store.create_user(username, nickname, password, role="admin")
    except ValueError as exc:
        message = f"尚未初始化管理员：{exc}"
        logger.warning(message)
        return message
    logger.info("已创建初始管理员：%s", username)
    return None
