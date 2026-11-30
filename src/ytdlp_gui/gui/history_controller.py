# -*- coding: utf-8 -*-
"""Download history page: state and background queries. Knows nothing about Tk."""

import logging
import queue
import threading
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from ytdlp_gui.core.audio_formats import get_audio_format
from ytdlp_gui.core.history_manager import HistoryRecord

logger = logging.getLogger(__name__)

PAGE_SIZE = 200
FILTERS: Tuple[Tuple[str, str], ...] = (("", "全部"), ("completed", "完成"), ("failed", "失敗"))
MSG_UNREADABLE = "無法讀取下載紀錄。下載不受影響。"
MSG_REMOVED = "已移除這筆紀錄"
MSG_CLEARED = "已清除全部紀錄"
MSG_CHANGE_FAILED = "無法變更下載紀錄，請稍後再試"


def describe_record(record: HistoryRecord) -> Tuple[str, str, str, str, str]:
    """Cells: time, title, uploader, format, result."""
    try:
        when = datetime.fromtimestamp(record.updated_at).strftime("%Y/%m/%d %H:%M")
    except (ValueError, OSError, OverflowError):
        when = ""
    label = get_audio_format(record.audio_format).label if record.audio_format else ""
    return (when, record.title or record.url, record.uploader, label, "完成" if record.status == "completed" else "失敗")


class HistoryController:
    def __init__(
        self,
        history: Any,
        run_in_thread: Optional[Callable[[Callable[[], None]], None]] = None,
    ):
        self._history = history
        self._run_in_thread = run_in_thread or (
            lambda fn: threading.Thread(target=fn, name="history", daemon=True).start()
        )
        self._events: "queue.Queue[Tuple[int, str, Any]]" = queue.Queue()
        self._seq = 0
        self._shutdown = False
        self.text = ""
        self.status = ""
        self.limit = PAGE_SIZE
        self.records: List[HistoryRecord] = []
        self.total = 0
        self.loading = False
        self.error = ""
        self.message = ""

    # -- reading -----------------------------------------------------------------------------

    def refresh(self) -> None:
        if self._shutdown:
            return
        self._seq += 1
        seq, text, status, limit = self._seq, self.text, self.status, self.limit
        self.loading = True

        def work() -> None:
            try:
                result = self._history.search(text, status, limit)
            except Exception as e:
                logger.error("讀取下載紀錄失敗: %s", type(e).__name__)
                result = None
            self._events.put((seq, "records", result))

        self._run_in_thread(work)

    def set_text(self, text: str) -> None:
        if text != self.text:
            self.text = text
            self.limit = PAGE_SIZE
            self.refresh()

    def set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self.limit = PAGE_SIZE
            self.refresh()

    @property
    def has_more(self) -> bool:
        return len(self.records) < self.total

    def load_more(self) -> None:
        if self.has_more and not self.loading:
            self.limit += PAGE_SIZE
            self.refresh()

    # -- changing (records only, never music files) ---------------------------------------------

    def remove(self, record_id: str) -> None:
        self._change(lambda: self._history.delete([record_id]) == 1, MSG_REMOVED)

    def clear_all(self) -> None:
        self._change(self._history.clear, MSG_CLEARED)

    def _change(self, action: Callable[[], bool], done: str) -> None:
        if self._shutdown:
            return

        def work() -> None:
            try:
                ok = bool(action())
            except Exception as e:
                logger.error("變更下載紀錄失敗: %s", type(e).__name__)
                ok = False
            self._events.put((0, "changed", done if ok else MSG_CHANGE_FAILED))

        self._run_in_thread(work)

    # -- main thread -------------------------------------------------------------------------------

    def poll(self) -> bool:
        changed = False
        while not self._shutdown:
            try:
                seq, kind, value = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "changed":
                self.message = value
                self.refresh()
                changed = True
            elif seq == self._seq:
                self.loading = False
                self.error = MSG_UNREADABLE if value is None else ""
                self.records, self.total = value if value is not None else ([], 0)
                changed = True
        return changed

    def summary(self) -> str:
        if self.error:
            return self.error
        shown = len(self.records)
        text = f"共 {self.total} 筆" + (f"，顯示最新的 {shown} 筆" if shown < self.total else "")
        return f"{self.message}　{text}" if self.message else text

    def record(self, record_id: str) -> Optional[HistoryRecord]:
        return self.by_id().get(record_id)

    def by_id(self) -> Dict[str, HistoryRecord]:
        return {r.id: r for r in self.records}

    def shutdown(self) -> None:
        self._shutdown = True
