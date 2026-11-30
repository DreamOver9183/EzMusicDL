# -*- coding: utf-8 -*-
"""
Workbench Controller - Pure logic controller for the Parser Workbench.
Handles input classification, search/playlist parsing dispatch, cancellation,
polling queue synchronization, selection state, and batch imports.
Does not import tkinter or customtkinter.
"""

from dataclasses import dataclass
import logging
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from ytdlp_gui.core.input_classifier import (
    classify_youtube_input,
    filter_batch_input,
)
from ytdlp_gui.utils.error_translations import TranslatedError, analyze_error

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BatchImportSummary:
    added: int = 0
    duplicate: int = 0
    not_url: int = 0
    non_youtube: int = 0
    playlist_only: int = 0
    no_video: int = 0
    over_limit: int = 0


def describe_batch_summary(summary: BatchImportSummary) -> List[str]:
    """Generate user-facing Traditional Chinese summary strings for non-zero fields."""
    lines: List[str] = []
    if summary.added > 0:
        lines.append(f"成功加入 {summary.added} 首歌曲至佇列")
    if summary.duplicate > 0:
        lines.append(f"已略過 {summary.duplicate} 個同批重複項目")
    if summary.over_limit > 0:
        lines.append(f"已略過 {summary.over_limit} 個超過上限項目（單次批次最多 50 首）")
    if summary.playlist_only > 0:
        lines.append(f"已略過 {summary.playlist_only} 個純播放清單網址（請於解析列單獨貼上展開）")
    if summary.non_youtube > 0:
        lines.append(f"已略過 {summary.non_youtube} 個非 YouTube 網址")
    if summary.not_url > 0:
        lines.append(f"已略過 {summary.not_url} 行非網址文字")
    if summary.no_video > 0:
        lines.append(f"已略過 {summary.no_video} 個無效 YouTube 連結")
    return lines


def clipboard_prompt_candidate(
    text: Optional[str],
    already_seen: Any,
) -> Optional[str]:
    """
    Pure logic check for whether clipboard text should trigger a prompt banner.
    Returns the sanitized candidate URL if valid and unseen, or None.
    Rejects: empty text, text > 2048 chars, already seen URLs, non-YouTube URLs (no video_id/list_id).
    """
    if text is None:
        return None
    if len(text) > 2048:
        return None
    s = text.strip()
    if not s or len(s) > 2048:
        return None
    if already_seen and s in already_seen:
        return None

    classified = classify_youtube_input(s)
    if classified.video_id or classified.list_id:
        return s
    return None


class _DefaultParsers:
    """Default parser adapter calling core ytdlp_wrapper."""

    def search(self, query: str) -> Tuple[List[dict], str]:
        from ytdlp_gui.core import ytdlp_wrapper

        results = ytdlp_wrapper.search_youtube(query, max_results=8, timeout=30)
        err = ytdlp_wrapper.get_last_error() if not results else ""
        return results, err

    def playlist(self, url: str) -> Any:
        from ytdlp_gui.core import ytdlp_wrapper

        return ytdlp_wrapper.extract_playlist_entries(url, max_entries=50, timeout=30)


