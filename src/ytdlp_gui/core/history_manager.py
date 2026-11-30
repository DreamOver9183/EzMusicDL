# -*- coding: utf-8 -*-
"""
Download history in <app_root>/data/download_history.db.

The table only ever gains nullable columns, so older program versions keep working with it. When the
file cannot be used, history is switched off and downloads go on without it.
"""

import json
import logging
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .input_classifier import classify_youtube_input

SCHEMA_VERSION = 1
BACKUP_NAME = "download_history.backup.db"
_NEW_COLUMNS = ("video_id", "saved_filepath", "audio_format", "uploader")
_FORMAT_BY_EXTENSION = {"mp3": "mp3_320", "m4a": "m4a", "opus": "opus"}


@dataclass(frozen=True)
class HistoryRecord:
    id: str
    url: str
    title: str
    status: str
    video_id: str
    audio_format: str
    uploader: str
    output_path: str
    saved_filepath: str
    error_message: str
    updated_at: float


_FIELDS = (
    "id, url, title, status, video_id, audio_format, uploader, output_path, saved_filepath, error_message, updated_at"
)


def _record(row: Tuple) -> HistoryRecord:
    values = [value if value is not None else "" for value in row[:-1]]
    return HistoryRecord(*(str(v) for v in values), float(row[-1] or 0))


def video_id_of(url: str) -> str:
    try:
        return classify_youtube_input(url or "").video_id or ""
    except Exception:
        return ""


