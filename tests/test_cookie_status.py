# -*- coding: utf-8 -*-
"""
Tests for CookieStatusTracker and DownloadManager cookie status integration.
Offline tests - no real network or real yt-dlp calls.
"""

import builtins
import logging
import os
from pathlib import Path
import threading
import time

import pytest

from ytdlp_gui.core import ytdlp_wrapper
from ytdlp_gui.core.cookie_manager import CookieManager
from ytdlp_gui.core.cookie_status import (
    ANONYMOUS,
    ATTENTION,
    AUTH_FAILURE_CODES,
    COOKIE_STATUS_LABELS,
    LOADED,
    CookieStatusTracker,
)
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.settings_manager import SettingsManager


class DummyCookieManager:
    def __init__(self, path: Path = None):
        self._path = path

    def find_cookie_file(self):
        return self._path if (self._path is not None and self._path.exists()) else None


def test_constants_and_labels():
    assert ANONYMOUS == "anonymous"
    assert LOADED == "loaded"
    assert ATTENTION == "attention"
    assert COOKIE_STATUS_LABELS[ANONYMOUS] == "匿名免登入"
    assert COOKIE_STATUS_LABELS[LOADED] == "Cookie 已載入"
    assert COOKIE_STATUS_LABELS[ATTENTION] == "需登入或更新"
    assert "YT_BOT_CHECK" in AUTH_FAILURE_CODES
    assert "YT_LOGIN_REQUIRED" in AUTH_FAILURE_CODES
    assert "YT_AGE_RESTRICTED" in AUTH_FAILURE_CODES
    assert "COOKIE_INVALID" in AUTH_FAILURE_CODES


