# -*- coding: utf-8 -*-
"""
Tests for UI Event Bridge (Milestone M7).
Validates thread safety, periodic batch deduplication, exception isolation,
and lifecycle shutdown without creating any Tk root window.
"""

import threading
from typing import Callable, List, Tuple
import pytest

from ytdlp_gui.gui.ui_event_bridge import UiEventBridge


class FakeRoot:
    """Mock Tk root supporting after, after_cancel, and manual tick triggers."""

    def __init__(self):
        self.call_history: List[Tuple[str, tuple]] = []
        self.scheduled: dict = {}
        self.canceled: set = set()
        self._counter = 0

    def after(self, interval_ms: int, callback: Callable) -> str:
        self.call_history.append(("after", (interval_ms, callback)))
        self._counter += 1
        call_id = f"after_id_{self._counter}"
        self.scheduled[call_id] = (interval_ms, callback)
        return call_id

    def after_cancel(self, call_id: str) -> None:
        self.call_history.append(("after_cancel", (call_id,)))
        self.canceled.add(call_id)
        self.scheduled.pop(call_id, None)

    def trigger_tick(self) -> None:
        """Simulate passage of timer on Tk main thread."""
        current_scheduled = list(self.scheduled.items())
        for cid, (interval_ms, cb) in current_scheduled:
            if cid not in self.canceled:
                self.scheduled.pop(cid, None)
                cb()


class FakeDownloadManager:
    """Mock DownloadManager supporting add_listener and event emission."""

    def __init__(self):
        self.listeners: List[Callable[[str, str], None]] = []

    def add_listener(self, callback: Callable[[str, str], None]) -> Callable[[], None]:
        self.listeners.append(callback)

        def unsubscribe():
            if callback in self.listeners:
                self.listeners.remove(callback)

        return unsubscribe

    def emit(self, event: str, download_id: str) -> None:
        for cb in list(self.listeners):
            cb(event, download_id)


def test_background_listener_does_not_call_root():
    """Events emitted from background threads must not invoke any root Tk methods."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    # Initial setup schedules 1 after callback
    assert len(root.call_history) == 1
    assert root.call_history[0][0] == "after"
    assert root.call_history[0][1][0] == 250

    # Emit events from background worker threads
    def _bg_emit():
        for i in range(20):
            dm.emit("progress", f"task_{i}")

    t = threading.Thread(target=_bg_emit)
    t.start()
    t.join()

    # Verify events were placed in the bridge queue before asserting root was not called
    assert bridge._queue.qsize() == 20
    # Verify no new calls were made to root from the background thread
    assert len(root.call_history) == 1


def test_batching_and_deduplication_50_events():
    """50 rapid events in one cycle are deduplicated preserving first-seen order and called once."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    received_batches: List[List[Tuple[str, str]]] = []
    bridge.subscribe(lambda batch: received_batches.append(batch))

    # Emit 50 events with duplicates
    events_to_emit = [
        ("added", "item_1"),
        ("added", "item_1"),
        ("progress", "item_1"),
        ("added", "item_2"),
        ("progress", "item_1"),
        ("completed", "item_1"),
    ] * 8 + [("cookie_status", "")] * 2

    assert len(events_to_emit) == 50

    for ev, i_id in events_to_emit:
        dm.emit(ev, i_id)

    # Trigger one timer tick
    root.trigger_tick()

    assert len(received_batches) == 1
    batch = received_batches[0]

    # Expected unique order:
    expected_unique = [
        ("added", "item_1"),
        ("progress", "item_1"),
        ("added", "item_2"),
        ("completed", "item_1"),
        ("cookie_status", ""),
    ]
    assert batch == expected_unique


def test_no_events_does_not_call_subscribers():
    """When no events were emitted during a period, subscribers are not called."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    called = False

    def _handler(batch):
        nonlocal called
        called = True

    bridge.subscribe(_handler)
    root.trigger_tick()

    assert not called


def test_subscriber_exception_isolation():
    """An exception in one subscriber does not disrupt other subscribers or future ticks."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    sub2_batches: List[List[Tuple[str, str]]] = []

    def _broken_handler(batch):
        raise RuntimeError("Subscriber explosion!")

    def _good_handler(batch):
        sub2_batches.append(batch)

    bridge.subscribe(_broken_handler)
    bridge.subscribe(_good_handler)

    dm.emit("added", "task_x")
    root.trigger_tick()

    assert len(sub2_batches) == 1
    assert sub2_batches[0] == [("added", "task_x")]

    # Next tick continues to operate
    dm.emit("completed", "task_x")
    root.trigger_tick()
    assert len(sub2_batches) == 2


def test_unsubscribe():
    """Unsubscribing prevents future batch deliveries to that handler."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    batches: List[List[Tuple[str, str]]] = []
    unsub = bridge.subscribe(lambda b: batches.append(b))

    dm.emit("added", "1")
    root.trigger_tick()
    assert len(batches) == 1

    # Unsubscribe
    unsub()

    dm.emit("added", "2")
    root.trigger_tick()
    assert len(batches) == 1


def test_stop_behavior():
    """stop() removes download manager listener, cancels timer, and stops dispatch."""
    root = FakeRoot()
    dm = FakeDownloadManager()
    bridge = UiEventBridge(root, dm, interval_ms=250)

    assert len(dm.listeners) == 1
    batches: List[List[Tuple[str, str]]] = []
    bridge.subscribe(lambda b: batches.append(b))

    bridge.stop()

    assert len(dm.listeners) == 0
    assert len(root.canceled) == 1

    # Emitting events or triggering ticks does not invoke subscribers
    dm.emit("added", "1")
    root.trigger_tick()
    assert len(batches) == 0

    # Repeated stop() call is safe
    bridge.stop()
