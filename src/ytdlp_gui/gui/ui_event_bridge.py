# -*- coding: utf-8 -*-
"""
UI Event Bridge - Thread-safe periodic dispatch of background events to GUI.
Batches events up to 4 times per second (250ms), deduplicates while preserving order,
and completely decouples background worker threads from Tk mainloop.
"""

import logging
import queue
import threading
from typing import Any, Callable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

EventItem = Tuple[str, str]
EventHandler = Callable[[List[EventItem]], None]
UnsubscribeFn = Callable[[], None]


class UiEventBridge:
    """
    Bridge connecting background download events to the Tkinter main thread.

    Listens to DownloadManager callbacks on any thread without calling Tk methods,
    queues them, and flushes periodically on the main thread via root.after.
    """

    def __init__(self, root: Any, download_manager: Any, interval_ms: int = 250):
        self.root = root
        self.download_manager = download_manager
        self.interval_ms = interval_ms

        self._queue: queue.Queue[EventItem] = queue.Queue()
        self._subscribers: List[EventHandler] = []
        self._lock = threading.Lock()
        self._after_id: Optional[str] = None
        self._stopped = False

        self._unsubscribe_manager: Optional[Callable[[], None]] = None
        if hasattr(self.download_manager, "add_listener"):
            self._unsubscribe_manager = self.download_manager.add_listener(
                self._on_background_event
            )

        self._schedule_tick()

    def _on_background_event(self, event: str, download_id: str) -> None:
        """
        Background listener callback executed on any thread.
        MUST NOT invoke any Tk/root methods. Only puts into thread-safe queue.
        """
        if self._stopped:
            return
        self._queue.put((event, download_id))

    def _schedule_tick(self) -> None:
        """Schedule next periodic batch flush on Tk main thread."""
        if self._stopped or self.root is None:
            return
        try:
            self._after_id = self.root.after(self.interval_ms, self._on_tick)
        except Exception:
            self._after_id = None

    def _on_tick(self) -> None:
        """Main-thread tick: drains queue, deduplicates events, and notifies subscribers."""
        if self._stopped:
            return

        batch: List[EventItem] = []
        seen: Set[EventItem] = set()

        while not self._queue.empty():
            try:
                item = self._queue.get_nowait()
                if item not in seen:
                    seen.add(item)
                    batch.append(item)
            except queue.Empty:
                break

        if batch:
            with self._lock:
                subscribers = list(self._subscribers)

            for handler in subscribers:
                if self._stopped:
                    break
                try:
                    handler(batch)
                except Exception as exc:
                    logger.error(
                        "UI 事件橋接處理常式發生例外，已隔離: %s", exc, exc_info=True
                    )

        if not self._stopped:
            self._schedule_tick()

    def subscribe(self, handler: EventHandler) -> UnsubscribeFn:
        """
        Register an event batch handler.

        Returns an unsubscribe callable.
        """
        with self._lock:
            self._subscribers.append(handler)

        def unsubscribe() -> None:
            self.unsubscribe(handler)

        return unsubscribe

    def unsubscribe(self, handler: EventHandler) -> None:
        """Unregister a previously registered event handler."""
        with self._lock:
            if handler in self._subscribers:
                self._subscribers.remove(handler)

    def stop(self) -> None:
        """
        Cancel listener registration and scheduled after callback.
        Safe to call multiple times. No subscribers are invoked after stop().
        """
        with self._lock:
            if self._stopped:
                return
            self._stopped = True

            if self._unsubscribe_manager:
                try:
                    self._unsubscribe_manager()
                except Exception:
                    pass
                self._unsubscribe_manager = None

            if self._after_id is not None and self.root is not None:
                try:
                    self.root.after_cancel(self._after_id)
                except Exception:
                    pass
                self._after_id = None

            while not self._queue.empty():
                try:
                    self._queue.get_nowait()
                except queue.Empty:
                    break
