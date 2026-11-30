# -*- coding: utf-8 -*-
"""
Garbage collection on the main thread only.

Destroyed widgets and fonts are reference cycles. Python collects cycles on whichever thread happens
to allocate next, and their finalizers then call Tk from that thread, which waits for the main thread
- and hangs when the main thread is waiting for that thread.
"""

import gc
from typing import Any, Optional

INTERVAL_MS = 2000
FULL_EVERY = 15


class MainThreadGC:
    def __init__(self, root: Any):
        self._root = root
        self._job: Optional[str] = None
        self._count = 0
        self._was_enabled = gc.isenabled()
        gc.disable()
        self._schedule()

    def _schedule(self) -> None:
        self._job = self._root.after(INTERVAL_MS, self._tick)

    def _tick(self) -> None:
        self._count += 1
        # Young objects often, everything once in a while
        gc.collect(2 if self._count % FULL_EVERY == 0 else 1)
        self._schedule()

    def stop(self) -> None:
        """Before the window is destroyed."""
        if self._job is not None:
            try:
                self._root.after_cancel(self._job)
            except Exception:
                pass
            self._job = None
        gc.collect()
        if self._was_enabled:
            gc.enable()
