# -*- coding: utf-8 -*-
"""
Normalize Controller - state machine for the volume normalization page.
Pure logic, no tkinter / customtkinter dependencies.

One coordinator thread runs at a time. It only puts events into a queue; poll() applies them on
the main thread, so rows are never touched by a background thread.
"""

from concurrent.futures import Future
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from ytdlp_gui.core import process_tracker, volume_normalizer
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.loudness import MSG_NO_FFMPEG
from ytdlp_gui.core.process_tracker import ProcessCancelled
from ytdlp_gui.core.volume_normalizer import Analysis, Plan
from ytdlp_gui.gui.library_model import scan_library

logger = logging.getLogger(__name__)

MAX_ANALYZE_WORKERS = 4
SHUTDOWN_WAIT_SECONDS = 2.0

MSG_UNEXPECTED = "處理時發生未預期的錯誤"
MSG_MAINTENANCE = "正在修復下載引擎，完成後再試"

OP_SCAN = "scan"
OP_ANALYZE = "analyze"
OP_APPLY = "apply"
OP_UNDO = "undo"

# Row states
PENDING = "pending"
WORKING = "working"
ANALYZED = "analyzed"
DONE = "done"
UNDONE = "undone"
ERROR = "error"


@dataclass
class Row:
    path: Path
    name: str
    format_label: str
    size: int
    mtime: float
    state: str = PENDING
    analysis: Optional[Analysis] = None
    message: str = ""


@dataclass(frozen=True)
class RowText:
    name: str
    format_label: str
    volume: str
    gain: str
    applied: str
    status: str
    tone: str  # normal, muted, success, warning, danger


@dataclass(frozen=True)
class Summary:
    total: int
    analyzed: int
    to_adjust: int
    can_undo: int
    errors: int


def format_gain(value: float) -> str:
    rounded = round(value, 1)
    return "0.0 dB" if rounded == 0 else f"{rounded:+.1f} dB"


def describe_row(row: Row, target_db: float, prevent_clipping: bool) -> RowText:
    """Texts for one table row. Pure function."""
    analysis = row.analysis
    volume = gain = applied = ""
    plan = Plan(0, 0.0)
    if analysis is not None:
        volume = f"{analysis.volume_db:.1f} dB"
        if analysis.adjustable:
            plan = volume_normalizer.plan_gain(analysis, target_db, prevent_clipping)
            gain = format_gain(plan.gain_db)
            if analysis.undo_units:
                applied = format_gain(analysis.applied_db)

    if row.state == WORKING:
        status, tone = "處理中", "normal"
    elif row.state == ERROR:
        status, tone = row.message, "danger"
    elif analysis is None:
        status, tone = "尚未分析", "muted"
    elif not analysis.adjustable:
        status, tone = analysis.note, "muted"
    elif plan.units:
        status = {
            volume_normalizer.LIMIT_CLIPPING: "待調整（避免破音）",
            volume_normalizer.LIMIT_RANGE: "待調整（已達可調範圍）",
        }.get(plan.limit, "待調整")
        tone = "warning" if plan.limit else "normal"
        if row.state == UNDONE:
            status, tone = "已還原", "normal"
    elif plan.limit == volume_normalizer.LIMIT_CLIPPING:
        status, tone = "再調大會破音，維持原狀", "warning"
    elif plan.limit:
        status, tone = "已達可調範圍", "warning"
    elif row.state == DONE:
        status, tone = "已標準化", "success"
    elif row.state == UNDONE:
        status, tone = "已還原", "normal"
    else:
        status, tone = "已符合目標", "success"
    return RowText(row.name, row.format_label, volume, gain, applied, status, tone)