def test_file_evaluation_states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # 1. No file -> ANONYMOUS
    no_file_cm = DummyCookieManager(None)
    tracker = CookieStatusTracker(no_file_cm)
    assert tracker.status == ANONYMOUS

    non_existent_file = tmp_path / "does_not_exist.txt"
    missing_cm = DummyCookieManager(non_existent_file)
    tracker_missing = CookieStatusTracker(missing_cm)
    assert tracker_missing.status == ANONYMOUS

    # 2. Empty file (size 0) -> ATTENTION
    empty_file = tmp_path / "empty_cookies.txt"
    empty_file.write_bytes(b"")
    empty_cm = DummyCookieManager(empty_file)
    tracker_empty = CookieStatusTracker(empty_cm)
    assert tracker_empty.status == ATTENTION

    # 3. Content is only whitespace -> ATTENTION
    whitespace_file = tmp_path / "ws_cookies.txt"
    whitespace_file.write_bytes(b"   \r\n\t  \n  ")
    ws_cm = DummyCookieManager(whitespace_file)
    tracker_ws = CookieStatusTracker(ws_cm)
    assert tracker_ws.status == ATTENTION

    # 4. File > 4096 bytes with whitespace header -> LOADED ("檔案大於 4096 且開頭全空白視為非空白")
    large_ws_file = tmp_path / "large_ws.txt"
    large_ws_file.write_bytes(b" " * 5000)
    large_cm = DummyCookieManager(large_ws_file)
    tracker_large = CookieStatusTracker(large_cm)
    assert tracker_large.status == LOADED

    # 5. Unreadable file (PermissionError on open) -> ATTENTION
    unreadable_file = tmp_path / "unreadable.txt"
    unreadable_file.write_bytes(b"# Netscape HTTP Cookie File\nexample.com\tTRUE\t/\tFALSE\t0\tname\tval\n")
    orig_open = builtins.open

    def mock_open(file, *args, **kwargs):
        if str(file) == str(unreadable_file):
            raise PermissionError("Access denied simulated")
        return orig_open(file, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(builtins, "open", mock_open)
        unreadable_cm = DummyCookieManager(unreadable_file)
        tracker_unreadable = CookieStatusTracker(unreadable_cm)
        assert tracker_unreadable.status == ATTENTION

    # 6. Valid file with content -> LOADED
    valid_file = tmp_path / "valid_cookies.txt"
    valid_file.write_bytes(b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tsome_value\n")
    valid_cm = DummyCookieManager(valid_file)
    tracker_valid = CookieStatusTracker(valid_cm)
    assert tracker_valid.status == LOADED


def test_auth_failure_codes_and_other_codes(tmp_path: Path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_bytes(b"# Netscape HTTP Cookie File\nvalid_content\n")
    cm = DummyCookieManager(cookie_file)

    for code in ["YT_BOT_CHECK", "YT_LOGIN_REQUIRED", "YT_AGE_RESTRICTED", "COOKIE_INVALID"]:
        tracker = CookieStatusTracker(cm)
        assert tracker.status == LOADED
        changed = tracker.report_failure(code)
        assert changed is True
        assert tracker.status == ATTENTION

    # Other codes (network, 404, etc.) must not set flag
    for code in ["NETWORK_ERROR", "HTTP_404", "PARSER_ERROR", "UNKNOWN"]:
        tracker = CookieStatusTracker(cm)
        assert tracker.status == LOADED
        changed = tracker.report_failure(code)
        assert changed is False
        assert tracker.status == LOADED


def test_report_success_clears_flag(tmp_path: Path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_bytes(b"cookie_data_here")
    cm = DummyCookieManager(cookie_file)
    tracker = CookieStatusTracker(cm)

    tracker.report_failure("YT_BOT_CHECK")
    assert tracker.status == ATTENTION

    changed = tracker.report_success()
    assert changed is True
    assert tracker.status == LOADED


def test_mtime_or_size_change_clears_flag_on_refresh(tmp_path: Path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_bytes(b"initial_cookie_content")
    cm = DummyCookieManager(cookie_file)
    tracker = CookieStatusTracker(cm)
    assert tracker.status == LOADED

    tracker.report_failure("YT_LOGIN_REQUIRED")
    assert tracker.status == ATTENTION

    # Refresh without file change keeps ATTENTION
    changed = tracker.refresh()
    assert changed is False
    assert tracker.status == ATTENTION

    # Change size / mtime
    time.sleep(0.01)
    cookie_file.write_bytes(b"updated_cookie_content_different_length")
    changed = tracker.refresh()
    assert changed is True
    assert tracker.status == LOADED


def test_file_deletion_and_anonymous_auth_failure(tmp_path: Path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_bytes(b"dummy_content")
    cm = DummyCookieManager(cookie_file)
    tracker = CookieStatusTracker(cm)

    tracker.report_failure("COOKIE_INVALID")
    assert tracker.status == ATTENTION

    # File deleted -> signature changes -> flag clears -> becomes ANONYMOUS
    cookie_file.unlink()
    changed = tracker.refresh()
    assert changed is True
    assert tracker.status == ANONYMOUS

    # Auth failure under anonymous mode -> ATTENTION
    changed = tracker.report_failure("YT_BOT_CHECK")
    assert changed is True
    assert tracker.status == ATTENTION

    # Adding a valid file clears flag on refresh -> LOADED
    time.sleep(0.01)
    cookie_file.write_bytes(b"brand_new_cookie_content")
    changed = tracker.refresh()
    assert changed is True
    assert tracker.status == LOADED


def test_clearing_flag_still_evaluates_file_content(tmp_path: Path):
    cookie_file = tmp_path / "cookies.txt"
    cookie_file.write_bytes(b"valid_cookie_content")
    cm = DummyCookieManager(cookie_file)
    tracker = CookieStatusTracker(cm)

    tracker.report_failure("YT_BOT_CHECK")
    assert tracker.status == ATTENTION

    # Modify file to be whitespace only: signature changes so auth failure flag is cleared,
    # but the blank file itself must evaluate to ATTENTION!
    time.sleep(0.01)
    cookie_file.write_bytes(b"   \n   ")
    tracker.refresh()
    assert tracker.status == ATTENTION


def test_download_manager_cookie_status_integration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    sm = SettingsManager()
    cookie_path = sm.settings_dir / "cookies.txt"
    cookie_path.write_bytes(b"# Netscape HTTP Cookie File\ninitial_valid_cookie")

    dm = DownloadManager(sm)
    assert dm.get_cookie_status() == LOADED
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})

    events = []

    def on_event(event, dl_id):
        if event == "cookie_status":
            events.append((event, dl_id, dm.get_cookie_status()))

    dm.add_listener(on_event)

    # 1. Simulate download failure with bot check
    def mock_download_bot_check(*args, **kwargs):
        raise Exception("Sign in to confirm you’re not a bot")

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download_bot_check)

    item_id = dm.add_download("https://www.youtube.com/watch?v=botcheck111", video_title="Bot Check")
    deadline = time.time() + 5.0
    while time.time() < deadline:
        it = dm.get_download_item(item_id)
        if it and it.status == DownloadStatus.FAILED:
            break
        time.sleep(0.05)

    assert dm.get_download_item(item_id).status == DownloadStatus.FAILED
    assert dm.get_cookie_status() == ATTENTION
    assert any(ev[0] == "cookie_status" and ev[2] == ATTENTION for ev in events)

    # 2. Simulate download success -> restores cookie status
    events.clear()

    def mock_download_success(*args, extra_args=None, progress_callback=None, **kwargs):
        task_dir = None
        for idx, a in enumerate(extra_args or []):
            if a == "--paths" and idx + 1 < len(extra_args):
                task_dir = Path(extra_args[idx + 1][5:])
                break
        if task_dir:
            task_dir.mkdir(parents=True, exist_ok=True)
            out_file = task_dir / "recovered.mp3"
            out_file.write_bytes(b"audio")
            if progress_callback:
                progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download_success)

    item_id2 = dm.add_download("https://www.youtube.com/watch?v=success2222", video_title="Success Song")
    deadline = time.time() + 5.0
    while time.time() < deadline:
        it2 = dm.get_download_item(item_id2)
        if it2 and it2.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert dm.get_download_item(item_id2).status == DownloadStatus.COMPLETED
    assert dm.get_cookie_status() == LOADED
    assert any(ev[0] == "cookie_status" and ev[2] == LOADED for ev in events)


def test_local_cookie_error_does_not_mask_prior_bot_check(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    sm = SettingsManager()
    cookie_path = sm.settings_dir / "cookies.txt"
    cookie_path.write_bytes(b"# Netscape HTTP Cookie File\nfake_cookie")

    dm = DownloadManager(sm)
    assert dm.get_cookie_status() == LOADED
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})

    def mock_get_cookie_options(url, browser=None):
        if browser == "firefox":
            return {"cookiesfrombrowser": ("firefox", None, None, None)}
        return {}

    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", mock_get_cookie_options)

    call_count = [0]

    def mock_download(*args, **kwargs):
        call_count[0] += 1
        if call_count[0] == 1:
            # Primary error: bot check
            raise Exception("Sign in to confirm you’re not a bot")
        else:
            # Fallback error: local database locked
            raise Exception("sqlite3.OperationalError: database is locked")

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    item_id = dm.add_download("https://www.youtube.com/watch?v=masktest111", video_title="Mask Test")
    deadline = time.time() + 5.0
    while time.time() < deadline:
        it = dm.get_download_item(item_id)
        if it and it.status == DownloadStatus.FAILED:
            break
        time.sleep(0.05)

    it = dm.get_download_item(item_id)
    assert it is not None
    assert call_count[0] == 2
    assert it.status == DownloadStatus.FAILED
    assert it.error_code == "YT_BOT_CHECK"
    assert dm.get_cookie_status() == ATTENTION


def test_cookie_file_content_never_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    secret_marker = "SUPER_SECRET_COOKIE_TOKEN_ABC123XYZ"
    cookie_file = tmp_path / "secret_cookies.txt"
    cookie_file.write_text(f"# Netscape HTTP Cookie File\n{secret_marker}\n", encoding="utf-8")

    cm = DummyCookieManager(cookie_file)
    with caplog.at_level(logging.DEBUG):
        tracker = CookieStatusTracker(cm)
        assert tracker.status == LOADED
        tracker.report_failure("YT_BOT_CHECK")
        tracker.refresh()
        tracker.report_success()

    # Affirmative assertion: tracker detected the file
    assert cookie_file.exists()
    assert cookie_file.stat().st_size > 0
    assert tracker.status == LOADED

    # Negative assertion: secret cookie marker is nowhere in captured logs
    for record in caplog.records:
        msg = record.getMessage()
        assert secret_marker not in msg, f"Found secret cookie content in log: {msg}"
