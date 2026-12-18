"""本地曲库：下载记录与设置，SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config
from .config import MUSIC_DIR

_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL,
    artists TEXT NOT NULL,
    album TEXT,
    quality TEXT,
    ext TEXT,
    path TEXT NOT NULL UNIQUE,
    size INTEGER DEFAULT 0,
    duration INTEGER DEFAULT 0,
    cover_url TEXT,
    provider TEXT,
    lyrics INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_created ON downloads(created_at DESC);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_DEFAULT_SETTINGS = {
    "save_dir": str(MUSIC_DIR),
    "concurrency": "2",
    "mirror_enabled": "1",
    "quality_pref": "lossless",
}


class Library:
    def __init__(self, db_path: Path | str | None = None) -> None:
        self.path = Path(db_path) if db_path is not None else Path(config.DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
        finally:
            conn.close()

    def init(self) -> None:
        with self._connect() as conn:
            conn.executescript(_SCHEMA)
            for key, value in _DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                    (key, value),
                )
            conn.commit()

    def add(
        self,
        *,
        uid: str,
        source: str,
        source_id: str,
        title: str,
        artists: list[str],
        album: str,
        quality: str,
        ext: str,
        path: Path,
        size: int,
        duration: int,
        cover_url: str,
        provider: str,
        lyrics: bool,
    ) -> dict[str, Any]:
        created_at = datetime.now().isoformat(timespec="seconds")
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO downloads
                (uid, source, source_id, title, artists, album, quality, ext,
                 path, size, duration, cover_url, provider, lyrics, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    source,
                    source_id,
                    title,
                    json.dumps(artists, ensure_ascii=False),
                    album,
                    quality,
                    ext,
                    str(path),
                    int(size),
                    int(duration),
                    cover_url,
                    provider,
                    1 if lyrics else 0,
                    created_at,
                ),
            )
            conn.commit()
            item_id = int(cursor.lastrowid)
        return self.get(item_id) or {}

    def get(self, item_id: int) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM downloads WHERE id = ?", (item_id,)).fetchone()
        return self._row(row)

    def list(self, limit: int = 200, query: str = "") -> list[dict[str, Any]]:
        sql = "SELECT * FROM downloads"
        params: list[Any] = []
        if query:
            sql += " WHERE title LIKE ? OR artists LIKE ? OR album LIKE ?"
            like = f"%{query}%"
            params.extend([like, like, like])
        sql += " ORDER BY datetime(created_at) DESC, id DESC LIMIT ?"
        params.append(max(1, min(limit, 1000)))
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row(row) for row in rows if row]

    def delete(self, item_id: int) -> dict[str, Any] | None:
        item = self.get(item_id)
        if not item:
            return None
        with self._connect() as conn:
            conn.execute("DELETE FROM downloads WHERE id = ?", (item_id,))
            conn.commit()
        return item

    def stats(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS count, COALESCE(SUM(size), 0) AS size FROM downloads"
            ).fetchone()
        return {"count": int(row["count"]), "size": int(row["size"])}

    def settings(self) -> dict[str, str]:
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        values = dict(_DEFAULT_SETTINGS)
        values.update({row["key"]: row["value"] for row in rows})
        return values

    def save_settings(self, updates: dict[str, str]) -> dict[str, str]:
        allowed = set(_DEFAULT_SETTINGS)
        with self._connect() as conn:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, str(value)),
                )
            conn.commit()
        return self.settings()

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        try:
            item["artists"] = json.loads(item.get("artists") or "[]")
        except json.JSONDecodeError:
            item["artists"] = [item.get("artists") or "未知艺术家"]
        item["artist_text"] = " / ".join(item["artists"])
        item["lyrics"] = bool(item.get("lyrics"))
        item["exists"] = Path(item["path"]).exists() if item.get("path") else False
        return item
