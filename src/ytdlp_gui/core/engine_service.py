# -*- coding: utf-8 -*-
"""
Engine Service - single owner of the state of yt-dlp, FFmpeg and Deno.

The window opens at once; this service checks, installs and updates the engines on a background
thread and says what is possible right now: ``can_parse`` (yt-dlp works) and ``can_download`` (FFmpeg
too). Engines that have not changed since they were last verified are trusted without running them.

Knows nothing about the GUI. Listeners are called on any thread, without any lock held.
"""

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ytdlp_gui import __version__
from ytdlp_gui.utils.atomic_replace import replace_file
from ytdlp_gui.utils.paths import get_data_dir, get_logs_dir, is_dir_writable

from . import binary_manager, process_tracker, ytdlp_folder
from .binary_manager import ENGINE_FILES, BootstrapReport, EngineCancelled

logger = logging.getLogger(__name__)

CHECKING = "checking"
DOWNLOADING = "downloading"
READY = "ready"
PARTIAL = "partial"  # can parse, cannot download
UNAVAILABLE = "unavailable"

UPDATE_INTERVAL_S = 12 * 3600
APPLY_RETRY_S = 5.0
APPLY_RETRY_MAX_S = 600.0
STATE_VERSION = 1

MSG_CHECKING = "正在檢查下載引擎..."
MSG_WAIT = "下載引擎準備中，完成後會自動開始"
ERR_CANCELLED = "已取消下載引擎。需要時請按「重試」。"
ERR_YTDLP = "缺少下載引擎 yt-dlp，而且無法自動下載。請確認網路連線後按「重試」。"
ERR_FFMPEG = "缺少音樂轉檔元件 FFmpeg，而且無法自動下載。可以先搜尋與加入佇列；請確認網路連線後按「重試」。"
ERR_UNEXPECTED = "檢查下載引擎時發生問題，請按「重試」。"


@dataclass(frozen=True)
class EngineSnapshot:
    phase: str = CHECKING
    can_parse: bool = False
    can_download: bool = False
    message: str = MSG_CHECKING
    progress: float = 0.0
    error: str = ""
    report: Optional[BootstrapReport] = None
    busy: bool = False
    folder_problem: str = ""


