# -*- coding: utf-8 -*-
"""
Library Controller - Asynchronous state machine and search/selection coordinator
for My Music (Milestone M10). Pure logic, no tkinter / customtkinter dependencies.
"""

from pathlib import Path
import queue
import threading
from typing import Any, Callable, List, Optional, Tuple, Union

from ytdlp_gui.gui.library_model import (
    ScanResult,
    Track,
    filter_tracks,
    scan_library_with_folders,
    sort_tracks,
    valid_sort,
    visible_tracks,
)
from ytdlp_gui.utils.recycle_bin import MSG_FAILED, move_to_recycle_bin


class LibraryController:
    """Coordinates background library scans, queries, and selection states."""

    def __init__(
        self,
        folder_provider: Callable[[], Any],
        scan: Optional[Callable[[Any], ScanResult]] = None,
        run_in_thread: Optional[Callable[..., Any]] = None,
        sort: str = "",
        recycle: Optional[Callable[..., Tuple[bool, str]]] = None,
    ):
        self.folder_provider = folder_provider
        self._scan = scan or scan_library_with_folders
        self._run_in_thread = run_in_thread or self._default_run_in_thread

        self.phase: str = "idle"  # idle, scanning, ready, error
        self.error: str = ""
        self.folder: str = ""
        self.total: int = 0
        self.query: str = ""
        self.matches: List[Track] = []
        self.visible: List[Track] = []
        self.hidden_count: int = 0
        self.selected: Optional[Track] = None

        self._all_tracks: List[Track] = []
        self._seq: int = 0
        self._queue: queue.Queue = queue.Queue()
        self._is_shutdown: bool = False
        self.sort: str = valid_sort(sort)
        # Moving a file to the recycle bin. One at a time; the result waits for pop_recycled().
        self._recycle = recycle or move_to_recycle_bin
        self.recycling: bool = False
        self._recycle_results: queue.Queue = queue.Queue()
        self._recycled: Optional[Tuple[Track, bool, str]] = None

    def _arrange(self) -> None:
        self.matches = sort_tracks(filter_tracks(self._all_tracks, self.query), self.sort)
        self.visible, self.hidden_count = visible_tracks(self.matches, 100)

    def set_sort(self, key: str) -> None:
        self.sort = valid_sort(key)
        self._arrange()

    def recycle(self, track: Track) -> bool:
        """Start moving this song to the recycle bin in the background. False while one is being moved."""
        if self._is_shutdown or self.recycling:
            return False
        self.recycling = True

        def _worker() -> None:
            try:
                ok, message = self._recycle(track.path, track.size, track.mtime)
            except Exception:
                ok, message = False, MSG_FAILED
            self._recycle_results.put((track, ok, message))

        self._run_in_thread(_worker)
        return True

    def pop_recycled(self) -> Optional[Tuple[Track, bool, str]]:
        """(track, moved, message) of the last attempt, once."""
        result, self._recycled = self._recycled, None
        return result

    @staticmethod
    def _default_run_in_thread(fn: Callable[..., Any], *args: Any) -> None:
        t = threading.Thread(target=fn, args=args, daemon=True)
        t.start()

    def refresh(self) -> None:
        """Trigger a background scan of the current folder. Discards outdated in-flight scans."""
        if self._is_shutdown:
            return

        folder_val = self.folder_provider()
        folder_str = str(folder_val) if folder_val is not None else ""

        # If target folder changed, clear old list and selection immediately
        if self.folder and folder_str != self.folder:
            self._all_tracks = []
            self.matches = []
            self.visible = []
            self.hidden_count = 0
            self.total = 0
            self.selected = None

        self.folder = folder_str
        self._seq += 1
        seq = self._seq
        self.phase = "scanning"

        def _worker(s: int, f: str) -> None:
            try:
                result = self._scan(f)
                self._queue.put((s, f, result, None))
            except Exception as exc:
                self._queue.put((s, f, None, exc))

        self._run_in_thread(_worker, seq, folder_str)

    def poll(self) -> bool:
        """
        Poll pending background scan results on the main thread.
        Applies only the result matching the current sequence number.
        Returns True if state changed, False otherwise.
        """
        if self._is_shutdown:
            return False

        recycled = False
        if not self._recycle_results.empty():
            self._recycled = self._recycle_results.get_nowait()
            self.recycling = False
            recycled = True

        latest_item = None
        while not self._queue.empty():
            try:
                item = self._queue.get_nowait()
                seq = item[0]
                if seq == self._seq:
                    latest_item = item
            except queue.Empty:
                break

        if latest_item is None:
            return recycled

        seq, folder_str, res, exc = latest_item
        self.folder = folder_str

        if exc is not None:
            self.phase = "error"
            self.error = "無法讀取存檔資料夾"
            self._all_tracks = []
            self.total = 0
            self.matches = []
            self.visible = []
            self.hidden_count = 0
            self.selected = None
            return True

        if res.error:
            self.phase = "error"
            self.error = res.error
            self._all_tracks = []
            self.total = 0
            self.matches = []
            self.visible = []
            self.hidden_count = 0
            self.selected = None
            return True

        self.phase = "ready"
        self.error = ""
        self._all_tracks = list(res.tracks)
        self.total = len(self._all_tracks)
        self._arrange()

        # Retain selection if track still exists (using updated Track instance)
        if self.selected is not None:
            found = next((t for t in self._all_tracks if t.path == self.selected.path), None)
            self.selected = found

        return True

    def set_query(self, text: str) -> None:
        """Update query filter across all scanned tracks. Retains selection."""
        self.query = text or ""
        self._arrange()

    def select(self, path: Union[str, Path, None]) -> None:
        """Select a track by its path. Ignored if not found in list."""
        if path is None:
            return
        try:
            target_p = Path(path)
        except Exception:
            return

        found = next((t for t in self._all_tracks if t.path == target_p), None)
        if found is not None:
            self.selected = found

    def clear_selection(self) -> None:
        """Clear active selection."""
        self.selected = None

    def shutdown(self) -> None:
        """Shut down controller. Further refresh has no effect; poll returns False."""
        self._is_shutdown = True
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
