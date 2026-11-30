# -*- coding: utf-8 -*-
"""
Settings Controller - Pure logic controller for the Settings & Maintenance view.
Coordinates preferences, engine status, environment repair, self-update,
save folder validation, and diagnostic report generation without Tk dependencies.
"""

from dataclasses import dataclass
import logging
from pathlib import Path
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from ytdlp_gui import __version__
from ytdlp_gui.core import binary_manager
from ytdlp_gui.core.audio_formats import AUDIO_FORMATS, DEFAULT_AUDIO_FORMAT
from ytdlp_gui.core.cookie_manager import CookieManager
from ytdlp_gui.core.cookie_status import ANONYMOUS
from ytdlp_gui.core.download_manager import DownloadStatus, _clamp_concurrent
from ytdlp_gui.core.update_checker import UpdateChecker
from ytdlp_gui.utils.logger import get_diagnostic_report
from ytdlp_gui.utils import paths

logger = logging.getLogger(__name__)


class SettingsController:
    """
    Decoupled state machine and background coordinator for settings and engine operations.
    Thread-safe logic with decoupled UI polling.
    """

    def __init__(
        self,
        settings_manager: Any,
        download_manager: Optional[Any] = None,
        update_checker: Optional[Any] = None,
        workbench_controller: Optional[Any] = None,
        bootstrap: Optional[Callable[..., binary_manager.BootstrapReport]] = None,
        engine_status: Optional[Callable[[], Dict[str, str]]] = None,
        build_report: Optional[Callable[[Dict[str, str]], str]] = None,
        writable_check: Optional[Callable[[Path], bool]] = None,
        default_folder_provider: Optional[Callable[[], Path]] = None,
        run_in_thread: Optional[Callable[[Callable], None]] = None,
    ):
        self.settings_manager = settings_manager
        self.download_manager = download_manager
        self.update_checker = update_checker or UpdateChecker(settings_manager)
        self.workbench_controller = workbench_controller
        self._bootstrap = bootstrap or binary_manager.run_environment_bootstrap
        self._engine_status = engine_status or binary_manager.get_engine_status
        self._build_report = build_report or get_diagnostic_report
        self._writable_check = writable_check
        self._default_folder_provider = default_folder_provider
        self._run_in_thread = run_in_thread or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )

        self._queue: queue.Queue = queue.Queue()
        self._shutdown = False

        # Engine status
        self._engine_status_state = "idle"  # idle, checking, ready, error
        self._engine_status_data: Dict[str, str] = {
            "ytdlp": "檢查中...",
            "ffmpeg": "檢查中...",
            "deno": "檢查中...",
        }
        self._engine_status_running = False

        # Repair
        self._repair_state = "idle"  # idle, repairing, success, error
        self._repair_progress: Tuple[str, float] = ("", 0.0)
        self._repair_error = ""
        self._latest_repaired_report: Optional[binary_manager.BootstrapReport] = None

        # Update
        self._update_info: Optional[Dict] = None
        self._manual_checked_info: Optional[Dict] = None
        self._dirty_update = False
        self._checking_update = False
        self._updating = False
        self._update_progress: Tuple[str, float] = ("", 0.0)
        self._update_error = ""
        self._exit_for_update = False

        # Diagnostic
        self._diagnostic_report: Optional[str] = None
        self._diagnostic_error: Optional[str] = None

    @property
    def engine_status_state(self) -> str:
        return self._engine_status_state

    @property
    def engine_status_data(self) -> Dict[str, str]:
        return dict(self._engine_status_data)

    @property
    def is_querying_engine(self) -> bool:
        return self._engine_status_running

    @property
    def repair_state(self) -> str:
        return self._repair_state

    @property
    def is_repairing(self) -> bool:
        return self._repair_state == "repairing"

    @property
    def repair_progress(self) -> Tuple[str, float]:
        return self._repair_progress

    @property
    def repair_error(self) -> str:
        return self._repair_error

    @property
    def update_info(self) -> Optional[Dict]:
        return self._update_info

    @property
    def is_checking_update(self) -> bool:
        return self._checking_update

    @property
    def is_updating(self) -> bool:
        return self._updating

    @property
    def update_progress(self) -> Tuple[str, float]:
        return self._update_progress

    @property
    def update_error(self) -> str:
        return self._update_error

    # -----------------------------------------------------------------------
    # Preferences
    # -----------------------------------------------------------------------
    def get_concurrent(self) -> int:
        return _clamp_concurrent(self.settings_manager.get("max_concurrent_downloads", 2))

    def set_concurrent(self, val: Any) -> int:
        if self.download_manager is not None:
            return self.download_manager.set_max_concurrent(val)
        actual = _clamp_concurrent(val)
        self.settings_manager.set("max_concurrent_downloads", actual)
        self.settings_manager.save_settings()
        return actual

    def get_default_format(self) -> str:
        fmt = str(self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT))
        return fmt if fmt in AUDIO_FORMATS else DEFAULT_AUDIO_FORMAT

    def set_default_format(self, key: str) -> bool:
        if key not in AUDIO_FORMATS:
            raise ValueError(f"不合法的音訊格式鍵：{key}")
        self.settings_manager.set("default_audio_format", key)
        self.settings_manager.save_settings()
        return True

    def get_embed_cover(self) -> bool:
        return bool(self.settings_manager.get("embed_thumbnail", True))

    def set_embed_cover(self, val: bool) -> bool:
        b_val = bool(val)
        self.settings_manager.set("embed_thumbnail", b_val)
        self.settings_manager.save_settings()
        return b_val

    def get_auto_normalize(self) -> bool:
        return self.settings_manager.get("auto_normalize", False) is True

    def set_auto_normalize(self, val: bool) -> bool:
        b_val = bool(val)
        self.settings_manager.set("auto_normalize", b_val)
        self.settings_manager.save_settings()
        return b_val

    # -----------------------------------------------------------------------
    # Engine Status
    # -----------------------------------------------------------------------
    def refresh_engine_status(self) -> bool:
        if self._shutdown or self._engine_status_running:
            return False
        self._engine_status_running = True
        self._engine_status_state = "checking"
        self._queue.put(("engine_status_start", None))

        def _worker():
            try:
                st = self._engine_status()
                self._queue.put(("engine_status_done", (True, st)))
            except Exception as exc:
                logger.warning("查詢引擎狀態失敗: %s", exc)
                self._queue.put(("engine_status_done", (False, str(exc))))

        self._run_in_thread(_worker)
        return True

    # -----------------------------------------------------------------------
    # Busy Summary
    # -----------------------------------------------------------------------
    # Set by the main window: extra sentence for the update confirmation ("" = nothing to add)
    extra_update_warning: Callable[[], str] = staticmethod(lambda: "")

    def busy_summary(self) -> Tuple[int, bool]:
        active_count = 0
        if self.download_manager is not None:
            try:
                active_count = len(
                    [
                        item
                        for item in self.download_manager.get_queue()
                        if item.status == DownloadStatus.DOWNLOADING
                    ]
                )
            except Exception:
                active_count = 0

        is_parsing = False
        if self.workbench_controller is not None:
            try:
                is_parsing = (getattr(self.workbench_controller, "phase", "") == "loading")
            except Exception:
                is_parsing = False

        return active_count, is_parsing

    # -----------------------------------------------------------------------
    # Engine Repair
    # -----------------------------------------------------------------------
    def start_repair(self) -> bool:
        if self._shutdown or self._repair_state == "repairing" or self._updating:
            return False

        if self.workbench_controller is not None:
            self.workbench_controller.set_blocked("引擎檢查與修復中，暫停解析")

        if self.download_manager is not None:
            try:
                self.download_manager.pause_for_maintenance()
            except Exception:
                try:
                    self.download_manager.resume_after_maintenance()
                except Exception:
                    pass
                if self.workbench_controller is not None:
                    self.workbench_controller.set_blocked(None)
                raise

        self._repair_state = "repairing"
        self._repair_progress = ("正在執行環境檢查、更新與二次驗證...", 0.05)
        self._repair_error = ""

        def _worker():
            outcome = None
            try:
                out_dir = Path(self.get_current_folder())

                def _cb(stage_num, stage_title, detail, pct):
                    step_text = f"步驟 {stage_num}/3 · {stage_title}：{detail}"
                    ratio = max(0.0, min(1.0, float(pct) / 100.0))
                    self._queue.put(("repair_progress", (step_text, ratio)))

                report = self._bootstrap(
                    progress_callback=_cb,
                    force_update=True,
                    downloads_dir=out_dir,
                )
                outcome = (True, report)
            except Exception as exc:
                logger.error("執行引擎修復例外: %s", exc, exc_info=True)
                outcome = (False, str(exc))
            finally:
                try:
                    if self.download_manager is not None:
                        self.download_manager.resume_after_maintenance()
                except Exception as exc_resume:
                    logger.error("修復後恢復下載佇列例外: %s", exc_resume)
                try:
                    if self.workbench_controller is not None:
                        self.workbench_controller.set_blocked(None)
                except Exception as exc_unblock:
                    logger.error("修復後解除解析封鎖例外: %s", exc_unblock)
                if outcome is not None:
                    self._queue.put(("repair_done", outcome))

        try:
            self._run_in_thread(_worker)
            return True
        except Exception as exc_run:
            logger.error("啟動引擎修復工作例外: %s", exc_run)
            try:
                if self.download_manager is not None:
                    self.download_manager.resume_after_maintenance()
            except Exception:
                pass
            try:
                if self.workbench_controller is not None:
                    self.workbench_controller.set_blocked(None)
            except Exception:
                pass
            self._repair_state = "error"
            self._repair_error = "無法啟動引擎檢查與修復背景工作。"
            return False

    def pop_repaired_report(self) -> Optional[binary_manager.BootstrapReport]:
        rep = self._latest_repaired_report
        self._latest_repaired_report = None
        return rep

    # -----------------------------------------------------------------------
    # Application Self-Update
    # -----------------------------------------------------------------------
    def check_update(self) -> bool:
        if (
            self._shutdown
            or self._checking_update
            or self._updating
            or self._repair_state == "repairing"
        ):
            return False
        self._checking_update = True
        self._update_error = ""

        def _worker():
            try:
                info = self.update_checker.check(force=True)
                self._queue.put(("update_check_done", info))
            except Exception as exc:
                logger.error("手動檢查更新例外: %s", exc, exc_info=True)
                err_info = {
                    "available": False,
                    "status": "error",
                    "message": "檢查更新失敗，請檢查網路連線後再試。",
                }
                self._queue.put(("update_check_done", err_info))

        self._run_in_thread(_worker)
        return True

    def set_update_info(self, info: Dict) -> None:
        self._update_info = info
        self._dirty_update = True

    def pop_manual_checked_info(self) -> Optional[Dict]:
        info = self._manual_checked_info
        self._manual_checked_info = None
        return info

    def describe_update_state(self) -> Tuple[str, str, str, bool]:
        """
        Return (status_text, button_text, color_hint, button_enabled).
        color_hint: "success", "danger", "normal"
        """
        if self._update_info is None:
            return (
                "點擊「檢查應用程式更新」確認是否有新版可用。",
                "下載並更新",
                "normal",
                False,
            )

        info = self._update_info or {}
        status = info.get("status", "")
        msg = info.get("message") or ""
        available = bool(info.get("available"))
        is_frozen = self.update_checker.is_frozen()

        if available:
            if is_frozen:
                return (
                    msg or "有新版本可用",
                    "下載並更新",
                    "success",
                    not self._updating and self._repair_state != "repairing",
                )
            return (
                f"{msg}（目前為原始碼模式，請至發佈頁面下載免安裝版）",
                "開啟發佈頁面",
                "success",
                not self._updating and self._repair_state != "repairing",
            )
        elif status == "no_asset" and info.get("release_url"):
            return (
                msg or "目前版本無免安裝更新檔",
                "開啟發佈頁面",
                "danger",
                not self._updating and self._repair_state != "repairing",
            )
        elif status == "error":
            return (
                msg or "檢查更新失敗",
                "下載並更新",
                "danger",
                False,
            )
        else:
            return (
                msg or f"目前已是最新版本（v{__version__}）。",
                "下載並更新",
                "normal",
                False,
            )

    def primary_update_action(
        self,
        confirm_callback: Callable[[str], bool],
        open_url_callback: Callable[[str], None],
    ) -> None:
        if self._shutdown or self._repair_state == "repairing" or self._updating:
            return

        info = self._update_info or {}
        is_frozen = self.update_checker.is_frozen()
        can_apply = bool(info.get("available")) and is_frozen

        if not can_apply:
            release_url = info.get("release_url") or self.update_checker.releases_page_url
            open_url_callback(release_url)
            return

        active_count, _ = self.busy_summary()
        latest_ver = info.get("latest_version", "")
        warn_active = (
            f"\n\n注意：目前還有 {active_count} 首歌曲正在下載中，更新時將會先中止下載。"
            if active_count > 0
            else ""
        )
        extra = self.extra_update_warning()
        if extra:
            warn_active += f"\n\n{extra}"
        msg = (
            f"即將下載並更新至 v{latest_ver}（目前版本 v{__version__}）。\n\n"
            "更新過程會完整保留您的引擎（bin）、設定與紀錄（data / logs）、"
            "cookies.txt 與已下載的音樂檔案，並在替換完成後自動重新啟動程式。"
            f"{warn_active}\n\n確定要立即更新嗎？"
        )
        confirmed = confirm_callback(msg)
        if not confirmed:
            return

        self._updating = True
        self._update_progress = ("正在下載並驗證應用程式更新檔...", 0.05)
        self._update_error = ""

        def _progress(p_msg: str, pct: float):
            ratio = max(0.0, min(1.0, float(pct)))
            self._queue.put(("update_progress", (p_msg, ratio)))

        def _worker():
            try:
                prepared = self.update_checker.download_update(info, progress_callback=_progress)
                if not prepared.get("ok"):
                    self._queue.put(("update_download_done", prepared))
                    return

                self._queue.put(("update_progress", ("正在啟動背景更新程序...", 1.0)))
                try:
                    applied = self.update_checker.apply_update(prepared)
                    self._queue.put(("update_apply_done", (applied, "")))
                except Exception as exc:
                    logger.error("背景套用更新例外: %s", exc, exc_info=True)
                    self._queue.put(("update_apply_done", (False, str(exc))))
            except Exception as exc:
                logger.error("下載更新檔例外: %s", exc, exc_info=True)
                self._queue.put((
                    "update_download_done",
                    {"ok": False, "error": "下載更新檔失敗，請稍後重試。"},
                ))

        self._run_in_thread(_worker)

    def pop_exit_for_update(self) -> bool:
        flag = self._exit_for_update
        self._exit_for_update = False
        return flag

    # -----------------------------------------------------------------------
    # Save Folder
    # -----------------------------------------------------------------------
    def get_current_folder(self) -> str:
        val = self.settings_manager.get("output_directory")
        if val:
            return str(val)
        return str(self.settings_manager.get_output_directory())

    def change_folder(self, path: str) -> Tuple[bool, str]:
        if not path or not path.strip():
            return (False, "資料夾路徑不可為空。")
        clean_path = path.strip()
        p = Path(clean_path)
        writable_fn = self._writable_check or paths.is_dir_writable
        try:
            writable = writable_fn(p)
        except Exception as exc:
            return (False, f"資料夾無法寫入：{exc}")
        if not writable:
            return (False, f"所選資料夾沒有寫入權限：{clean_path}")

        self.settings_manager.set("output_directory", clean_path)
        self.settings_manager.save_settings()
        return (True, f"已變更存檔位置：{clean_path}")

    def reset_folder(self) -> Tuple[bool, str]:
        provider = self._default_folder_provider or paths.get_default_downloads_dir
        try:
            default_dir = provider()
        except Exception as exc:
            return (False, f"無法取得預設下載資料夾：{exc}")

        p = Path(default_dir)
        writable_fn = self._writable_check or paths.is_dir_writable
        try:
            writable = writable_fn(p)
        except Exception as exc:
            return (False, f"預設下載資料夾無法寫入：{exc}")
        if not writable:
            return (False, f"預設下載資料夾沒有寫入權限：{default_dir}")

        target_dir = str(default_dir)
        self.settings_manager.set("output_directory", target_dir)
        self.settings_manager.save_settings()
        return (True, f"已恢復預設下載資料夾：{target_dir}")

    # -----------------------------------------------------------------------
    # Diagnostics & Cookie
    # -----------------------------------------------------------------------
    def get_cookie_status(self) -> str:
        if self.download_manager is not None:
            try:
                return self.download_manager.get_cookie_status()
            except Exception:
                pass
        return ANONYMOUS

    def request_report(self) -> bool:
        if self._shutdown:
            return False

        def _worker():
            try:
                try:
                    st = self._engine_status()
                except Exception:
                    st = {"ytdlp": "未知", "ffmpeg": "未知", "deno": "未知"}

                cookie_summary = CookieManager(self.settings_manager).get_diagnostic_summary()
                files = cookie_summary.get("cookies_files") or []
                cookies_desc = (
                    ", ".join(f"{f['path']} ({f['size']} bytes)" for f in files)
                    if files
                    else "無"
                )
                browsers = cookie_summary.get("browsers") or {}
                browsers_desc = ", ".join(f"{k}={'有' if v else '無'}" for k, v in browsers.items())
                update_status = (
                    (self._update_info or {}).get("status")
                    or ("尚未檢查" if not self._update_info else "unknown")
                )

                extra = {
                    "應用程式版本": f"v{__version__}",
                    "更新檢查狀態": f"{update_status} (repo={self.update_checker.repo})",
                    "yt-dlp 版本": st.get("ytdlp", "未知"),
                    "FFmpeg 狀態": st.get("ffmpeg", "未知"),
                    "Deno 狀態": st.get("deno", "未知"),
                    "Cookie 設定": f"enabled={cookie_summary.get('cookies_enabled')} | cookies.txt={cookies_desc} | 瀏覽器=[{browsers_desc}]",
                    "音樂存檔位置": self.get_current_folder(),
                }
                try:
                    report_text = self._build_report(extra_info=extra)
                except TypeError:
                    report_text = self._build_report(extra)
                self._queue.put(("diagnostic_report_done", (True, report_text)))
            except Exception as exc:
                logger.error("產生診斷紀錄例外: %s", exc, exc_info=True)
                self._queue.put(("diagnostic_report_done", (False, "產生診斷紀錄失敗，請查看紀錄檔。")))

        self._run_in_thread(_worker)
        return True

    def pop_diagnostic_report(self) -> Optional[str]:
        text = self._diagnostic_report
        self._diagnostic_report = None
        return text

    def pop_diagnostic_error(self) -> Optional[str]:
        err = self._diagnostic_error
        self._diagnostic_error = None
        return err

    # -----------------------------------------------------------------------
    # Event Polling & Lifecycle
    # -----------------------------------------------------------------------
    def poll(self) -> bool:
        if self._shutdown:
            return False

        changed = False
        if self._dirty_update:
            self._dirty_update = False
            changed = True

        while not self._queue.empty():
            try:
                tag, payload = self._queue.get_nowait()
            except queue.Empty:
                break

            if self._shutdown:
                continue

            if tag == "engine_status_start":
                changed = True
            elif tag == "engine_status_done":
                ok, data = payload
                self._engine_status_running = False
                if ok:
                    self._engine_status_data = data
                    self._engine_status_state = "ready"
                else:
                    self._engine_status_data = {
                        "ytdlp": "檢查失敗",
                        "ffmpeg": "檢查失敗",
                        "deno": "檢查失敗",
                    }
                    self._engine_status_state = "error"
                changed = True
            elif tag == "repair_progress":
                self._repair_progress = payload
                changed = True
            elif tag == "repair_done":
                ok, res = payload
                if ok:
                    report = res
                    self._latest_repaired_report = report
                    if getattr(report, "ok", False):
                        self._repair_state = "success"
                        self._repair_progress = (
                            f"檢查與更新完成，yt-dlp 目前版本：{report.ytdlp_version}",
                            1.0,
                        )
                        self.refresh_engine_status()
                    else:
                        self._repair_state = "error"
                        self._repair_error = (
                            getattr(report, "error_message", "")
                            or "環境檢查與修復失敗。"
                        )
                else:
                    self._repair_state = "error"
                    self._repair_error = "執行引擎檢查與修復時發生未預期的錯誤。"
                changed = True
            elif tag == "update_check_done":
                self._checking_update = False
                self._update_info = payload
                self._manual_checked_info = payload
                changed = True
            elif tag == "update_progress":
                self._update_progress = payload
                changed = True
            elif tag == "update_download_done":
                prepared = payload
                if not prepared.get("ok"):
                    self._updating = False
                    self._update_error = (
                        prepared.get("error") or "下載或驗證更新檔失敗。"
                    )
                    changed = True
            elif tag == "update_apply_done":
                applied, err = payload
                if applied:
                    self._exit_for_update = True
                else:
                    self._updating = False
                    self._update_error = (
                        "無法啟動免安裝更新背景程序，請查看診斷紀錄。"
                    )
                changed = True
            elif tag == "diagnostic_report_done":
                ok, res = payload
                if ok:
                    self._diagnostic_report = res
                    self._diagnostic_error = None
                else:
                    self._diagnostic_report = None
                    self._diagnostic_error = res
                changed = True

        return changed

    def shutdown(self) -> None:
        self._shutdown = True
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