class EngineService:
    def __init__(
        self,
        clock: Callable[[], float] = time.time,
        run_in_thread: Optional[Callable[[Callable[[], None]], None]] = None,
        downloads_dir: Optional[Callable[[], str]] = None,
    ):
        self._clock = clock
        self._downloads_dir = downloads_dir
        self._run_in_thread = run_in_thread or (
            lambda fn: threading.Thread(target=fn, name="engine-service", daemon=True).start()
        )
        self._lock = threading.Lock()
        # Held while engines are checked, installed or replaced: one job at a time
        self._job_lock = threading.Lock()
        self._snapshot = EngineSnapshot()
        self._listeners: List[Callable[[], None]] = []
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._cancel = threading.Event()
        self._running = False
        self._rerun = False
        self._force_full = False
        self._repaired_once = False
        self._superseded = False
        self._external = 0

    # -- state -----------------------------------------------------------------------------

    def snapshot(self) -> EngineSnapshot:
        with self._lock:
            return self._snapshot

    @property
    def can_parse(self) -> bool:
        return self.snapshot().can_parse

    @property
    def can_download(self) -> bool:
        return self.snapshot().can_download

    def add_listener(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._listeners.append(callback)

    def status_dict(self) -> Dict[str, str]:
        """For the Settings page and the diagnostic report. Never runs an engine."""
        snap = self.snapshot()
        if snap.report is None:
            return {
                "bin_dir": str(binary_manager.get_bin_dir()),
                "ytdlp": "檢查中...",
                "ffmpeg": "檢查中...",
                "deno": "檢查中...",
            }
        report = snap.report
        ffmpeg_line = f"ffmpeg version {report.ffmpeg_version}" if report.ffmpeg_version else "ok"
        return binary_manager.describe_versions(
            {
                "yt-dlp.exe": report.ytdlp_version if report.ytdlp_ok else None,
                "ffmpeg.exe": ffmpeg_line if report.ffmpeg_ok else None,
                "ffprobe.exe": "ok" if report.ffprobe_ok else None,
                "deno.exe": report.deno_version if report.deno_ok else None,
            }
        )

    def _update(self, **changes: Any) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            self._snapshot = replace(self._snapshot, **changes)
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback()
            except Exception as e:
                logger.error("引擎狀態通知失敗: %s", type(e).__name__)

    # -- control (any thread) --------------------------------------------------------------

    def start(self) -> None:
        self._launch()

    def retry(self) -> None:
        """Check again from scratch, for example after the user pressed the retry button."""
        with self._lock:
            self._force_full = True
        if not self.can_download:
            self._update(phase=CHECKING, message=MSG_CHECKING, error="")
        self._launch()

    def set_folder_problem(self, text: str) -> None:
        self._update(folder_problem=text)

    def cancel_download(self) -> None:
        self._cancel.set()
        # Also ends a version command that is still running
        self._run_in_thread(lambda cancel=self._cancel: process_tracker.tracker.cancel(cancel))

    def report_broken(self, reason: str) -> None:
        """An engine that was trusted could not be run. Verify and repair everything, once per session."""
        with self._lock:
            if self._repaired_once or self._stop.is_set() or self._external:
                return
            self._repaired_once = True
            self._force_full = True
            # A download in the background must not keep the user waiting for the check
            self._superseded = True
            self._cancel.set()
        logger.warning("下載引擎無法執行，重新檢查並修復: %s", reason)
        self._update(phase=CHECKING, can_parse=False, can_download=False, message=MSG_CHECKING, error="")
        self._launch()

    def adopt(self, report: BootstrapReport) -> None:
        """Use an existing result without checking anything (tests and the self-check)."""
        self._publish(report)

    def shutdown(self) -> None:
        """Stop everything without waiting. Nothing is reported afterwards."""
        self._stop.set()
        self._cancel.set()
        self._wake.set()
        # cancel() may wait for a process that is just being started: not on the calling thread
        threading.Thread(
            target=lambda cancel=self._cancel: process_tracker.tracker.cancel(cancel), daemon=True
        ).start()

    def repair(self, **kwargs: Any) -> BootstrapReport:
        """
        Full check and forced update on the calling thread (the repair button; downloads are paused
        by the caller). A background job is cancelled first and its result replaced by this one.
        """
        with self._lock:
            self._external += 1
            self._cancel.set()
        finished = False
        try:
            with self._job_lock:
                report = binary_manager.run_environment_bootstrap(**kwargs)
                self._remember(report, latest=report.ytdlp_latest)
                self._publish(report)
                finished = True
                return report
        finally:
            with self._lock:
                self._external -= 1
                again = not finished and self._external == 0
                # What the cancelled job or the failed repair left behind is not trusted
                self._force_full = self._force_full or again
            self._wake.set()
            if again:
                self._launch()

    # -- background job ----------------------------------------------------------------------

    def _launch(self) -> None:
        with self._lock:
            if self._stop.is_set():
                return
            if self._running:
                self._rerun = True
                self._wake.set()
                return
            self._running = True
        self._run_in_thread(self._main)

    def _main(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                self._rerun = False
                force_full, self._force_full = self._force_full, False
            try:
                self._job(force_full)
            except Exception as e:
                logger.error(
                    "引擎檢查失敗: %s\n%s", type(e).__name__, binary_manager.stack_for_log(e)
                )
                self._settle(ERR_UNEXPECTED)
            try:
                self._apply_pending_until_done()
            except Exception as e:
                # The thread must not end with _running set: "retry" would never work again
                logger.error("套用引擎更新失敗: %s\n%s", type(e).__name__, binary_manager.stack_for_log(e))
            with self._lock:
                if not self._rerun or self._stop.is_set():
                    self._running = False
                    return

    def _wait_for_repair(self) -> None:
        """
        Maintenance ended this job, so a repair is about to begin - unless that fails on the way. Then
        this service starts over instead of staying in the middle of something.
        """
        while process_tracker.tracker.in_maintenance and not self._stop.is_set():
            with self._lock:
                if self._external:
                    return
            time.sleep(0.05)
        with self._lock:
            if not self._external:
                self._force_full = True
                self._rerun = True

    def _settle(self, error: str) -> None:
        """After a job that did not finish: what works goes on working, otherwise say why it does not."""
        snap = self.snapshot()
        if snap.can_download:
            self._update(message="", busy=False)
        else:
            phase = PARTIAL if snap.can_parse else UNAVAILABLE
            self._update(phase=phase, error=error, message="", busy=False)

    def _job(self, force_full: bool) -> None:
        with self._job_lock:
            with self._lock:
                if self._external or self._stop.is_set():
                    return
                # A fresh event per job: cancelling one job must not stop the next
                self._cancel = cancel = threading.Event()
                self._superseded = False
            started = time.perf_counter()
            binary_manager.prepend_bin_to_path()
            try:
                self._run_job(force_full, cancel)
            except EngineCancelled:
                with self._lock:
                    # Another check or a repair follows and reports; the user did not cancel anything
                    quiet = self._stop.is_set() or self._external or self._superseded
                if quiet:
                    return
                if process_tracker.tracker.in_maintenance:
                    self._wait_for_repair()
                    return
                self._settle(ERR_CANCELLED)
            logger.info("[ENGINE] 檢查結束: phase=%s elapsed=%.2fs", self.snapshot().phase, time.perf_counter() - started)

    def _run_job(self, force_full: bool, cancel: threading.Event) -> None:
        binary_manager.remove_partial_downloads()
        ytdlp_folder.recover()
        state = self._load_state()
        if binary_manager.apply_pending_update(cancel):
            force_full = True

        versions = None if force_full else self._trusted_versions(state)
        if versions is None:
            versions = self._check(cancel)
        report = self._report_from(versions)
        self._remember(report)
        self._publish(report, busy=True)
        # After the engines: an unreachable network folder must not delay them
        problem = self._find_folder_problem()
        if problem:
            self._update(folder_problem=problem)

        if not (report.ytdlp_ok and report.ffmpeg_ok and report.ffprobe_ok and report.deno_ok):
            report = self._install_missing(report, cancel)
        else:
            self._look_for_update(report, state, cancel)
        self._update(busy=False)

    @staticmethod
    def _check(cancel: threading.Event) -> Dict[str, Optional[str]]:
        """Run every engine. A damaged folder build must not hide a single file that works."""
        versions = binary_manager.check_versions(cancel)
        binary_manager._check_cancelled(cancel)
        if versions.get("yt-dlp.exe") is None and ytdlp_folder.is_installed():
            if ytdlp_folder.discard_current(cancel):
                versions = binary_manager.check_versions(cancel)
                binary_manager._check_cancelled(cancel)
        return versions

    def _install_missing(self, report: BootstrapReport, cancel: threading.Event) -> BootstrapReport:
        bin_dir = binary_manager.get_bin_dir()

        def emit(message: str, percent: int) -> None:
            # The install functions count from 32 to 78
            share = max(0.0, min(1.0, (percent - 32) / 46))
            self._update(phase=self._phase_while_installing(), message=message, progress=share, error="", busy=True)

        def refresh() -> BootstrapReport:
            versions = self._check(cancel)
            updated = self._report_from(versions)
            self._remember(updated)
            self._publish(updated, busy=True)
            return updated

        if not report.ytdlp_ok:
            emit("正在下載 yt-dlp", 32)
            binary_manager.install_ytdlp(bin_dir, emit, None, cancel)
            report = refresh()
        if not (report.ffmpeg_ok and report.ffprobe_ok):
            emit("正在下載音樂轉檔元件 FFmpeg", 50)
            binary_manager._download_and_extract_ffmpeg(bin_dir, emit, cancel)
            report = refresh()
        if not report.deno_ok:
            emit("正在下載輔助元件 Deno", 75)
            binary_manager._download_and_extract_deno(bin_dir, emit, cancel)
            report = refresh()
        self._publish(report)
        return report

    def _phase_while_installing(self) -> str:
        # A missing helper (Deno) is fetched without taking away what already works
        return READY if self.snapshot().can_download else DOWNLOADING

    def _look_for_update(self, report: BootstrapReport, state: Dict[str, Any], cancel: threading.Event) -> None:
        try:
            last = float(state.get("last_update_check") or 0)
        except (TypeError, ValueError):
            last = 0.0
        now = self._clock()
        # A clock that was set back must not postpone the check for years
        # Installations with the single file get the faster folder build once, without waiting
        if 0 <= now - last < UPDATE_INTERVAL_S and (ytdlp_folder.is_installed() or state.get("folder_tried")):
            return
        latest = binary_manager.fetch_latest_ytdlp_tag(timeout=6)
        binary_manager._check_cancelled(cancel)
        if not latest:
            return
        self._remember(report, latest=latest)
        newer = binary_manager._is_newer_version(latest, report.ytdlp_version)
        if not newer and (ytdlp_folder.is_installed() or state.get("folder_tried")):
            return
        logger.info("[ENGINE] 在背景下載 yt-dlp %s", latest)
        _, base_url = binary_manager.ytdlp_sources(latest)[0]
        try:
            ytdlp_folder.stage(base_url, cancel)
            return
        except EngineCancelled:
            raise
        except Exception as e:
            binary_manager._check_cancelled(cancel)
            logger.warning("背景下載 yt-dlp 資料夾版失敗: %s: %s", type(e).__name__, binary_manager.error_for_log(e))
        self._remember(report, folder_tried=True)
        if not newer or ytdlp_folder.is_installed():
            return
        try:
            binary_manager._download_ytdlp_to(base_url, binary_manager.pending_update_path(), cancel=cancel)
        except EngineCancelled:
            raise
        except Exception as e:
            binary_manager._check_cancelled(cancel)
            logger.warning("背景下載 yt-dlp 失敗: %s: %s", type(e).__name__, binary_manager.error_for_log(e))

    def _apply_pending_until_done(self) -> None:
        """A finished update waits here until no engine is running, then replaces yt-dlp."""
        delay = APPLY_RETRY_S
        while not self._stop.is_set() and binary_manager.has_pending_update():
            with self._lock:
                if self._rerun:
                    return
                if self._cancel.is_set() and not self._external:
                    # Left over from a job that was cancelled; applying is a new piece of work
                    self._cancel = threading.Event()
                cancel = self._cancel
            # Cheap test first: validating starts a process
            if not self._external and process_tracker.tracker.run_when_idle(lambda: None):
                with self._job_lock:
                    applied = binary_manager.apply_pending_update(cancel)
                    if applied:
                        versions = binary_manager.check_versions(cancel)
                        if binary_manager.interrupted(cancel):
                            # An unfinished check would look like missing engines
                            with self._lock:
                                self._force_full = True
                                self._rerun = not self._stop.is_set()
                            return
                        report = self._report_from(versions)
                        self._remember(report)
                        self._publish(report)
                if applied or not binary_manager.has_pending_update():
                    return
                # The file is held by somebody else, perhaps a second window: ask less and less often
                delay = min(delay * 2, APPLY_RETRY_MAX_S)
            self._wake.wait(delay)
            self._wake.clear()

    # -- results -------------------------------------------------------------------------------

    def _report_from(self, versions: Dict[str, Optional[str]]) -> BootstrapReport:
        report = BootstrapReport()
        binary_manager.fill_report(report, versions)
        report.data_writable = is_dir_writable(get_data_dir())
        report.logs_writable = is_dir_writable(get_logs_dir())
        report.ok = report.ytdlp_ok and report.ffmpeg_ok and report.ffprobe_ok
        return report

    def _find_folder_problem(self) -> str:
        """Only looks at the folder of the user; it is created when something is saved."""
        folder = str(self._downloads_dir() or "").strip() if self._downloads_dir else ""
        if not folder:
            return ""
        try:
            if os.path.isdir(folder) and not is_dir_writable(Path(folder)):
                return f"無法寫入下載資料夾：{folder}"
        except OSError:
            return f"無法讀取下載資料夾：{folder}"
        return ""

    def _publish(self, report: BootstrapReport, busy: bool = False) -> None:
        can_parse = report.ytdlp_ok
        can_download = can_parse and report.ffmpeg_ok and report.ffprobe_ok
        if can_download:
            phase, error = READY, ""
        elif busy:
            phase, error = DOWNLOADING, ""
        elif can_parse:
            phase, error = PARTIAL, ERR_FFMPEG
        else:
            phase, error = UNAVAILABLE, ERR_YTDLP
        self._update(
            phase=phase,
            can_parse=can_parse,
            can_download=can_download,
            message="",
            error=error,
            report=report,
            busy=busy,
        )

    # -- engine_state.json -----------------------------------------------------------------------

    @staticmethod
    def _state_file() -> Path:
        return get_data_dir() / "engine_state.json"

    def _load_state(self) -> Dict[str, Any]:
        try:
            with open(self._state_file(), "r", encoding="utf-8") as f:
                state = json.load(f)
            if isinstance(state, dict) and state.get("version") == STATE_VERSION:
                if state.get("folder_tried") != __version__:
                    state.pop("folder_tried", None)
                return state
        except FileNotFoundError:
            pass
        except Exception as e:
            logger.info("引擎狀態檔無法使用，將完整檢查: %s", type(e).__name__)
        return {}

    def _trusted_versions(self, state: Dict[str, Any]) -> Optional[Dict[str, Optional[str]]]:
        """Versions of the last verification when no engine file changed since; None otherwise."""
        known = state.get("engines")
        if not isinstance(known, dict):
            return None
        versions = binary_manager.Versions()
        for name in ENGINE_FILES:
            entry = known.get(name)
            identity = binary_manager.file_identity(name)
            versions.identities[name] = identity
            if not isinstance(entry, dict) or identity is None:
                return None
            version = entry.get("version")
            if not isinstance(version, str) or not version:
                return None
            if any(entry.get(key) != value for key, value in identity.items()):
                return None
            versions[name] = version
        return versions

    def _remember(self, report: BootstrapReport, latest: str = "", folder_tried: bool = False) -> None:
        state = self._load_state()
        ffmpeg = f"ffmpeg version {report.ffmpeg_version}" if report.ffmpeg_version else "ok"
        versions = {
            "yt-dlp.exe": report.ytdlp_version if report.ytdlp_ok else "",
            "ffmpeg.exe": ffmpeg if report.ffmpeg_ok else "",
            "ffprobe.exe": "ok" if report.ffprobe_ok else "",
            "deno.exe": report.deno_version if report.deno_ok else "",
        }
        engines: Dict[str, Any] = {}
        for name, version in versions.items():
            # As it was when it was checked. Read again now, a file that changed meanwhile would
            # be trusted for good.
            identity = report.identities.get(name)
            if version and identity is not None:
                engines[name] = {**identity, "version": version}
        new_state = {
            "version": STATE_VERSION,
            "last_update_check": state.get("last_update_check", 0),
            "engines": engines,
        }
        # Until the next program version: an environment that blocks the folder build is asked only once
        if folder_tried or state.get("folder_tried") == __version__:
            new_state["folder_tried"] = __version__
        if latest:
            new_state["last_update_check"] = self._clock()
        if new_state == state:
            return
        target = self._state_file()
        temp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temp, "x", encoding="utf-8") as f:
                json.dump(new_state, f, ensure_ascii=False, indent=1)
            replace_file(temp, target)
        except OSError as e:
            # Only costs a full check at the next start
            logger.info("引擎狀態檔無法寫入: %s", type(e).__name__)
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