class NormalizeController:
    """Coordinates scanning, analysis, adjustment and undo for one folder."""

    def __init__(
        self,
        settings_manager: Any,
        default_folder: Callable[[], str],
        scan: Optional[Callable[[str], Any]] = None,
        analyze: Optional[Callable[..., Analysis]] = None,
        apply_gain: Optional[Callable[..., Analysis]] = None,
        undo_gain: Optional[Callable[..., Analysis]] = None,
        workers: Optional[int] = None,
    ):
        self.settings_manager = settings_manager
        self._default_folder = default_folder
        self._scan = scan or scan_library
        self._analyze = analyze or volume_normalizer.analyze_file
        self._apply = apply_gain or volume_normalizer.apply_gain
        self._undo = undo_gain or volume_normalizer.undo_gain
        self._workers = max(1, workers or min(MAX_ANALYZE_WORKERS, os.cpu_count() or 1))

        self.rows: List[Row] = []
        self.operation = ""
        self.done_count = 0
        self.total_count = 0
        self.error = ""
        self.message = ""
        self.custom_folder = ""
        self.folder = ""
        self.target_db = self._load_target()
        self.prevent_clipping = bool(settings_manager.get("normalize_prevent_clipping", True))

        self._events: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self._sequence = 0
        self._cancel = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ok_count = 0
        self._error_count = 0
        self._was_stopped = False
        self._applying = False
        self._is_shutdown = False

    # -- settings -------------------------------------------------------------------------

    def _load_target(self) -> float:
        try:
            value = float(self.settings_manager.get("normalize_target_db", 0))
        except (TypeError, ValueError):
            return volume_normalizer.TARGET_DEFAULT_DB
        # NaN fails both comparisons
        if volume_normalizer.TARGET_MIN_DB <= value <= volume_normalizer.TARGET_MAX_DB:
            return value
        return volume_normalizer.TARGET_DEFAULT_DB

    def set_target(self, value: float) -> None:
        if self.is_writing:
            return
        low, high = volume_normalizer.TARGET_MIN_DB, volume_normalizer.TARGET_MAX_DB
        self.target_db = min(high, max(low, float(value)))
        self.settings_manager.set("normalize_target_db", self.target_db)
        self.settings_manager.save_settings()

    def set_prevent_clipping(self, enabled: bool) -> None:
        if self.is_writing:
            return
        self.prevent_clipping = bool(enabled)
        self.settings_manager.set("normalize_prevent_clipping", self.prevent_clipping)
        self.settings_manager.save_settings()

    # -- state ----------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        """An operation the user can stop is running. A folder scan is not one."""
        return self.operation in (OP_ANALYZE, OP_APPLY, OP_UNDO)

    @property
    def is_writing(self) -> bool:
        return self.operation in (OP_APPLY, OP_UNDO)

    @property
    def stopping(self) -> bool:
        return self.busy and self._cancel.is_set()

    @property
    def uses_default_folder(self) -> bool:
        return not self.custom_folder

    def current_folder(self) -> str:
        return self.custom_folder or self._default_folder()

    def plan_for(self, row: Row) -> Plan:
        if row.analysis is None:
            return Plan(0, 0.0)
        return volume_normalizer.plan_gain(row.analysis, self.target_db, self.prevent_clipping)

    def summary(self) -> Summary:
        return Summary(
            total=len(self.rows),
            analyzed=sum(1 for r in self.rows if r.analysis is not None),
            to_adjust=sum(1 for r in self.rows if self.plan_for(r).units),
            can_undo=sum(1 for r in self.rows if r.analysis is not None and r.analysis.undo_units),
            errors=sum(1 for r in self.rows if r.state == ERROR),
        )

    # -- folder ---------------------------------------------------------------------------

    def choose_folder(self, folder: str) -> bool:
        """Use another folder, or the download folder when empty. Refused while busy."""
        if self.busy:
            return False
        self.custom_folder = folder
        self.refresh()
        return True

    def refresh(self) -> None:
        """Rescan in the background. Analyses of unchanged files are kept."""
        if self._is_shutdown or self.busy:
            return
        folder = self.current_folder()
        if folder != self.folder:
            self.rows = []
            self.message = ""
        self.folder = folder
        self.error = ""
        self._start(OP_SCAN, self._scan_worker, folder)

    def _scan_worker(self, seq: int, folder: str) -> None:
        self._events.put((seq, "scanned", self._scan(folder)))

    def _apply_scan(self, result: Any) -> None:
        if result.error:
            self.error = result.error
            self.rows = []
            return
        known: Dict[Path, Row] = {row.path: row for row in self.rows}
        rows = []
        for track in result.tracks:
            old = known.get(track.path)
            if old is not None and (old.size, old.mtime) == (track.size, track.mtime):
                rows.append(old)
                continue
            rows.append(
                Row(
                    path=track.path,
                    name=track.name,
                    format_label=track.format_label,
                    size=track.size,
                    mtime=track.mtime,
                )
            )
        self.rows = rows

    # -- operations -----------------------------------------------------------------------

    def analyze(self) -> bool:
        """Measure every file that has no result yet; with nothing left, measure all again."""
        return self._run(OP_ANALYZE)

    def apply(self) -> bool:
        return self._run(OP_APPLY)

    def undo(self) -> bool:
        return self._run(OP_UNDO)

    def _run(self, operation: str) -> bool:
        if self._is_shutdown or self.operation or not self.rows:
            return False
        if process_tracker.tracker.in_maintenance:
            self.message = MSG_MAINTENANCE
            return False
        missing = [i for i, row in enumerate(self.rows) if row.analysis is None]
        if operation == OP_ANALYZE and not missing:
            missing = list(range(len(self.rows)))
            for row in self.rows:
                row.analysis = None
        for i in missing:
            self.rows[i].state = PENDING
            self.rows[i].message = ""
        # M4A cannot be changed, so it is only measured when the user asks for an analysis
        if operation != OP_ANALYZE:
            missing = [i for i in missing if self.rows[i].path.suffix.lower() != ".m4a"]

        self.message = ""
        self.done_count = 0
        self.total_count = len(missing)
        self._ok_count = 0
        self._error_count = 0
        self._was_stopped = False
        self._applying = False
        jobs = [(i, row.path, row.analysis) for i, row in enumerate(self.rows)]
        return self._start(
            operation, self._operation_worker, operation, jobs, missing, self.target_db, self.prevent_clipping
        )

    def cancel(self) -> None:
        """Stop the running operation. A file being written is finished or left untouched."""
        if not self.busy:
            return
        cancel = self._cancel
        cancel.set()
        # Killing several FFmpeg processes takes most of a second
        try:
            threading.Thread(
                target=process_tracker.tracker.cancel, args=(cancel,), name="normalize-cancel", daemon=True
            ).start()
        except RuntimeError:
            process_tracker.tracker.cancel(cancel)

    def shutdown(self) -> None:
        """Stop without UI callbacks; waits briefly so a half-written temporary file is removed."""
        self._is_shutdown = True
        self._sequence += 1
        process_tracker.tracker.cancel(self._cancel)
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(SHUTDOWN_WAIT_SECONDS)

    def _start(self, operation: str, target: Callable[..., None], *args: Any) -> bool:
        self._sequence += 1
        self.operation = operation
        self._cancel = threading.Event()
        seq = self._sequence

        def _main() -> None:
            try:
                target(seq, *args)
            except Exception as exc:
                logger.error("音量標準化作業失敗: %s", type(exc).__name__)
                self._events.put((seq, "failed", MSG_UNEXPECTED))
            finally:
                self._events.put((seq, "finished", None))

        self._thread = threading.Thread(target=_main, name="normalize", daemon=True)
        try:
            self._thread.start()
        except RuntimeError:  # out of threads: do not stay busy forever
            self._thread = None
            self.operation = ""
            self.message = MSG_UNEXPECTED
            return False
        return True

    def _operation_worker(
        self,
        seq: int,
        operation: str,
        jobs: List[Tuple[int, Path, Optional[Analysis]]],
        missing: List[int],
        target_db: float,
        prevent_clipping: bool,
    ) -> None:
        cancel = self._cancel
        analyses: Dict[int, Analysis] = {i: a for i, _, a in jobs if a is not None}
        paths = {i: path for i, path, _ in jobs}
        self._analyze_all(seq, missing, paths, analyses, cancel)
        if operation == OP_ANALYZE or cancel.is_set():
            return

        for folder in {paths[i].parent for i, _, _ in jobs}:
            volume_normalizer.remove_stale_temp_files(folder)

        work: List[Tuple[int, Callable[[], Analysis]]] = []
        for i, _, _ in jobs:
            analysis = analyses.get(i)
            if analysis is None:
                continue
            if operation == OP_APPLY:
                units = volume_normalizer.plan_gain(analysis, target_db, prevent_clipping).units
                if units:
                    work.append((i, lambda a=analysis, u=units: self._apply(a, u, cancel)))
            elif analysis.undo_units:
                work.append((i, lambda a=analysis: self._undo(a, cancel)))

        self._events.put((seq, "stage", len(work)))
        done_state = DONE if operation == OP_APPLY else UNDONE
        for i, action in work:
            if cancel.is_set():
                return
            self._events.put((seq, "working", i))
            self._one(seq, i, action, done_state)

    def _one(self, seq: int, index: int, action: Callable[[], Analysis], state: str) -> Optional[Analysis]:
        """Run one file. The event always releases the row, whatever happens."""
        try:
            analysis = action()
        except ProcessCancelled:
            self._events.put((seq, "stopped", index))
        except GainError as exc:
            self._events.put((seq, "error", index, str(exc)))
        except Exception as exc:
            logger.error("音量標準化單檔失敗: %s", type(exc).__name__)
            self._events.put((seq, "error", index, MSG_UNEXPECTED))
        else:
            self._events.put((seq, "result", index, analysis, state))
            return analysis
        return None

    def _analyze_all(
        self,
        seq: int,
        missing: List[int],
        paths: Dict[int, Path],
        analyses: Dict[int, Analysis],
        cancel: threading.Event,
    ) -> None:
        todo: "queue.SimpleQueue[int]" = queue.SimpleQueue()
        for i in missing:
            todo.put(i)

        def _worker(future: Future) -> None:
            try:
                while not cancel.is_set():
                    try:
                        i = todo.get_nowait()
                    except queue.Empty:
                        break
                    self._events.put((seq, "working", i))
                    result = self._one(seq, i, lambda p=paths[i]: self._analyze(p, cancel), ANALYZED)
                    if result is not None:
                        analyses[i] = result
            finally:
                future.set_result(None)

        futures = []
        for number in range(min(self._workers, len(missing))):
            future: Future = Future()
            try:
                threading.Thread(
                    target=_worker, args=(future,), name=f"normalize-analyze-{number}", daemon=True
                ).start()
            except RuntimeError:  # out of threads: continue with the ones that did start
                break
            futures.append(future)
        if not futures:
            _worker(Future())
        for future in futures:
            future.result()

    # -- events ---------------------------------------------------------------------------

    def poll(self) -> bool:
        """Apply queued events on the main thread. Returns True when anything changed."""
        if self._is_shutdown:
            return False
        changed = False
        while True:
            try:
                event = self._events.get_nowait()
            except queue.Empty:
                return changed
            if event[0] != self._sequence:
                continue
            self._handle(event[1], event[2:])
            changed = True

    def _handle(self, kind: str, args: Tuple[Any, ...]) -> None:
        if kind == "scanned":
            self._apply_scan(args[0])
        elif kind == "stage":
            self._applying = args[0] > 0
            self.done_count, self.total_count, self._ok_count = 0, args[0], 0
        elif kind == "working":
            self.rows[args[0]].state = WORKING
        elif kind == "stopped":
            # Also without cancel(): repairing the engines stops running processes
            self._was_stopped = True
            self._restore(self.rows[args[0]])
        elif kind == "error":
            row = self.rows[args[0]]
            row.state, row.message = ERROR, args[1]
            row.analysis = None
            self.done_count += 1
            self._error_count += 1
        elif kind == "result":
            row = self.rows[args[0]]
            row.analysis, row.state, row.message = args[1], args[2], ""
            row.size = args[1].stamp.size  # the modification time is kept
            self.done_count += 1
            self._ok_count += 1
        elif kind == "failed":
            self.message = args[0]
            for row in self.rows:
                if row.state == WORKING:
                    self._restore(row)
        elif kind == "finished":
            self._finish()

    @staticmethod
    def _restore(row: Row) -> None:
        row.state = ANALYZED if row.analysis is not None else PENDING

    def _finish(self) -> None:
        operation = self.operation
        stopped = self._was_stopped or self._cancel.is_set()
        self.operation = ""
        if self.message or operation == OP_SCAN:
            return
        if any(row.message == MSG_NO_FFMPEG for row in self.rows):
            self.message = MSG_NO_FFMPEG
            return
        ok = self._ok_count
        tail = f"，{self._error_count} 首失敗" if self._error_count else ""
        if operation == OP_ANALYZE:
            self.message = f"已分析 {ok} 首{tail}"
        elif operation == OP_APPLY:
            self.message = f"已標準化 {ok} 首{tail}" if self._applying else f"沒有調整任何歌曲{tail}"
        else:
            self.message = f"已還原 {ok} 首{tail}" if self._applying else f"沒有還原任何歌曲{tail}"
        if stopped:
            self.message = f"已停止：{self.message}"
