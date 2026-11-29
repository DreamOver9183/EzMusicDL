# -*- coding: utf-8 -*-
"""
Tests for NotificationManager thread safety and queued dispatch (Milestone M11a).
Verifies that background thread calls never invoke Tk methods directly,
notifications are processed on main thread during poll, and stop cancels timers.
"""

import threading
import time
from typing import Callable, List, Optional, Tuple
import pytest

from ytdlp_gui.utils.notifications import NotificationManager, NotificationType


class FakeTkWindow:
    """Mock Tk window tracking main thread assertions and scheduled timers."""

    def __init__(self):
        self.main_thread_id = threading.get_ident()
        self.called_from_non_main_thread = False
        self.after_calls: List[Tuple] = []
        self.after_cancel_calls: List[str] = []
        self._next_id = 1
        self.active_jobs = {}

    def after(self, ms: int, callback: Callable) -> str:
        if threading.get_ident() != self.main_thread_id:
            self.called_from_non_main_thread = True
        job_id = f"timer_{self._next_id}"
        self._next_id += 1
        self.active_jobs[job_id] = callback
        self.after_calls.append((job_id, ms, callback))
        return job_id

    def after_cancel(self, job_id: str) -> None:
        self.after_cancel_calls.append(job_id)
        self.active_jobs.pop(job_id, None)


def test_notifications_background_thread_does_not_call_window_methods(monkeypatch):
    """Calling show_success/show_error from background threads never invokes Tk methods."""
    win = FakeTkWindow()
    mgr = NotificationManager()
    mgr.start(win)

    # Reset after calls recorded during start()
    initial_jobs = list(win.after_calls)
    assert len(initial_jobs) == 1
    assert not win.called_from_non_main_thread

    # Mock ToastNotification and messagebox to avoid real UI creation
    toasts_created = []
    dialogs_created = []

    class MockToast:
        def __init__(self, parent, n_type, title, message):
            toasts_created.append((n_type, title, message))

    import ytdlp_gui.utils.notifications as notif_mod
    monkeypatch.setattr(notif_mod, "ToastNotification", MockToast)
    monkeypatch.setattr(notif_mod.messagebox, "showerror", lambda title, msg, parent=None: dialogs_created.append((title, msg)))

    # Call from background thread
    bg_error = []

    def _bg_worker():
        try:
            mgr.show_success("成功標題", "成功訊息")
            mgr.show_error("失敗標題", "失敗訊息", show_dialog=True)
        except Exception as exc:
            bg_error.append(exc)

    t = threading.Thread(target=_bg_worker)
    t.start()
    t.join(timeout=2.0)

    assert not bg_error
    # Window methods must NOT have been called from background thread
    assert win.called_from_non_main_thread is False
    # Toasts and dialogs have not been created yet (still in queue)
    assert len(toasts_created) == 0
    assert len(dialogs_created) == 0

    # Execute main thread poll
    mgr._poll_notifications()

    # Now notifications are displayed on main thread
    assert len(toasts_created) == 2
    assert toasts_created[0] == (NotificationType.SUCCESS, "成功標題", "成功訊息")
    assert toasts_created[1] == (NotificationType.ERROR, "失敗標題", "失敗訊息")
    assert len(dialogs_created) == 1
    assert dialogs_created[0] == ("失敗標題", "失敗訊息")


def test_notifications_stop_cancels_timer_and_discards_queue():
    """Stopping NotificationManager cancels active timers and empties the queue."""
    win = FakeTkWindow()
    mgr = NotificationManager()
    mgr.start(win)

    assert mgr._poll_job is not None
    job_id = mgr._poll_job

    mgr.show_success("未顯示標題", "未顯示訊息")
    assert not mgr._queue.empty()

    mgr.stop()

    assert mgr._poll_job is None
    assert job_id in win.after_cancel_calls
    assert mgr._queue.empty()
    assert mgr.parent_window is None


def test_notifications_disabled_skips_queue():
    """When notifications_enabled is False, messages are not enqueued."""
    win = FakeTkWindow()
    mgr = NotificationManager()
    mgr.enable_notifications(False)
    mgr.start(win)

    mgr.show_success("略過標題", "略過訊息")
    mgr.show_error("略過錯誤", "略過錯誤訊息")

    assert mgr._queue.empty()
