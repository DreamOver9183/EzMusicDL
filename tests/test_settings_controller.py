# -*- coding: utf-8 -*-
"""
Tests for SettingsController (Milestone M11a).
Pure logic and state machine tests using mocks and manual executors.
Zero Tk window dependencies, completely offline.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock
import pytest

from ytdlp_gui import __version__
from ytdlp_gui.core.binary_manager import BootstrapReport
from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
from ytdlp_gui.gui.settings_controller import SettingsController


class ManualExecutor:
    """Synchronous executor for fine-grained controller testing."""

    def __init__(self):
        self.tasks = []

    def __call__(self, fn):
        self.tasks.append(fn)

    def run_all(self):
        while self.tasks:
            task = self.tasks.pop(0)
            task()


class FakeSettingsManager:
    """Mock SettingsManager storing settings in memory."""

    def __init__(self, data: Optional[Dict] = None, base_dir: Optional[Path] = None):
        base = base_dir or (Path.cwd() / "_fake_test_dir")
        self.data = data or {
            "max_concurrent_downloads": 2,
            "default_audio_format": "mp3_320",
            "embed_thumbnail": True,
            "output_directory": str(base / "FakeMusic"),
        }
        self.saved = False
        self.settings_dir = base / "FakeData"

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value

    def save_settings(self):
        self.saved = True

    def get_output_directory(self):
        return self.data.get("output_directory", str(self.settings_dir / "FakeMusic"))

    def reset_output_directory(self):
        default_dir = str(self.settings_dir / "DefaultMusic")
        self.data["output_directory"] = default_dir
        return default_dir

    def get_network_settings(self) -> Dict[str, Any]:
        return {
            "proxy_enabled": self.data.get("proxy_enabled", False),
            "proxy_url": self.data.get("proxy_url", ""),
            "cookies_enabled": self.data.get("cookies_enabled", False),
            "cookies_browser": self.data.get("cookies_browser", "chrome"),
            "cookies_fallback_browsers": self.data.get("cookies_fallback_browsers", []),
        }


# ---------------------------------------------------------------------------
# 1. Preferences & Validation
# ---------------------------------------------------------------------------
def test_settings_controller_preferences():
    """Verify preference getters and setters, and rejection of invalid format keys."""
    sm = FakeSettingsManager()
    dm = MagicMock()
    dm.set_max_concurrent.side_effect = lambda n: max(1, min(3, int(n)))

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=dm,
        writable_check=lambda p: True,
        run_in_thread=ManualExecutor(),
    )

    # 1. Concurrent
    assert ctrl.get_concurrent() == 2
    res_c = ctrl.set_concurrent(3)
    assert res_c == 3
    dm.set_max_concurrent.assert_called_with(3)

    # 2. Format
    assert ctrl.get_default_format() == "mp3_320"
    ctrl.set_default_format("m4a")
    assert ctrl.get_default_format() == "m4a"
    assert sm.get("default_audio_format") == "m4a"

    with pytest.raises(ValueError):
        ctrl.set_default_format("invalid_audio_format_xyz")

    # 3. Embed cover
    assert ctrl.get_embed_cover() is True
    ctrl.set_embed_cover(False)
    assert ctrl.get_embed_cover() is False
    assert sm.get("embed_thumbnail") is False


# ---------------------------------------------------------------------------
# 2. Engine Repair Sequence & Error Handling
# ---------------------------------------------------------------------------
def test_repair_call_sequence_and_mutex():
    """Verify repair sequence: block -> pause -> bootstrap -> resume & unblock in finally."""
    sm = FakeSettingsManager()
    call_log = []

    mock_wc = MagicMock()
    mock_wc.set_blocked.side_effect = lambda reason: call_log.append(f"block:{reason}")

    mock_dm = MagicMock()
    mock_dm.pause_for_maintenance.side_effect = lambda: (call_log.append("pause"), 1)[1]
    mock_dm.resume_after_maintenance.side_effect = lambda: call_log.append("resume")

    executor = ManualExecutor()

    def fake_bootstrap(progress_callback=None, force_update=True, downloads_dir=None):
        call_log.append("bootstrap")
        if progress_callback:
            progress_callback(1, "測試階段", "詳細資訊", 50.0)
        return BootstrapReport(ok=True, ytdlp_ok=True, ytdlp_version="2026.01.01", ffmpeg_ok=True, ffmpeg_version="7.0")

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        workbench_controller=mock_wc,
        bootstrap=fake_bootstrap,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    started = ctrl.start_repair()
    assert started is True
    assert ctrl.repair_state == "repairing"

    # Re-entrancy rejected while repairing
    assert ctrl.start_repair() is False

    # Run background thread
    executor.run_all()

    # Verify execution order
    assert call_log == [
        "block:引擎檢查與修復中，暫停解析",
        "pause",
        "bootstrap",
        "resume",
        "block:None",
    ]

    # Poll on main thread
    assert ctrl.poll() is True
    assert ctrl.repair_state == "success"
    rep = ctrl.pop_repaired_report()
    assert rep is not None
    assert rep.ytdlp_version == "2026.01.01"
    # Second pop returns None (one-time consume)
    assert ctrl.pop_repaired_report() is None


def test_repair_exception_and_failure_restores_downloads_and_unblocks():
    """Verify that exceptions or failures in bootstrap still resume downloads and unblock."""
    sm = FakeSettingsManager()
    call_log = []

    mock_wc = MagicMock()
    mock_wc.set_blocked.side_effect = lambda reason: call_log.append(f"block:{reason}")

    mock_dm = MagicMock()
    mock_dm.pause_for_maintenance.side_effect = lambda: call_log.append("pause")
    mock_dm.resume_after_maintenance.side_effect = lambda: call_log.append("resume")

    executor = ManualExecutor()

    def failing_bootstrap(**kwargs):
        call_log.append("bootstrap_fail")
        raise RuntimeError("網路連線中斷")

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        workbench_controller=mock_wc,
        bootstrap=failing_bootstrap,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.start_repair()
    executor.run_all()

    # Even on exception, finally resumed and unblocked!
    assert "resume" in call_log
    assert "block:None" in call_log

    ctrl.poll()
    assert ctrl.repair_state == "error"
    assert "未預期的錯誤" in ctrl.repair_error


def test_repair_done_queued_after_resume_and_unblock():
    """Verify that repair_done is only queued after resume_after_maintenance and set_blocked(None) run,
    so polling during cleanup still sees repairing state."""
    sm = FakeSettingsManager()
    states_during_cleanup = {}

    ctrl = None

    def fake_resume():
        if ctrl is not None:
            ctrl.poll()
            states_during_cleanup["resume"] = ctrl.repair_state

    def fake_set_blocked(reason):
        if reason is None and ctrl is not None:
            ctrl.poll()
            states_during_cleanup["unblock"] = ctrl.repair_state

    mock_dm = MagicMock()
    mock_dm.resume_after_maintenance.side_effect = fake_resume

    mock_wc = MagicMock()
    mock_wc.set_blocked.side_effect = fake_set_blocked

    executor = ManualExecutor()

    def fake_bootstrap(**kwargs):
        return BootstrapReport(ok=True, ytdlp_ok=True, ytdlp_version="2026.01.01")

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        workbench_controller=mock_wc,
        bootstrap=fake_bootstrap,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.start_repair()
    executor.run_all()

    # During resume and unblock, repair_state was still "repairing"
    assert states_during_cleanup.get("resume") == "repairing"
    assert states_during_cleanup.get("unblock") == "repairing"

    # Only after run_all finishes and poll() runs does state become "success"
    assert ctrl.poll() is True
    assert ctrl.repair_state == "success"


def test_repair_run_in_thread_failure_resumes_unblocks_and_allows_retry():
    """When run_in_thread raises an exception, start_repair immediately resumes downloads,
    unblocks parser, sets repair_state='error' with fixed message, returns False,
    and allows subsequent start_repair calls."""
    sm = FakeSettingsManager()
    call_log = []

    mock_wc = MagicMock()
    mock_wc.set_blocked.side_effect = lambda reason: call_log.append(f"block:{reason}")

    mock_dm = MagicMock()
    mock_dm.pause_for_maintenance.side_effect = lambda: call_log.append("pause")
    mock_dm.resume_after_maintenance.side_effect = lambda: call_log.append("resume")

    def failing_run_in_thread(fn):
        raise RuntimeError("無法建立執行緒")

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        workbench_controller=mock_wc,
        writable_check=lambda p: True,
        run_in_thread=failing_run_in_thread,
    )

    started = ctrl.start_repair()
    assert started is False
    assert ctrl.repair_state == "error"
    assert ctrl.repair_error == "無法啟動引擎檢查與修復背景工作。"
    assert "resume" in call_log
    assert "block:None" in call_log

    # Verify that start_repair can be called again
    executor = ManualExecutor()
    ctrl._run_in_thread = executor
    ctrl._bootstrap = lambda **kw: BootstrapReport(ok=True)
    retry_started = ctrl.start_repair()
    assert retry_started is True
    assert ctrl.repair_state == "repairing"


# ---------------------------------------------------------------------------
# 3. Application Update Branches & Confirmation
# ---------------------------------------------------------------------------
def test_update_frozen_confirm_and_apply_flow():
    """Verify frozen update flow: confirm dialog contents, download, apply, and exit flag."""
    sm = FakeSettingsManager()
    mock_uc = MagicMock()
    mock_uc.is_frozen.return_value = True
    mock_uc.releases_page_url = "https://github.com/example/releases"
    mock_uc.repo = "DreamOver9183/EzMusicDL"

    fake_item = DownloadItem(id="dl_1", status=DownloadStatus.DOWNLOADING)
    mock_dm = MagicMock()
    mock_dm.get_queue.return_value = [fake_item]

    executor = ManualExecutor()

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        update_checker=mock_uc,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    update_info = {
        "status": "available",
        "available": True,
        "latest_version": "2.5.0",
        "message": "發現新版本 v2.5.0",
    }
    ctrl.set_update_info(update_info)

    # 1. Reject confirmation -> no download
    confirm_messages = []

    def mock_confirm_reject(msg):
        confirm_messages.append(msg)
        return False

    ctrl.primary_update_action(confirm_callback=mock_confirm_reject, open_url_callback=lambda u: None)
    assert len(confirm_messages) == 1
    # Confirmation message contents assert
    msg_text = confirm_messages[0]
    assert "v2.5.0" in msg_text
    assert f"v{__version__}" in msg_text
    assert "bin" in msg_text
    assert "cookies.txt" in msg_text
    assert "1 首歌曲正在下載中" in msg_text
    assert "中止下載" in msg_text
    assert "調整音樂的音量" not in msg_text
    assert len(executor.tasks) == 0

    # 1b. The main window can add a warning (M13: songs are being rewritten)
    ctrl.extra_update_warning = lambda: "注意：正在調整音樂的音量"
    ctrl.primary_update_action(confirm_callback=mock_confirm_reject, open_url_callback=lambda u: None)
    assert "注意：正在調整音樂的音量" in confirm_messages[1]
    assert len(executor.tasks) == 0

    # 2. Accept confirmation -> download and apply
    mock_uc.download_update.return_value = {"ok": True, "staged_dir": "/tmp/update"}
    mock_uc.apply_update.return_value = True

    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True

    # Mutex: while updating, repair cannot start
    assert ctrl.start_repair() is False

    executor.run_all()
    ctrl.poll()

    # exit_for_update is True once
    assert ctrl.pop_exit_for_update() is True
    assert ctrl.pop_exit_for_update() is False


def test_update_source_mode_and_download_failure():
    """Verify source code mode opens releases page, and download failure allows retry."""
    sm = FakeSettingsManager()
    mock_uc = MagicMock()
    mock_uc.is_frozen.return_value = False
    mock_uc.releases_page_url = "https://github.com/example/releases"

    opened_urls = []
    ctrl = SettingsController(
        settings_manager=sm,
        update_checker=mock_uc,
        writable_check=lambda p: True,
        run_in_thread=ManualExecutor(),
    )

    ctrl.set_update_info({"available": True, "latest_version": "2.5.0", "release_url": "https://github.com/rel/2.5.0"})
    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: opened_urls.append(u))
    assert opened_urls == ["https://github.com/rel/2.5.0"]

    # Download failure
    mock_uc.is_frozen.return_value = True
    executor = ManualExecutor()
    ctrl._run_in_thread = executor
    mock_uc.download_update.return_value = {"ok": False, "error": "雜湊值比對不符"}

    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    executor.run_all()
    ctrl.poll()

    assert ctrl.is_updating is False
    assert "雜湊值比對不符" in ctrl.update_error


def test_update_apply_failure_and_exception_allows_retry():
    """Verify that apply_update returning False or raising an exception sets no exit flag,
    resets is_updating, displays the fixed error message, and allows retrying the update."""
    sm = FakeSettingsManager()
    mock_uc = MagicMock()
    mock_uc.is_frozen.return_value = True
    mock_uc.releases_page_url = "https://github.com/example/releases"

    executor = ManualExecutor()
    ctrl = SettingsController(
        settings_manager=sm,
        update_checker=mock_uc,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    update_info = {
        "available": True,
        "latest_version": "3.0.0",
        "release_url": "https://github.com/example/releases/tag/v3.0.0",
    }
    ctrl.set_update_info(update_info)

    # --- Scenario 1: apply_update returns False ---
    mock_uc.download_update.return_value = {"ok": True, "staged_dir": "/tmp/fake_staged"}
    mock_uc.apply_update.return_value = False

    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True
    executor.run_all()
    ctrl.poll()

    assert ctrl.pop_exit_for_update() is False
    assert ctrl.is_updating is False
    assert ctrl.update_error == "無法啟動免安裝更新背景程序，請查看診斷紀錄。"
    assert mock_uc.download_update.call_count == 1

    # Retry should succeed and invoke download_update a second time
    mock_uc.apply_update.return_value = True
    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True
    executor.run_all()
    ctrl.poll()

    assert mock_uc.download_update.call_count == 2
    assert ctrl.pop_exit_for_update() is True

    # --- Scenario 2: apply_update raises an exception ---
    executor = ManualExecutor()
    ctrl = SettingsController(
        settings_manager=sm,
        update_checker=mock_uc,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )
    ctrl.set_update_info(update_info)

    mock_uc.download_update.reset_mock()
    mock_uc.download_update.return_value = {"ok": True, "staged_dir": "/tmp/fake_staged"}
    mock_uc.apply_update.side_effect = RuntimeError("Process execution error")

    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True
    executor.run_all()
    ctrl.poll()

    assert ctrl.pop_exit_for_update() is False
    assert ctrl.is_updating is False
    assert ctrl.update_error == "無法啟動免安裝更新背景程序，請查看診斷紀錄。"
    assert mock_uc.download_update.call_count == 1

    # Retry should invoke download_update a second time
    mock_uc.apply_update.side_effect = None
    mock_uc.apply_update.return_value = True
    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True
    executor.run_all()
    ctrl.poll()

    assert mock_uc.download_update.call_count == 2
    assert ctrl.pop_exit_for_update() is True


# ---------------------------------------------------------------------------
# 4. Save Folder Writable Checks & Queue Integrity
# ---------------------------------------------------------------------------
def test_change_and_reset_folder_checks_and_queue_unaltered(tmp_path: Path):
    """Verify change_folder and reset_folder validation, and existing queue paths untouched."""
    curr_music = str(tmp_path / "CurrentMusic")
    sm = FakeSettingsManager({"output_directory": curr_music}, base_dir=tmp_path)
    item1 = DownloadItem(id="item_1", output_path=curr_music)
    mock_dm = MagicMock()
    mock_dm.download_queue = [item1]

    writable_dir = str(tmp_path / "WritableDir")
    default_dir = str(tmp_path / "DefaultMusic")
    non_writable_dir = str(tmp_path / "NonWritable")
    error_dir = str(tmp_path / "ErrorDir")

    writable_dirs = {writable_dir, default_dir}

    def fake_writable(path: Path) -> bool:
        s = str(path)
        if s == error_dir:
            raise PermissionError("Access denied")
        return s in writable_dirs

    ctrl = SettingsController(
        settings_manager=sm,
        download_manager=mock_dm,
        writable_check=fake_writable,
        default_folder_provider=lambda: Path(default_dir),
        run_in_thread=ManualExecutor(),
    )

    # 1. Empty path rejected
    ok, msg = ctrl.change_folder("   ")
    assert ok is False
    assert "不可為空" in msg
    assert sm.get("output_directory") == curr_music

    # 2. Non-writable directory rejected without altering settings
    ok, msg = ctrl.change_folder(non_writable_dir)
    assert ok is False
    assert "沒有寫入權限" in msg
    assert sm.get("output_directory") == curr_music

    # 3. Exception during check handled gracefully
    ok, msg = ctrl.change_folder(error_dir)
    assert ok is False
    assert "無法寫入" in msg
    assert sm.get("output_directory") == curr_music

    # 4. Writable directory succeeds and saves
    ok, msg = ctrl.change_folder(writable_dir)
    assert ok is True
    assert sm.get("output_directory") == writable_dir
    assert sm.saved is True

    # Existing queue items retain their original output_path
    assert item1.output_path == curr_music

    # 5. Reset folder
    ok, msg = ctrl.reset_folder()
    assert ok is True
    assert sm.get("output_directory") == default_dir
    assert "已恢復預設下載資料夾" in msg
    assert default_dir in msg


def test_reset_folder_uses_call_time_default_downloads_dir_without_injected_provider(tmp_path: Path):
    """When no default_folder_provider is injected, reset_folder resolves paths.get_default_downloads_dir
    at call time, which app_root has redirected to a temporary location."""
    from ytdlp_gui.utils import paths

    # Assert premise: paths.get_default_downloads_dir() is within tmp_path
    current_default = paths.get_default_downloads_dir()
    assert str(tmp_path) in str(current_default)

    sm = FakeSettingsManager({"output_directory": str(tmp_path / "custom")})
    ctrl = SettingsController(
        settings_manager=sm,
        writable_check=lambda p: True,
    )

    ok, msg = ctrl.reset_folder()
    assert ok is True
    assert sm.get("output_directory") == str(current_default)
    assert str(current_default) in msg


# ---------------------------------------------------------------------------
# 5. Diagnostics Security & Cookie Redaction
# ---------------------------------------------------------------------------
def test_diagnostic_report_no_secret_leak_and_contains_fields(tmp_path: Path):
    """Verify diagnostic report contains required fields and excludes sensitive cookie contents."""
    secret_cookie_content = "SECRET_SESSION_TOKEN_ABC123456789"

    sm = FakeSettingsManager({
        "output_directory": str(tmp_path / "music"),
        "cookies_enabled": True,
    }, base_dir=tmp_path)
    sm.settings_dir.mkdir(parents=True, exist_ok=True)
    fake_cookie_file = sm.settings_dir / "cookies.txt"
    fake_cookie_file.write_text(f"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\t{secret_cookie_content}\n", encoding="utf-8")

    executor = ManualExecutor()

    def fake_status():
        return {"ytdlp": "2026.02.01", "ffmpeg": "7.0 (正常)", "deno": "1.45.0"}

    ctrl = SettingsController(
        settings_manager=sm,
        engine_status=fake_status,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.request_report()
    executor.run_all()
    assert ctrl.poll() is True

    report_text = ctrl.pop_diagnostic_report()
    assert report_text is not None

    # Required fields present
    assert "應用程式版本" in report_text
    assert f"v{__version__}" in report_text
    assert "yt-dlp" in report_text
    assert "2026.02.01" in report_text
    assert "FFmpeg" in report_text
    assert "Deno" in report_text
    assert "Cookie 設定" in report_text
    assert "音樂存檔位置" in report_text

    # Cookie file full path IS mentioned in summary, and not 'cookies.txt=無'
    assert str(fake_cookie_file) in report_text
    assert "cookies.txt=無" not in report_text

    # SENSITIVE COOKIE CONTENT MUST NEVER BE IN REPORT
    assert secret_cookie_content not in report_text


# ---------------------------------------------------------------------------
# 6. Shutdown
# ---------------------------------------------------------------------------
def test_settings_controller_shutdown():
    """Verify shutdown clears queue and rejects subsequent operations."""
    sm = FakeSettingsManager()
    ctrl = SettingsController(settings_manager=sm, writable_check=lambda p: True, run_in_thread=ManualExecutor())

    ctrl.shutdown()
    assert ctrl.poll() is False
    assert ctrl.check_update() is False
    assert ctrl.start_repair() is False
    assert ctrl.refresh_engine_status() is False


# ---------------------------------------------------------------------------
# 7. Additional Robustness Tests (Fix-1 Items 18d)
# ---------------------------------------------------------------------------
def test_update_state_when_unchecked_shows_prompt():
    """Verify that when update info has never been checked (_update_info is None), prompt is shown and button disabled."""
    sm = FakeSettingsManager()
    ctrl = SettingsController(settings_manager=sm, writable_check=lambda p: True, run_in_thread=ManualExecutor())
    desc, btn_txt, style, enabled = ctrl.describe_update_state()
    assert desc == "點擊「檢查應用程式更新」確認是否有新版可用。"
    assert btn_txt == "下載並更新"
    assert enabled is False


def test_check_update_exception_handled_and_retryable():
    """Verify check_update catching exceptions sets error state and allows retry."""
    sm = FakeSettingsManager()
    mock_uc = MagicMock()
    mock_uc.check.side_effect = RuntimeError("連線逾時無法取得版本資訊")
    executor = ManualExecutor()
    ctrl = SettingsController(settings_manager=sm, update_checker=mock_uc, writable_check=lambda p: True, run_in_thread=executor)

    assert ctrl.check_update() is True
    assert ctrl.is_checking_update is True
    executor.run_all()
    assert ctrl.poll() is True
    assert ctrl.is_checking_update is False
    desc, btn_txt, style, enabled = ctrl.describe_update_state()
    assert style == "danger"
    assert "檢查更新失敗" in desc

    # Verify retry succeeds to initiate
    mock_uc.check.side_effect = None
    mock_uc.check.return_value = {"available": False}
    assert ctrl.check_update() is True


def test_download_update_exception_handled_and_retryable():
    """Verify primary_update_action download exception sets error state and allows retry."""
    sm = FakeSettingsManager()
    mock_uc = MagicMock()
    mock_uc.is_frozen.return_value = True
    mock_uc.download_update.side_effect = RuntimeError("網路中斷無法下載更新包")
    executor = ManualExecutor()
    ctrl = SettingsController(settings_manager=sm, update_checker=mock_uc, writable_check=lambda p: True, run_in_thread=executor)

    ctrl.set_update_info({"available": True, "latest_version": "3.0.0"})
    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True
    executor.run_all()
    assert ctrl.poll() is True
    assert ctrl.is_updating is False
    assert "下載更新檔失敗" in ctrl.update_error

    # Verify retryable
    mock_uc.download_update.side_effect = None
    mock_uc.download_update.return_value = {"ok": False, "error": "重試失敗"}
    ctrl.primary_update_action(confirm_callback=lambda m: True, open_url_callback=lambda u: None)
    assert ctrl.is_updating is True


def test_request_report_exception_handled_and_error_popped():
    """Verify request_report catching exception delivers diagnostic error via pop_diagnostic_error."""
    sm = FakeSettingsManager()
    executor = ManualExecutor()

    def failing_build_report():
        raise RuntimeError("報告生成器故障")

    ctrl = SettingsController(
        settings_manager=sm,
        build_report=failing_build_report,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.request_report()
    executor.run_all()
    assert ctrl.poll() is True
    assert ctrl.pop_diagnostic_report() is None
    err = ctrl.pop_diagnostic_error()
    assert err is not None
    assert "產生診斷紀錄失敗" in err
    # Consumed once
    assert ctrl.pop_diagnostic_error() is None


def test_repair_failure_delivers_report():
    """Verify engine repair failure (ok=False) still delivers report to pop_repaired_report."""
    sm = FakeSettingsManager()
    executor = ManualExecutor()
    failing_report = BootstrapReport(ok=False, error_message="下載引擎元件損壞，無法解壓縮")
    ctrl = SettingsController(
        settings_manager=sm,
        bootstrap=lambda **kw: failing_report,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.start_repair()
    executor.run_all()
    assert ctrl.poll() is True
    assert ctrl.repair_state == "error"
    rep = ctrl.pop_repaired_report()
    assert rep is not None
    assert rep.ok is False
    assert rep.error_message == "下載引擎元件損壞，無法解壓縮"
    assert ctrl.pop_repaired_report() is None


def test_repair_progress_clamping_ratio_pct_one():
    """Verify bootstrap pct=1 produces (msg, 0.01) progress ratio, never 1.0 (100%)."""
    sm = FakeSettingsManager()
    executor = ManualExecutor()

    captured_progress = []

    def bootstrap_with_progress(progress_callback=None, **kw):
        if progress_callback:
            progress_callback(1, "步驟標題", "細節訊息", 1)
            ctrl.poll()
            captured_progress.append(ctrl.repair_progress)
        return BootstrapReport(ok=True)

    ctrl = SettingsController(
        settings_manager=sm,
        bootstrap=bootstrap_with_progress,
        writable_check=lambda p: True,
        run_in_thread=executor,
    )

    ctrl.start_repair()
    executor.run_all()
    assert len(captured_progress) == 1
    step_text, ratio = captured_progress[0]
    assert "步驟 1/3 · 步驟標題：細節訊息" in step_text
    assert abs(ratio - 0.01) < 1e-5
    assert ratio != 1.0
