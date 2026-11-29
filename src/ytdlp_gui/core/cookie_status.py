# -*- coding: utf-8 -*-
"""
Cookie Status Tracker - Manages authentication and cookie file readiness states.
"""

import logging
import threading
from pathlib import Path
from typing import Optional

ANONYMOUS = "anonymous"
LOADED = "loaded"
ATTENTION = "attention"

COOKIE_STATUS_LABELS = {
    ANONYMOUS: "匿名免登入",
    LOADED: "Cookie 已載入",
    ATTENTION: "需登入或更新",
}

AUTH_FAILURE_CODES = {
    "YT_BOT_CHECK",
    "YT_LOGIN_REQUIRED",
    "YT_AGE_RESTRICTED",
    "COOKIE_INVALID",
}


class CookieStatusTracker:
    """Tracks cookie readiness and auth status for downloads."""

    def __init__(self, cookie_manager):
        self.logger = logging.getLogger(__name__)
        self.cookie_manager = cookie_manager
        self._lock = threading.Lock()
        self._status = ANONYMOUS
        self._auth_failed = False
        self._auth_failed_signature = None
        self.refresh()

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    def _find_cookie_file(self) -> Optional[Path]:
        if hasattr(self.cookie_manager, "find_cookie_file"):
            return self.cookie_manager.find_cookie_file()
        if hasattr(self.cookie_manager, "_get_cookie_file_paths"):
            paths = self.cookie_manager._get_cookie_file_paths()
            return paths[0] if paths else None
        return None

    def _get_current_signature(self, cookie_file: Optional[Path]) -> tuple:
        if cookie_file is None:
            return ("__none__", 0, 0)
        try:
            if not cookie_file.exists():
                return ("__none__", 0, 0)
            st = cookie_file.stat()
            return (str(cookie_file.resolve()), st.st_mtime_ns, st.st_size)
        except Exception:
            return (str(cookie_file), -1, -1)

    def _evaluate_file_status(self, cookie_file: Optional[Path]) -> str:
        if cookie_file is None:
            return ANONYMOUS
        try:
            if not cookie_file.exists():
                return ANONYMOUS
            st = cookie_file.stat()
            size = st.st_size
            if size == 0:
                return ATTENTION
            with open(cookie_file, "rb") as f:
                header = f.read(4096)
            if not header.strip():
                if size <= 4096:
                    return ATTENTION
                return LOADED
            return LOADED
        except Exception:
            return ATTENTION

    def refresh(self) -> bool:
        with self._lock:
            cookie_file = self._find_cookie_file()
            current_sig = self._get_current_signature(cookie_file)

            if self._auth_failed:
                if current_sig != self._auth_failed_signature:
                    self._auth_failed = False
                    self._auth_failed_signature = None

            if self._auth_failed:
                new_status = ATTENTION
            else:
                new_status = self._evaluate_file_status(cookie_file)

            changed = (new_status != self._status)
            self._status = new_status
            return changed

    def report_failure(self, code: str) -> bool:
        if code not in AUTH_FAILURE_CODES:
            return False
        with self._lock:
            cookie_file = self._find_cookie_file()
            self._auth_failed = True
            self._auth_failed_signature = self._get_current_signature(cookie_file)
            new_status = ATTENTION
            changed = (new_status != self._status)
            self._status = new_status
            return changed

    def report_success(self) -> bool:
        with self._lock:
            cookie_file = self._find_cookie_file()
            self._auth_failed = False
            self._auth_failed_signature = None
            new_status = self._evaluate_file_status(cookie_file)
            changed = (new_status != self._status)
            self._status = new_status
            return changed