def _format_of(format_info: Optional[str]) -> str:
    """Format key of an old row, which only knows the file extension."""
    try:
        info = json.loads(format_info) if format_info else {}
        return _FORMAT_BY_EXTENSION.get(str(info.get("audio_format", "")), "")
    except (ValueError, AttributeError):
        return ""


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class HistoryManager:
    """All methods may be called on any thread. None of them raises."""

    def __init__(self, settings_manager):
        self.logger = logging.getLogger(__name__)
        self.settings_manager = settings_manager
        self.db_path: Path = settings_manager.settings_dir / "download_history.db"
        # One writer at a time inside this program; another program version may hold the file too
        self._lock = threading.Lock()
        self.available = False
        self.init_database()

    def _connect(self):
        return closing(sqlite3.connect(self.db_path, timeout=5.0))

    def init_database(self) -> None:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self._connect() as conn:
                self._upgrade(conn)
            self.available = True
        except Exception as e:
            # Nothing was changed: the upgrade is one transaction
            self.available = False
            self.logger.error("下載紀錄無法使用，下載不受影響: %s: %s", type(e).__name__, e)

    def _upgrade(self, conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            # A newer program made it; newer columns are nullable, so it can be used as it is
            return
        existing = {row[1] for row in conn.execute("PRAGMA table_info(downloads)")}
        missing = [name for name in _NEW_COLUMNS if name not in existing]
        if existing and missing:
            self._backup(conn)
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    id TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT, status TEXT NOT NULL,
                    format_info TEXT, output_path TEXT, file_size INTEGER, downloaded_bytes INTEGER,
                    progress REAL, error_message TEXT, created_at REAL NOT NULL, completed_at REAL,
                    updated_at REAL NOT NULL
                )
                """
            )
            for name in missing:
                conn.execute(f"ALTER TABLE downloads ADD COLUMN {name} TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_created_at ON downloads(created_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_downloads_video_id ON downloads(video_id)")
            # Also rows that an older program version wrote since the last start
            rows = conn.execute("SELECT id, url, format_info FROM downloads WHERE video_id IS NULL").fetchall()
            conn.executemany(
                "UPDATE downloads SET video_id = ?, audio_format = COALESCE(audio_format, ?) WHERE id = ?",
                [(video_id_of(url), _format_of(info), row_id) for row_id, url, info in rows],
            )
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise

    def _backup(self, conn: sqlite3.Connection) -> None:
        """Copy of the file as the older program left it. An existing copy is never replaced."""
        target = self.db_path.with_name(BACKUP_NAME)
        if target.exists():
            return
        with closing(sqlite3.connect(target)) as copy:
            conn.backup(copy)

    def _run(self, what: str, default: Any, action) -> Any:
        if not self.available:
            return default
        try:
            with self._lock, self._connect() as conn:
                result = action(conn)
                conn.commit()
                return result
        except Exception as e:
            self.logger.error("%s失敗: %s: %s", what, type(e).__name__, e)
            return default

    # -- writing ------------------------------------------------------------------------------

    def add_download(self, item) -> None:
        values = (
            item.id,
            item.url,
            item.title,
            item.status.value,
            json.dumps(item.format_info) if item.format_info else None,
            item.output_path,
            item.total_bytes,
            item.downloaded_bytes,
            item.progress,
            item.error_message,
            item.created_at,
            item.completed_at,
            time.time(),
            video_id_of(item.url),
            item.saved_filepath,
            item.audio_format or _FORMAT_BY_EXTENSION["mp3"],
            item.uploader,
        )
        self._run(
            "寫入下載紀錄",
            None,
            lambda conn: conn.execute(
                "INSERT OR REPLACE INTO downloads (id, url, title, status, format_info, output_path, file_size, "
                "downloaded_bytes, progress, error_message, created_at, completed_at, updated_at, video_id, "
                f"saved_filepath, audio_format, uploader) VALUES ({', '.join('?' * len(values))})",
                values,
            ),
        )

    def delete(self, ids: Iterable[str]) -> int:
        """Remove records. Music files are never touched."""
        rows = [(record_id,) for record_id in ids]
        return self._run(
            "移除下載紀錄",
            0,
            lambda conn: conn.executemany("DELETE FROM downloads WHERE id = ?", rows).rowcount if rows else 0,
        )

    def clear(self) -> bool:
        """Remove every record. Music files are never touched."""
        return self._run("清除下載紀錄", False, lambda conn: conn.execute("DELETE FROM downloads") is not None)

    # -- reading ------------------------------------------------------------------------------

    def find_completed(self, video_ids: Iterable[str]) -> List[HistoryRecord]:
        """Completed downloads of these videos, newest first."""
        wanted = sorted({v for v in video_ids if v})

        def query(conn):
            found: List[HistoryRecord] = []
            for start in range(0, len(wanted), 500):
                part = wanted[start : start + 500]
                sql = (
                    f"SELECT {_FIELDS} FROM downloads WHERE status = 'completed' "
                    f"AND video_id IN ({', '.join('?' * len(part))})"
                )
                found.extend(_record(row) for row in conn.execute(sql, part))
            return sorted(found, key=lambda r: -r.updated_at)

        return self._run("查詢下載紀錄", [], query)

    def search(
        self, text: str = "", status: str = "", limit: int = 200, offset: int = 0
    ) -> Optional[Tuple[List[HistoryRecord], int]]:
        """Records (newest first) whose title or uploader contains every word, and their total number."""
        conditions, values = ["status IN ('completed', 'failed')"], []
        if status:
            conditions.append("status = ?")
            values.append(status)
        for word in text.split():
            conditions.append("(title LIKE ? ESCAPE '\\' OR uploader LIKE ? ESCAPE '\\')")
            values.extend([_like(word)] * 2)
        where = " AND ".join(conditions)

        def query(conn):
            total = conn.execute(f"SELECT COUNT(*) FROM downloads WHERE {where}", values).fetchone()[0]
            rows = conn.execute(
                f"SELECT {_FIELDS} FROM downloads WHERE {where} ORDER BY updated_at DESC, id LIMIT ? OFFSET ?",
                [*values, limit, offset],
            ).fetchall()
            return [_record(row) for row in rows], total

        return self._run("讀取下載紀錄", None, query)

    def describe(self) -> Dict[str, Any]:
        return {"available": self.available}