class WorkbenchController:
    """
    State machine and parse coordinator for the parser workbench.
    Thread-safe logic with decoupled UI polling.
    """

    def __init__(
        self,
        download_manager: Any,
        settings_manager: Any,
        parsers: Optional[Any] = None,
        run_in_thread: Optional[Callable[[Callable], None]] = None,
        terminate_parse: Optional[Callable[[], None]] = None,
    ):
        self.download_manager = download_manager
        self.settings_manager = settings_manager
        self._parsers = parsers or _DefaultParsers()
        self._run_in_thread = run_in_thread or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )
        if terminate_parse is not None:
            self._terminate_parse = terminate_parse
        else:
            self._terminate_parse = self._default_terminate_parse

        self._seq = 0
        self._phase = "idle"  # idle, loading, results, error
        self._candidates: List[dict] = []
        self._preview_index = 0
        self._selected: Set[int] = set()
        self._notice = ""
        self._can_expand_radio = False
        self._radio_original_url = ""
        self._error: Optional[TranslatedError] = None
        self._result_queue: queue.Queue = queue.Queue()
        self._shutdown = False
        self._blocked_reason: Optional[str] = None
        self._blocked_changed = False
        # Set by the main window. A request made before yt-dlp is ready waits in _waiting and starts
        # by itself; a newer request replaces it.
        self.engine_ready: Callable[[], bool] = lambda: True
        self.engine_wait_text: Callable[[], str] = lambda: ""
        self._waiting: Optional[Callable[[], None]] = None

    def _run_or_wait(self, worker: Callable[[], None]) -> None:
        if self.engine_ready():
            self._waiting = None
            self._run_in_thread(worker)
        else:
            self._waiting = worker
            self._notice = self.engine_wait_text()

    @property
    def waiting_for_engine(self) -> bool:
        return self._waiting is not None

    @staticmethod
    def _default_terminate_parse() -> None:
        try:
            from ytdlp_gui.core import process_tracker

            process_tracker.tracker.terminate_group("parse")
        except Exception:
            pass

    @property
    def phase(self) -> str:
        return self._phase

    @property
    def candidates(self) -> List[dict]:
        return list(self._candidates)

    @property
    def preview_index(self) -> int:
        return self._preview_index

    @property
    def selected(self) -> Set[int]:
        return set(self._selected)

    @property
    def notice(self) -> str:
        return self._notice

    @property
    def can_expand_radio(self) -> bool:
        return self._can_expand_radio

    @property
    def error(self) -> Optional[TranslatedError]:
        return self._error

    @property
    def blocked(self) -> bool:
        return self._blocked_reason is not None

    @property
    def blocked_reason(self) -> Optional[str]:
        return self._blocked_reason

    def set_blocked(self, reason: Optional[str]) -> None:
        """
        Block or unblock parsing operations during maintenance.
        When blocked, submit() returns "blocked", expand_radio() does nothing,
        and if currently parsing, the process is terminated and state returns
        from "loading" to "idle" showing the reason in notice.
        When unblocked (reason is None), blocked state and notice are cleared.
        """
        self._blocked_changed = True
        if reason is not None:
            self._blocked_reason = reason
            self._waiting = None
            self._notice = reason
            if self._phase == "loading":
                self._seq += 1
                self._terminate_parse()
                self._phase = "idle"
                self._candidates = []
                self._selected.clear()
                self._preview_index = 0
                self._can_expand_radio = False
                self._radio_original_url = ""
                self._error = None
        else:
            if self._blocked_reason is not None and self._notice == self._blocked_reason:
                self._notice = ""
            self._blocked_reason = None

    def submit(self, text: str) -> str:
        """Classify and trigger background search or playlist expansion."""
        if self._shutdown:
            return "empty"
        if self._blocked_reason is not None:
            self._notice = self._blocked_reason
            return "blocked"

        classified = classify_youtube_input(text)
        if classified.kind == "empty":
            return "empty"

        self._seq += 1
        current_seq = self._seq
        self._terminate_parse()
        self._phase = "loading"
        self._candidates = []
        self._selected.clear()
        self._preview_index = 0
        self._notice = ""
        self._error = None
        self._can_expand_radio = False
        self._radio_original_url = ""

        def _worker():
            try:
                if classified.kind == "keyword":
                    results, err = self._parsers.search(classified.query)
                    self._dispatch_search_outcome(current_seq, results, err, can_expand_radio=False)
                elif classified.kind == "single_url":
                    results, err = self._parsers.search(classified.url)
                    self._dispatch_search_outcome(current_seq, results, err, can_expand_radio=False)
                elif classified.kind == "radio_url":
                    results, err = self._parsers.search(classified.single_url)
                    self._dispatch_search_outcome(
                        current_seq,
                        results,
                        err,
                        can_expand_radio=True,
                        radio_url=classified.url,
                    )
                elif classified.kind == "playlist_url":
                    res = self._parsers.playlist(classified.url)
                    self._dispatch_playlist_outcome(current_seq, res)
            except Exception as exc:
                diag = analyze_error(exc)
                self._result_queue.put((current_seq, ("error", diag)))

        self._run_or_wait(_worker)
        return classified.kind

    def expand_radio(self) -> None:
        """Expand YouTube mix radio playlist into multi-track candidates."""
        if (
            self._shutdown
            or self._blocked_reason is not None
            or not self._can_expand_radio
            or not self._radio_original_url
        ):
            return

        self._seq += 1
        current_seq = self._seq
        target_url = self._radio_original_url
        self._terminate_parse()
        self._phase = "loading"
        self._candidates = []
        self._selected.clear()
        self._preview_index = 0
        self._can_expand_radio = False

        def _worker():
            try:
                res = self._parsers.playlist(target_url)
                self._dispatch_playlist_outcome(current_seq, res)
            except Exception as exc:
                diag = analyze_error(exc)
                self._result_queue.put((current_seq, ("error", diag)))

        self._run_or_wait(_worker)

    def _dispatch_search_outcome(
        self,
        seq: int,
        results: List[dict],
        err: str,
        can_expand_radio: bool = False,
        radio_url: str = "",
    ) -> None:
        if err == "已取消":
            return

        if not results:
            if err:
                diag = analyze_error(err)
            else:
                diag = TranslatedError(
                    code="NO_RESULTS",
                    category="youtube",
                    title="找不到符合的歌曲",
                    detail="找不到符合的歌曲，請換個關鍵字試試。",
                    suggestion="請確認關鍵字或網址是否正確。",
                    raw_excerpt="",
                )
            self._result_queue.put((seq, ("error", diag)))
        else:
            self._result_queue.put((seq, ("results", results, can_expand_radio, radio_url, "")))

    def _dispatch_playlist_outcome(self, seq: int, playlist_result: Any) -> None:
        err = getattr(playlist_result, "error", "")
        if err == "已取消":
            return

        entries = getattr(playlist_result, "entries", [])
        if err or not entries:
            diag = analyze_error(err) if err else TranslatedError(
                code="NO_RESULTS",
                category="youtube",
                title="找不到符合的歌曲",
                detail="播放清單內沒有找到可用的歌曲項目。",
                suggestion="請確認播放清單連結是否有效或設為公開。",
                raw_excerpt="",
            )
            self._result_queue.put((seq, ("error", diag)))
            return

        notices: List[str] = []
        if getattr(playlist_result, "truncated", False):
            notices.append("僅顯示前 50 首")
        skipped = getattr(playlist_result, "skipped_count", 0)
        if skipped > 0:
            notices.append(f"已略過 {skipped} 個私人或已刪除的項目")
        notice_text = " · ".join(notices)

        self._result_queue.put((seq, ("results", entries, False, "", notice_text)))

    def poll(self) -> bool:
        """Poll queued background results on main thread. Returns True if state changed."""
        if self._shutdown:
            return False

        changed = False
        if self._blocked_changed:
            self._blocked_changed = False
            changed = True

        if self._waiting is not None:
            if self.engine_ready():
                worker, self._waiting = self._waiting, None
                self._notice = ""
                self._run_in_thread(worker)
                changed = True
            elif self._notice != self.engine_wait_text():
                self._notice = self.engine_wait_text()
                changed = True

        while not self._result_queue.empty():
            try:
                seq, payload = self._result_queue.get_nowait()
            except queue.Empty:
                break

            if seq != self._seq or self._shutdown or self._blocked_reason is not None:
                continue

            tag = payload[0]
            if tag == "error":
                self._phase = "error"
                self._error = payload[1]
                self._candidates = []
                self._selected.clear()
                self._preview_index = 0
                self._notice = ""
                self._can_expand_radio = False
                self._radio_original_url = ""
                changed = True
            elif tag == "results":
                self._phase = "results"
                self._candidates = payload[1]
                self._can_expand_radio = payload[2]
                self._radio_original_url = payload[3]
                self._notice = payload[4]
                self._selected.clear()
                self._preview_index = 0
                self._error = None
                changed = True

        return changed

    def set_preview(self, index: int) -> None:
        """Change current preview candidate index."""
        if 0 <= index < len(self._candidates):
            self._preview_index = index

    def toggle_selected(self, index: int) -> None:
        """Toggle candidate selection at given index."""
        if 0 <= index < len(self._candidates):
            if index in self._selected:
                self._selected.remove(index)
            else:
                self._selected.add(index)

    def clear_selection(self) -> None:
        """Deselect all candidates."""
        self._selected.clear()

    def primary_label(self) -> str:
        """Return label for primary submission button."""
        if len(self._candidates) > 1 and self._selected:
            return f"加入已選 {len(self._selected)} 首至佇列"
        return "加入下載佇列"

    def can_submit(self) -> bool:
        """Determine if active candidates can be added to the queue."""
        return self._phase == "results" and bool(self._candidates)

    def add_selected(
        self,
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
    ) -> int:
        """
        Add selected (or current preview) tracks to download queue in single call.
        Returns number of newly added tracks.
        """
        if self._selected:
            entries = [
                self._candidates[i]
                for i in sorted(self._selected)
                if 0 <= i < len(self._candidates)
            ]
        elif 0 <= self._preview_index < len(self._candidates):
            entries = [self._candidates[self._preview_index]]
        else:
            entries = []

        if not entries:
            return 0

        unique_entries: List[dict] = []
        seen_urls: Set[str] = set()
        for e in entries:
            u = e.get("url")
            if u and u not in seen_urls:
                seen_urls.add(u)
                unique_entries.append(e)

        added = self.download_manager.add_entries(
            unique_entries,
            audio_format=audio_format,
            embed_thumbnail=embed_thumbnail,
        )
        self.clear_selection()
        return len(added)

    def import_batch(
        self,
        text: str,
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
    ) -> BatchImportSummary:
        """Filter and submit batch URLs to download manager."""
        filtered = filter_batch_input(text, limit=50)
        added_count = 0
        if filtered.urls:
            added_ids = self.download_manager.add_batch_downloads(
                filtered.urls,
                audio_format=audio_format,
                embed_thumbnail=embed_thumbnail,
            )
            added_count = len(added_ids)

        return BatchImportSummary(
            added=added_count,
            duplicate=filtered.duplicate_count,
            not_url=filtered.not_url_count,
            non_youtube=filtered.non_youtube_count,
            playlist_only=filtered.playlist_only_count,
            no_video=filtered.no_video_count,
            over_limit=filtered.over_limit_count,
        )

    def shutdown(self) -> None:
        """Cease parse operations and ignore upcoming background events."""
        self._shutdown = True
        self._waiting = None
        self._terminate_parse()
        while not self._result_queue.empty():
            try:
                self._result_queue.get_nowait()
            except queue.Empty:
                break
