# -*- coding: utf-8 -*-
"""Runs a save function on its own thread so that the window never waits for the disk."""

import logging
import threading
from typing import Callable

logger = logging.getLogger(__name__)


class BackgroundWriter:
    """
    request() returns at once. Requests made while a save is running are merged into one more save,
    which always starts after the last request - so the newest state is always written.
    """

    def __init__(self, save: Callable[[], None], name: str):
        self._save = save
        self._wanted = threading.Event()
        self._closed = False
        self._thread = threading.Thread(target=self._loop, name=name, daemon=True)
        self._thread.start()

    def request(self) -> bool:
        """False when closed: the caller has to save by itself."""
        if self._closed:
            return False
        self._wanted.set()
        # close() may have come in between; then nobody would serve this request
        return not self._closed

    def close(self) -> None:
        """No save is started afterwards. The caller saves the final state itself."""
        self._closed = True
        self._wanted.set()

    def _loop(self) -> None:
        while True:
            self._wanted.wait()
            if self._closed:
                return
            self._wanted.clear()
            try:
                self._save()
            except Exception as e:
                logger.error("背景儲存失敗: %s", type(e).__name__)
