# -*- coding: utf-8 -*-
"""
Info Fetcher - Background metadata fetching with bounded daemon workers.
"""

import logging
import queue
import threading
import time
from typing import Optional

from ytdlp_gui.utils.error_translations import analyze_error

from . import ytdlp_wrapper
from .cookie_manager import cookie_opts_to_cli


def apply_info(item, info: dict) -> bool:
    """Fill in what is still unknown about an item. Values that are already there are kept."""
    updated = False
    title = info.get("title")
    if isinstance(title, str) and title and item.title in (item.url, "未命名歌曲"):
        item.title = title
        updated = True
    thumbnail = info.get("thumbnail")
    for field, value in (
        ("uploader", info.get("uploader") or info.get("channel")),
        ("thumbnail", thumbnail if isinstance(thumbnail, str) and thumbnail.startswith("http") else ""),
        ("duration_str", ytdlp_wrapper.format_duration_text(info)),
    ):
        if isinstance(value, str) and value and not getattr(item, field):
            setattr(item, field, value)
            updated = True
    return updated


class InfoFetcher:
    """Bounded background video info fetcher with queue and daemon workers."""

    def __init__(self, download_manager):
        self.logger = logging.getLogger(__name__)
        self.download_manager = download_manager
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._started = False
        self._shutdown = False
        self._workers = []

    def submit(self, item_id: str):
        """Submit a download item ID for background info fetching."""
        with self._lock:
            if self._shutdown:
                return
            if not self._started:
                self._started = True
                for i in range(2):
                    t = threading.Thread(
                        target=self._worker_loop,
                        name=f"InfoFetcherWorker-{i+1}",
                        daemon=True,
                    )
                    t.start()
                    self._workers.append(t)
            self._queue.put(item_id)

    def shutdown(self):
        """Shut down fetcher, discard pending work, and reject future submissions."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            # Discard unstarted queue items
            while True:
                try:
                    self._queue.get_nowait()
                    self._queue.task_done()
                except (queue.Empty, ValueError):
                    break
            # Wake the workers, which wait without a timeout
            for _ in self._workers:
                self._queue.put(None)

    def _is_paused(self) -> bool:
        dm = self.download_manager
        if getattr(dm, "_paused_for_maintenance", False):
            return True
        if not dm.parse_gate():
            return True
        try:
            from . import process_tracker

            if process_tracker.tracker.in_maintenance:
                return True
        except Exception:
            pass
        return False

    def _worker_loop(self):
        while True:
            if self._shutdown:
                break
            # Waits without a timeout: an idle program does nothing at all
            item_id = self._queue.get()
            if item_id is None:
                break
            while self._is_paused() and not self._shutdown:
                time.sleep(0.1)

            try:
                if self._is_paused():
                    if not self._shutdown:
                        self._queue.put(item_id)
                    time.sleep(0.1)
                    continue

                if not self._shutdown and not self.download_manager._is_shutting_down():
                    res = self._fetch_item_info(item_id)
                    if (
                        res == "interrupted"
                        and not self._shutdown
                        and not self.download_manager._is_shutting_down()
                    ):
                        self._queue.put(item_id)
                        time.sleep(0.1)
            finally:
                try:
                    self._queue.task_done()
                except ValueError:
                    pass

    def _fetch_item_info(self, item_id: str):
        dm = self.download_manager

        if self._is_paused():
            return "interrupted"

        with dm.queue_lock:
            if self._shutdown or dm._is_shutting_down():
                return "shutdown"
            if self._is_paused():
                return "interrupted"
            item = None
            for it in dm.download_queue:
                if it.id == item_id:
                    item = it
                    break
            from .download_manager import DownloadStatus

            if not item or item.status == DownloadStatus.CANCELLED:
                return "cancelled"
            if item.status not in (DownloadStatus.PENDING, DownloadStatus.FAILED):
                # The download reports the same information by itself
                return "not-needed"
            url = item.url

        base_args = [
            "--add-header",
            "Accept-Language: zh-TW,zh;q=0.9,en;q=0.8",
        ]
        info = None
        browsers = [None, "firefox", "edge", "chrome"]

        for idx, browser in enumerate(browsers, 1):
            if self._shutdown or dm._is_shutting_down():
                return "shutdown"
            if self._is_paused():
                return "interrupted"
            with dm.queue_lock:
                item = None
                for it in dm.download_queue:
                    if it.id == item_id:
                        item = it
                        break
                if not item or item.status == DownloadStatus.CANCELLED:
                    return "cancelled"
                if self._is_paused():
                    return "interrupted"

            extra = list(base_args)
            if browser is None:
                dm.cookie_manager.add_cookie_file_args(extra)
                strategy = "無瀏覽器 Cookie / cookies.txt"
            elif dm.is_browser_unusable(browser):
                continue
            else:
                cookie_opts = dm.cookie_manager.get_cookie_options(url, browser=browser)
                if not cookie_opts:
                    self.logger.debug("[INFO_FETCH] 略過不可用/未啟用的瀏覽器: %s", browser)
                    continue
                extra.extend(cookie_opts_to_cli(cookie_opts))
                strategy = f"browser={browser}"

            self.logger.info(
                "[INFO_FETCH] 嘗試 %d/%d (%s) url=%s",
                idx,
                len(browsers),
                strategy,
                url,
            )
            try:
                info = ytdlp_wrapper.extract_info(url, extra_args=extra)
            except Exception as e:
                self.logger.debug("[INFO_FETCH] extract_info 丟出例外: %s", e)
                info = None

            if self._is_paused():
                return "interrupted"
            if info:
                break
            if self._shutdown or dm._is_shutting_down():
                return "shutdown"
            raw_err = ytdlp_wrapper.get_last_error()
            if raw_err:
                diag = analyze_error(raw_err)
                self.logger.warning(
                    "[INFO_FETCH] 失敗 (%s, code=%s): %s",
                    strategy,
                    diag.code,
                    raw_err,
                )
                dm.note_browser_failure(browser, raw_err)
                if diag.code == "NET_SSL":
                    break

        if not info:
            if self._is_paused():
                return "interrupted"
            # Info fetch failed; keep URL title, do not mark item as failed
            return "failed"

        if self._shutdown or dm._is_shutting_down():
            return "shutdown"
        if self._is_paused():
            return "interrupted"

        fetched_title = info.get("title")
        uploader = info.get("uploader") or info.get("channel") or "YouTube 頻道"
        thumbnail = ytdlp_wrapper._pick_thumbnail(info)
        duration_str = ytdlp_wrapper.format_duration_text(info)
        filesize = info.get("filesize") or 0

        updated = False
        with dm.queue_lock:
            if self._shutdown or dm._is_shutting_down():
                return
            item = None
            for it in dm.download_queue:
                if it.id == item_id:
                    item = it
                    break
            from .download_manager import DownloadStatus
            if not item or item.status == DownloadStatus.CANCELLED:
                return

            if item.title == item.url and fetched_title:
                item.title = fetched_title
                updated = True
            if not item.uploader and uploader:
                item.uploader = uploader
                updated = True
            if not item.thumbnail and thumbnail:
                item.thumbnail = thumbnail
                updated = True
            if not item.duration_str and duration_str:
                item.duration_str = duration_str
                updated = True
            if not item.file_size and filesize:
                item.file_size = ytdlp_wrapper.format_bytes(filesize)
                updated = True

        if updated:
            dm.save_queue()
            dm._notify_progress_change(item_id)
            dm._notify_listeners("updated", item_id)
