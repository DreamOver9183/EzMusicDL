# -*- coding: utf-8 -*-
"""
Download Manager - Music queue manager with portable persistence,
smart fallback error preservation, and detailed diagnostics logging.
"""

import json
import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

from ytdlp_gui.utils.atomic_replace import replace_file
from ytdlp_gui.utils.background_writer import BackgroundWriter
from ytdlp_gui.utils.error_translations import analyze_error, is_local_cookie_error
from ytdlp_gui.utils.logger import flush_logs

from . import auto_normalize, process_tracker, ytdlp_wrapper
from .audio_formats import (
    COVER_ARGS,
    DEFAULT_AUDIO_FORMAT,
    get_audio_format,
)
from .cookie_manager import CookieManager, cookie_opts_to_cli
from .cookie_status import CookieStatusTracker
from .duplicate_check import find_duplicates
from .file_names import final_stem, sanitize_name
from .history_manager import HistoryManager, video_id_of
from .info_fetcher import InfoFetcher, apply_info
from .input_classifier import classify_youtube_input
from .task_files import (
    clean_task_dir_keep_partial,
    create_task_dir,
    is_link,
    move_to_output,
    remove_task_dir,
)

_RETRY_KEYWORDS = (
    "sign in",
    "confirm you",
    "not a bot",
    "bot",
    "cookie",
    "403",
    "forbidden",
    "dpapi",
    "failed to decrypt",
)


def _clamp_concurrent(val) -> int:
    try:
        iv = int(val)
        return max(1, min(3, iv))
    except (ValueError, TypeError):
        return 2


def _one_line(value) -> str:
    return " ".join(str(value or "").split())[:300]


def _small_int(value, default: int, largest: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= largest else default


# Path of the download folder and name of the playlist folder together
_ROOM_FOR_FOLDER = 150


def _in_linked_folder(item) -> bool:
    """The playlist folder is a link by now: nothing behind it may be written or cleaned up."""
    return bool(item.subfolder) and is_link(item.output_path)


class _WriteJsonResult:
    def __init__(self, status: str, error: Optional[Exception] = None):
        self.status = status  # "success", "timeout", "error"
        self.error = error

    def __bool__(self):
        return self.status == "success"


class DownloadStatus(Enum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class DownloadItem:
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    url: str = ""
    title: str = ""
    format_info: Dict = field(default_factory=dict)
    output_path: str = ""
    status: DownloadStatus = DownloadStatus.PENDING
    stage: str = "preparing"
    progress: float = 0.0
    speed: str = ""
    eta: str = ""
    file_size: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    saved_filepath: str = ""
    error_message: str = ""
    error_code: str = ""
    error_title: str = ""
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None
    uploader: str = ""
    thumbnail: str = ""
    duration_str: str = ""
    audio_format: str = ""
    audio_quality_label: str = ""
    embed_thumbnail: bool = False
    status_note: str = ""
    # Written to the queue file while the volume is being adjusted. Found set at the next start, the
    # program was ended in the middle of it (antivirus): that song is not adjusted automatically again.
    normalizing: bool = False
    skip_normalize: bool = False
    # What the user typed; empty means: as on YouTube
    custom_title: str = ""
    custom_artist: str = ""
    # Position in a playlist (0: no number) and how many digits it is written with
    track_number: int = 0
    track_digits: int = 2
    # Name of the playlist folder below the download folder; output_path already contains it
    subfolder: str = ""


class DownloadManager:
    """Music download manager."""

    def __init__(self, settings_manager):
        self.logger = logging.getLogger(__name__)
        self.settings_manager = settings_manager
        self.cookie_manager = CookieManager(settings_manager)
        self.cookie_status_tracker = CookieStatusTracker(self.cookie_manager)
        self.download_queue: List[DownloadItem] = []
        self.active_downloads: Dict[str, threading.Thread] = {}
        self.download_callbacks: List[Callable] = []
        self._listeners: List[Callable[[str, str], None]] = []
        self._listener_lock = threading.Lock()
        self.queue_lock = threading.Lock()
        self._save_lock = threading.Lock()
        # Browsers whose cookies could not be read on this computer. Names only, this session only.
        self._unusable_browsers: Set[str] = set()
        self._writer: Optional[BackgroundWriter] = None
        self._write_commit_lock = threading.Lock()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._interrupted_task_ids: Set[str] = set()
        self._stopping: bool = False
        self._started: bool = False
        self._paused_for_maintenance: bool = False
        # Set by the main window to the engine service. Nothing starts while these return False;
        # on_engine_changed() starts what has been waiting.
        self.engine_gate: Callable[[], bool] = lambda: True
        self.parse_gate: Callable[[], bool] = lambda: True
        self.max_concurrent_downloads = _clamp_concurrent(
            settings_manager.get("max_concurrent_downloads", 2)
        )
        self.progress_callbacks: Dict[str, List[Callable]] = {}
        self.queue_file = self._get_queue_file_path()

        self.history_manager = HistoryManager(settings_manager)
        self.info_fetcher = InfoFetcher(self)

        try:
            from ytdlp_gui.utils.logger import log_download_event
            from ytdlp_gui.utils.notifications import get_error_handler, get_notification_manager

            self.notification_manager = get_notification_manager()
            self.error_handler = get_error_handler()
            self.log_download_event = log_download_event
        except ImportError:
            self.notification_manager = None
            self.error_handler = None
            self.log_download_event = lambda *args: None

        self.load_queue()

    def start(self):
        """Start processing queue items. Safe to call multiple times."""
        with self.queue_lock:
            if self._stopping or process_tracker.tracker.shutting_down:
                return
            self._started = True
        self._process_queue()

    def is_browser_unusable(self, browser: Optional[str]) -> bool:
        return browser in self._unusable_browsers

    def note_browser_failure(self, browser: Optional[str], error) -> None:
        """Remember a browser only when its cookies could not be read, not when YouTube refused them."""
        if browser is not None and is_local_cookie_error(error):
            self._unusable_browsers.add(browser)

    def on_engine_changed(self) -> None:
        """The engines became available or unavailable. Any thread."""
        if self._is_shutting_down():
            return
        self._notify_listeners("engine", "")
        self._process_queue()

    def add_download(
        self,
        url: str,
        format_info: Optional[Dict] = None,
        output_path: Optional[str] = None,
        video_title: Optional[str] = None,
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
        uploader: str = "",
        thumbnail: str = "",
        duration_str: str = "",
    ) -> str:
        """Add a new download to the queue with format selection and thumbnail embedding."""
        classified = classify_youtube_input(url)
        if classified.kind == "playlist_url" and not classified.video_id:
            raise ValueError(f"無法直接下載播放清單網址：{url}")

        resolved_output = output_path or self.settings_manager.get_output_directory()

        if audio_format is None:
            audio_format = self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
        if embed_thumbnail is None:
            embed_thumbnail = bool(self.settings_manager.get("embed_thumbnail", True))

        fmt_obj = get_audio_format(audio_format)
        chosen_format_key = fmt_obj.key
        quality_label = fmt_obj.label

        generated_format_info = {
            "audio_only": True,
            "audio_format": fmt_obj.ext,
            "audio_quality": fmt_obj.stored_quality,
            "format_id": fmt_obj.format_spec,
        }
        if format_info:
            combined = format_info.copy()
            combined.update(generated_format_info)
            generated_format_info = combined

        download_item = DownloadItem(
            url=url,
            format_info=generated_format_info,
            output_path=resolved_output,
            stage="preparing",
            uploader=uploader,
            thumbnail=thumbnail,
            duration_str=duration_str,
            audio_format=chosen_format_key,
            audio_quality_label=quality_label,
            embed_thumbnail=embed_thumbnail,
        )

        if video_title:
            download_item.title = video_title
        else:
            self._get_video_info(download_item)

        with self.queue_lock:
            self._started = True
            self.download_queue.append(download_item)

        self.logger.info(
            "加入下載佇列: %s (id=%s, url=%s, out=%s, format=%s)",
            download_item.title,
            download_item.id[:8],
            url,
            resolved_output,
            chosen_format_key,
        )
        self.log_download_event("ADDED", url, download_item.title)

        self.save_queue()
        self._notify_queue_change()
        self._notify_listeners("added", download_item.id)
        self._process_queue()
        return download_item.id

    def add_batch_downloads(
        self,
        urls: List[str],
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
        output_path: Optional[str] = None,
    ) -> List[str]:
        """Batch add downloads non-blockingly without immediate network calls."""
        resolved_output = output_path or self.settings_manager.get_output_directory()

        if audio_format is None:
            audio_format = self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
        if embed_thumbnail is None:
            embed_thumbnail = bool(self.settings_manager.get("embed_thumbnail", True))

        fmt_obj = get_audio_format(audio_format)
        chosen_format_key = fmt_obj.key
        quality_label = fmt_obj.label

        generated_format_info = {
            "audio_only": True,
            "audio_format": fmt_obj.ext,
            "audio_quality": fmt_obj.stored_quality,
            "format_id": fmt_obj.format_spec,
        }

        new_items = []
        seen_urls = set()
        for raw_url in urls:
            if not raw_url:
                continue
            url = str(raw_url).strip()
            if not url or url in seen_urls:
                continue
            classified = classify_youtube_input(url)
            if classified.kind == "playlist_url" and not classified.video_id:
                # Silently skip pure playlist URLs without raising exception
                continue

            seen_urls.add(url)
            item = DownloadItem(
                url=url,
                title=url,
                format_info=generated_format_info.copy(),
                output_path=resolved_output,
                stage="preparing",
                status=DownloadStatus.PENDING,
                audio_format=chosen_format_key,
                audio_quality_label=quality_label,
                embed_thumbnail=embed_thumbnail,
            )
            new_items.append(item)

        if not new_items:
            return []

        with self.queue_lock:
            self._started = True
            self.download_queue.extend(new_items)
            added_ids = [it.id for it in new_items]

        self.save_queue()
        self._notify_queue_change()
        for item_id in added_ids:
            self._notify_listeners("added", item_id)
        self._process_queue()
        # Items that started at once get their title from the download itself
        self._submit_info(added_ids)
        return added_ids

    def _submit_info(self, item_ids: List[str]) -> None:
        with self.queue_lock:
            waiting = {i.id for i in self.download_queue if i.status == DownloadStatus.PENDING}
        for item_id in item_ids:
            if item_id in waiting:
                self.info_fetcher.submit(item_id)

    def add_entries(
        self,
        entries: List[Dict],
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
        output_path: Optional[str] = None,
        subfolder: str = "",
    ) -> List[str]:
        """Add structured track entries non-blockingly without immediate network calls."""
        resolved_output = output_path or self.settings_manager.get_output_directory()
        folder_name = ""
        if subfolder:
            # A long name in a deep folder would leave no room for the songs
            room = _ROOM_FOR_FOLDER - len(str(output_path or self.settings_manager.get("output_directory") or ""))
            folder_name = sanitize_name(subfolder, limit=max(20, min(80, room)))
        if folder_name:
            resolved_output = str(Path(resolved_output) / folder_name)

        if audio_format is None:
            audio_format = self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
        if embed_thumbnail is None:
            embed_thumbnail = bool(self.settings_manager.get("embed_thumbnail", True))

        fmt_obj = get_audio_format(audio_format)
        chosen_format_key = fmt_obj.key
        quality_label = fmt_obj.label

        generated_format_info = {
            "audio_only": True,
            "audio_format": fmt_obj.ext,
            "audio_quality": fmt_obj.stored_quality,
            "format_id": fmt_obj.format_spec,
        }

        new_items = []
        blank_title_ids = []
        seen_urls = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            raw_url = entry.get("url")
            if not raw_url:
                continue
            url = str(raw_url).strip()
            if not url or url in seen_urls:
                continue
            classified = classify_youtube_input(url)
            if classified.kind == "playlist_url" and not classified.video_id:
                # Silently skip pure playlist URLs without raising exception
                continue

            seen_urls.add(url)
            custom_title = _one_line(entry.get("custom_title"))
            title_str = custom_title or str(entry.get("title") or "").strip()
            is_blank = not title_str
            final_title = url if is_blank else title_str
            uploader = str(entry.get("uploader") or "")
            thumbnail = str(entry.get("thumbnail") or "")
            duration_str = str(entry.get("duration_str") or "")

            item = DownloadItem(
                url=url,
                title=final_title,
                uploader=uploader,
                thumbnail=thumbnail,
                duration_str=duration_str,
                format_info=generated_format_info.copy(),
                output_path=resolved_output,
                stage="preparing",
                status=DownloadStatus.PENDING,
                audio_format=chosen_format_key,
                audio_quality_label=quality_label,
                embed_thumbnail=embed_thumbnail,
                custom_title=custom_title,
                custom_artist=_one_line(entry.get("custom_artist")),
                track_number=_small_int(entry.get("track_number"), 0, 99999),
                track_digits=_small_int(entry.get("track_digits"), 2, 5),
                subfolder=folder_name,
            )
            new_items.append(item)
            if is_blank:
                blank_title_ids.append(item.id)

        if not new_items:
            return []

        with self.queue_lock:
            self._started = True
            self.download_queue.extend(new_items)
            added_ids = [it.id for it in new_items]

        self.save_queue()
        self._notify_queue_change()
        for item_id in added_ids:
            self._notify_listeners("added", item_id)
        self._process_queue()
        self._submit_info(blank_title_ids)
        return added_ids

    def find_duplicates(self, urls: List[str], audio_format: Optional[str] = None) -> Dict[int, str]:
        """
        Which of these are waiting already or were downloaded before (position -> reason). Reads the
        history and looks for files, so it must not be called on the main thread. Never raises.
        """
        try:
            wanted = audio_format or self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
            key = get_audio_format(wanted).key
            records = self.history_manager.find_completed(video_id_of(url) for url in urls)
            return find_duplicates(urls, key, self.get_snapshot(), records, os.path.isfile)
        except Exception as e:
            # A failed check must not keep anybody from downloading
            self.logger.error("檢查重複下載失敗: %s", type(e).__name__)
            return {}

    def find_new_duplicates(self, urls: List[str], audio_format: Optional[str], since: float) -> Dict[int, str]:
        """
        Like find_duplicates, but only what is waiting in the queue now or was added after `since`. Reads
        nothing but memory, so it may be called on the main thread right before songs are added.
        """
        try:
            wanted = audio_format or self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
            items = [
                item
                for item in self.get_snapshot()
                if item.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING) or item.created_at >= since
            ]
            return find_duplicates(urls, get_audio_format(wanted).key, items, [], lambda path: True)
        except Exception as e:
            self.logger.error("檢查重複下載失敗: %s", type(e).__name__)
            return {}

    def get_queue(self) -> List[DownloadItem]:
        with self.queue_lock:
            return self.download_queue.copy()

    def get_snapshot(self) -> List[DownloadItem]:
        """Return consistent shallow copy snapshot of all download items in queue."""
        with self.queue_lock:
            snapshot = []
            for item in self.download_queue:
                copied = replace(item, format_info=item.format_info.copy())
                snapshot.append(copied)
            return snapshot

    def get_download_item(self, download_id: str) -> Optional[DownloadItem]:
        with self.queue_lock:
            for item in self.download_queue:
                if item.id == download_id:
                    return item
            return None

    def add_progress_callback(self, download_id: str, callback: Callable):
        if download_id not in self.progress_callbacks:
            self.progress_callbacks[download_id] = []
        self.progress_callbacks[download_id].append(callback)

    def add_queue_callback(self, callback: Callable):
        self.download_callbacks.append(callback)

    def add_listener(self, callback: Callable[[str, str], None]) -> Callable[[], None]:
        """Register a global queue/status listener. Returns unregister callable."""
        with self._listener_lock:
            self._listeners.append(callback)

        def unsubscribe():
            self.remove_listener(callback)

        return unsubscribe

    def remove_listener(self, callback: Callable[[str, str], None]):
        """Remove a previously registered global listener."""
        with self._listener_lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify_listeners(self, event: str, download_id: str):
        if self._is_shutting_down():
            return
        with self._listener_lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(event, download_id)
            except Exception as e:
                self.logger.error("Error in queue listener callback (%s, %s): %s", event, download_id, e)

    def get_cookie_status(self) -> str:
        return self.cookie_status_tracker.status

    def refresh_cookie_status(self) -> str:
        if self.cookie_status_tracker.refresh():
            self._notify_listeners("cookie_status", "")
        return self.cookie_status_tracker.status

    def _is_shutting_down(self) -> bool:
        return self._stopping or process_tracker.tracker.shutting_down

    @property
    def paused_for_maintenance(self) -> bool:
        with self.queue_lock:
            return self._paused_for_maintenance

    def pause_for_maintenance(self) -> int:
        """
        Pause downloads for engine maintenance.
        Switches DOWNLOADING items back to PENDING, clears speed/ETA,
        sets their cancel events, calls begin_maintenance on tracker outside lock,
        saves queue, and notifies. Returns count of items reverted to waiting.
        """
        paused_count = 0
        with self.queue_lock:
            self._paused_for_maintenance = True
            for item in self.download_queue:
                if item.status == DownloadStatus.DOWNLOADING:
                    item.status = DownloadStatus.PENDING
                    item.normalizing = False
                    item.stage = "preparing"
                    item.progress = 0.0
                    item.speed = ""
                    item.eta = ""
                    evt = self._cancel_events.get(item.id)
                    if evt is not None:
                        evt.set()
                    paused_count += 1

        process_tracker.tracker.begin_maintenance()
        self.save_queue()
        self._notify_queue_change()
        self._notify_listeners("paused_for_maintenance", "")
        return paused_count

    def resume_after_maintenance(self) -> None:
        """
        Resume downloads after engine maintenance.
        Clears maintenance flags on tracker and manager, and triggers _process_queue
        if already started and not stopping. Repeated calls are harmless.
        """
        process_tracker.tracker.end_maintenance()
        should_process = False
        with self.queue_lock:
            self._paused_for_maintenance = False
            if self._started and not self._stopping and not process_tracker.tracker.shutting_down:
                should_process = True

        self._notify_queue_change()
        self._notify_listeners("resumed_after_maintenance", "")
        if should_process:
            self._process_queue()

    def stop_all_downloads(self):
        self.info_fetcher.shutdown()
        self._stopping = True
        if self._writer is not None:
            self._writer.close()
        events_to_set = []
        active_task_dirs = []
        with self.queue_lock:
            for item in self.download_queue:
                item.normalizing = False  # an orderly exit is not an interruption
                if item.status == DownloadStatus.DOWNLOADING:
                    self._interrupted_task_ids.add(item.id)
                    item.status = DownloadStatus.CANCELLED
                    item.stage = "cancelled"
                    evt = self._cancel_events.get(item.id)
                    if evt is not None:
                        events_to_set.append(evt)
                    active_task_dirs.append(item)

        for evt in events_to_set:
            evt.set()

        process_tracker.tracker.shutdown()

        for item in active_task_dirs:
            try:
                if not _in_linked_folder(item):
                    clean_task_dir_keep_partial(item.output_path, item.id)
            except Exception as e:
                self.logger.debug("stop_all_downloads cleanup error: %s", e)

        self.save_queue()

    def retry_download(self, download_id: str) -> bool:
        """Retry a failed download item."""
        with self.queue_lock:
            item = None
            for it in self.download_queue:
                if it.id == download_id:
                    item = it
                    break
            if not item or item.status != DownloadStatus.FAILED:
                return False

            item.error_message = ""
            item.error_code = ""
            item.error_title = ""
            item.progress = 0.0
            item.speed = ""
            item.eta = ""
            item.saved_filepath = ""
            item.status_note = ""
            item.completed_at = None
            item.downloaded_bytes = 0
            item.total_bytes = 0
            item.stage = "preparing"
            item.created_at = time.time()
            item.status = DownloadStatus.PENDING
            self._interrupted_task_ids.discard(item.id)
            self._unusable_browsers.clear()  # the user may have fixed the reason
            self._started = True

        self.save_queue()
        self._notify_progress_change(download_id)
        self._notify_queue_change()
        self._notify_listeners("updated", download_id)
        self._process_queue()
        return True

    def retry_all_failed(self) -> int:
        """Retry all failed download items."""
        retried_ids = []
        now = time.time()
        with self.queue_lock:
            self._unusable_browsers.clear()
            for item in self.download_queue:
                if item.status == DownloadStatus.FAILED:
                    item.error_message = ""
                    item.error_code = ""
                    item.error_title = ""
                    item.progress = 0.0
                    item.speed = ""
                    item.eta = ""
                    item.saved_filepath = ""
                    item.status_note = ""
                    item.completed_at = None
                    item.downloaded_bytes = 0
                    item.total_bytes = 0
                    item.stage = "preparing"
                    item.created_at = now
                    item.status = DownloadStatus.PENDING
                    self._interrupted_task_ids.discard(item.id)
                    retried_ids.append(item.id)
            if retried_ids:
                self._started = True

        if not retried_ids:
            return 0

        self.save_queue()
        self._notify_queue_change()
        for rid in retried_ids:
            self._notify_progress_change(rid)
            self._notify_listeners("updated", rid)
        self._process_queue()
        return len(retried_ids)

    def remove_download(self, download_id: str) -> bool:
        """Remove a download in any state from the queue."""
        cancel_event = None
        found = False
        with self.queue_lock:
            for it in self.download_queue:
                if it.id == download_id:
                    found = True
                    if it.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING):
                        it.status = DownloadStatus.CANCELLED
                        it.stage = "cancelled"
                        cancel_event = self._cancel_events.get(download_id)
                    break
            if not found:
                return False
            self._interrupted_task_ids.discard(download_id)

        if cancel_event is not None:
            process_tracker.tracker.cancel(cancel_event)

        removed = self._remove_items(lambda it: it.id == download_id)
        if removed > 0:
            self.save_queue()
            self._notify_queue_change()
            self._process_queue()
            return True
        return False

    def clear_completed(self) -> int:
        """Remove all completed items from queue without deleting output files."""
        cleared = self._remove_items(lambda item: item.status == DownloadStatus.COMPLETED)
        if cleared > 0:
            self.save_queue()
            self._notify_queue_change()
        return cleared

    def clear_failed_downloads(self):
        """Remove all failed items from queue and clean their task directories."""
        try:
            cleared = self._remove_items(lambda item: item.status == DownloadStatus.FAILED)
            if cleared > 0:
                self.save_queue()
                self._notify_queue_change()
            return cleared
        except Exception:
            return 0

    def set_max_concurrent(self, value) -> int:
        """Set max concurrent downloads clamped to 1-3 and persist to settings."""
        actual = _clamp_concurrent(value)
        with self.queue_lock:
            self.max_concurrent_downloads = actual
        self.settings_manager.set("max_concurrent_downloads", actual)
        self.settings_manager.save_settings()
        self._process_queue()
        return actual

    def _get_video_info(self, download_item: DownloadItem):
        """Fetch title without downloading; try no-cookie first, skipping unavailable browsers."""
        try:
            base_args = [
                "--add-header",
                "Accept-Language: zh-TW,zh;q=0.9,en;q=0.8",
            ]
            info = None
            browsers = [None, "firefox", "edge", "chrome"]
            for idx, browser in enumerate(browsers, 1):
                if self._is_shutting_down():
                    break
                extra = list(base_args)
                if browser is None:
                    self.cookie_manager.add_cookie_file_args(extra)
                    strategy = "無瀏覽器 Cookie / cookies.txt"
                else:
                    cookie_opts = self.cookie_manager.get_cookie_options(
                        download_item.url, browser=browser
                    )
                    if not cookie_opts:
                        self.logger.debug(
                            "[INFO_FETCH] 略過不可用/未啟用的瀏覽器: %s",
                            browser,
                        )
                        continue
                    extra.extend(cookie_opts_to_cli(cookie_opts))
                    strategy = f"browser={browser}"

                self.logger.info(
                    "[INFO_FETCH] 嘗試 %d/%d (%s) url=%s",
                    idx,
                    len(browsers),
                    strategy,
                    download_item.url,
                )
                info = ytdlp_wrapper.extract_info(download_item.url, extra_args=extra)
                if info:
                    break
                if self._is_shutting_down():
                    break
                raw_err = ytdlp_wrapper.get_last_error()
                if raw_err:
                    diag = analyze_error(raw_err)
                    self.logger.warning(
                        "[INFO_FETCH] 失敗 (%s, code=%s): %s",
                        strategy,
                        diag.code,
                        raw_err,
                    )
                    if diag.code == "NET_SSL":
                        break

            if info:
                download_item.title = info.get("title") or "未命名歌曲"
                download_item.file_size = ytdlp_wrapper.format_bytes(info.get("filesize") or 0)
                if not download_item.uploader:
                    download_item.uploader = info.get("uploader") or info.get("channel") or "YouTube 頻道"
                if not download_item.thumbnail:
                    download_item.thumbnail = ytdlp_wrapper._pick_thumbnail(info)
                if not download_item.duration_str:
                    download_item.duration_str = ytdlp_wrapper.format_duration_text(info)
            else:
                download_item.title = "未命名歌曲"
        except Exception as e:
            self.logger.warning("取得歌曲資訊失敗: %s", e)
            download_item.title = "未命名歌曲"

    def _process_queue(self):
        if (
            not self._started
            or self._stopping
            or self._paused_for_maintenance
            or process_tracker.tracker.shutting_down
            or process_tracker.tracker.in_maintenance
            or not self.engine_gate()
        ):
            return

        to_start = []
        with self.queue_lock:
            if (
                not self._started
                or self._stopping
                or self._paused_for_maintenance
                or process_tracker.tracker.shutting_down
                or process_tracker.tracker.in_maintenance
            ):
                return
            available_slots = self.max_concurrent_downloads - len(self.active_downloads)
            if available_slots <= 0:
                return

            for item in self.download_queue:
                if item.id in self.active_downloads:
                    continue
                if item.status == DownloadStatus.PENDING:
                    item.status = DownloadStatus.DOWNLOADING
                    item.stage = "downloading"
                    item.error_code = ""
                    item.error_title = ""
                    item.error_message = ""
                    item.status_note = ""

                    cancel_event = threading.Event()
                    self._cancel_events[item.id] = cancel_event

                    thread = threading.Thread(
                        target=self._download_worker,
                        args=(item, cancel_event),
                        daemon=True,
                    )
                    self.active_downloads[item.id] = thread
                    to_start.append((item, thread))

                    available_slots -= 1
                    if available_slots <= 0:
                        break

        for item, thread in to_start:
            try:
                thread.start()
                self.logger.info("開始下載: %s (id=%s)", item.title, item.id[:8])
                self._notify_progress_change(item.id)
                self._notify_listeners("updated", item.id)
            except Exception as e:
                diag = analyze_error(e)
                with self.queue_lock:
                    self.active_downloads.pop(item.id, None)
                    self._cancel_events.pop(item.id, None)
                    if item.status == DownloadStatus.DOWNLOADING:
                        item.status = DownloadStatus.FAILED
                        item.stage = "failed"
                        item.error_code = diag.code
                        item.error_title = diag.title
                        item.error_message = diag.full_message()
                self.logger.error("無法啟動下載 (%s): %s", diag.code, e, exc_info=True)
                self._notify_progress_change(item.id)
                self._notify_listeners("updated", item.id)

    def _download_worker(self, download_item: DownloadItem, cancel_event: Optional[threading.Event] = None):
        """Try public download first (None), then fall back to available browser cookies on auth/403."""
        if cancel_event is None:
            with self.queue_lock:
                cancel_event = self._cancel_events.get(download_item.id)
            if cancel_event is None:
                cancel_event = threading.Event()

        short_id = download_item.id[:8]
        raw_output_dir = download_item.output_path or ""
        cookie_browsers = [None, "firefox", "edge", "chrome"]
        primary_error: Optional[Exception] = None
        last_error: Optional[Exception] = None
        attempt_logs: List[str] = []
        success = False
        is_cancelled = False
        marked_failed = False
        cover_degraded = False

        try:
            for idx, browser in enumerate(cookie_browsers, 1):
                if (
                    cancel_event.is_set()
                    or self._stopping
                    or process_tracker.tracker.shutting_down
                    or download_item.status == DownloadStatus.CANCELLED
                ):
                    is_cancelled = True
                    break

                strategy = "無瀏覽器 Cookie / cookies.txt" if browser is None else f"browser={browser}"
                if browser is not None:
                    cookie_opts = (
                        {}
                        if self.is_browser_unusable(browser)
                        else self.cookie_manager.get_cookie_options(download_item.url, browser=browser)
                    )
                    if not cookie_opts:
                        msg = f"略過 {browser}（未安裝或未啟用 Cookie）"
                        attempt_logs.append(f"{idx}. {strategy}: skipped")
                        self.logger.info("[DL %s] %s", short_id, msg)
                        continue
                else:
                    cookie_opts = None

                self.logger.info(
                    "[DL %s] 嘗試 %d/%d（策略: %s）url=%s",
                    short_id,
                    idx,
                    len(cookie_browsers),
                    strategy,
                    download_item.url,
                )
                attempt_started = time.perf_counter()
                try:
                    if _in_linked_folder(download_item):
                        raise OSError("播放清單資料夾是連結，無法使用")
                    clean_task_dir_keep_partial(raw_output_dir, download_item.id)
                    task_dir = create_task_dir(raw_output_dir, download_item.id)
                except Exception as e:
                    self.logger.error("[DL %s] 建立任務暫存夾失敗: %s", short_id, e)
                    last_error = e
                    if primary_error is None:
                        primary_error = e
                    break

                try:
                    use_cover = bool(download_item.embed_thumbnail and not cover_degraded)
                    extra_args, format_spec, output_template = self._prepare_ydl_options(
                        download_item,
                        task_dir=task_dir,
                        browser=browser,
                        use_cookies=browser is not None,
                        cookie_opts=cookie_opts,
                        use_cover=use_cover,
                    )

                    latest_payload: Dict = {}

                    def progress_callback(p):
                        if "info" not in p:
                            latest_payload.clear()
                            latest_payload.update(p)
                        self._on_subprocess_progress(p, download_item.id)

                    exit_code = ytdlp_wrapper.download(
                        download_item.url,
                        output_template,
                        format_spec,
                        extra_args=extra_args,
                        progress_callback=progress_callback,
                        cancel_event=cancel_event,
                    )

                    if (
                        cancel_event.is_set()
                        or self._stopping
                        or process_tracker.tracker.shutting_down
                        or download_item.status == DownloadStatus.CANCELLED
                    ):
                        is_cancelled = True
                        break

                    # Cover fallback: if failed due to cover error, retry once immediately without cover
                    if exit_code != 0 and use_cover and latest_payload.get("cover_failed"):
                        cover_degraded = True
                        self.logger.warning(
                            "[DL %s] 封面嵌入失敗，同策略重試不帶封面 (rc=%s)",
                            short_id,
                            exit_code,
                        )
                        if (
                            cancel_event.is_set()
                            or self._stopping
                            or process_tracker.tracker.shutting_down
                            or download_item.status == DownloadStatus.CANCELLED
                        ):
                            is_cancelled = True
                            break

                        if not _in_linked_folder(download_item):
                            clean_task_dir_keep_partial(raw_output_dir, download_item.id)

                        if (
                            cancel_event.is_set()
                            or self._stopping
                            or process_tracker.tracker.shutting_down
                            or download_item.status == DownloadStatus.CANCELLED
                        ):
                            is_cancelled = True
                            break

                        retry_args, retry_spec, retry_template = self._prepare_ydl_options(
                            download_item,
                            task_dir=task_dir,
                            browser=browser,
                            use_cookies=browser is not None,
                            cookie_opts=cookie_opts,
                            use_cover=False,
                        )
                        latest_payload.clear()
                        exit_code = ytdlp_wrapper.download(
                            download_item.url,
                            retry_template,
                            retry_spec,
                            extra_args=retry_args,
                            progress_callback=progress_callback,
                            cancel_event=cancel_event,
                        )

                    if (
                        cancel_event.is_set()
                        or self._stopping
                        or process_tracker.tracker.shutting_down
                        or download_item.status == DownloadStatus.CANCELLED
                    ):
                        is_cancelled = True
                        break

                    if exit_code == 0:
                        elapsed_ms = int((time.perf_counter() - attempt_started) * 1000)
                        now = time.time()

                        expected_ext = (
                            get_audio_format(download_item.audio_format).ext
                            if download_item.audio_format
                            else "mp3"
                        )
                        target_file: Optional[Path] = None

                        payload_filepath = latest_payload.get("filepath")
                        if payload_filepath:
                            c = Path(payload_filepath)
                            try:
                                if c.exists() and c.is_file() and c.resolve().is_relative_to(task_dir.resolve()):
                                    target_file = c
                            except Exception:
                                pass

                        if target_file is None:
                            candidates = []
                            try:
                                with os.scandir(task_dir) as it:
                                    for entry in it:
                                        try:
                                            if entry.is_symlink():
                                                continue
                                            st = entry.stat(follow_symlinks=False)
                                            if getattr(st, "st_file_attributes", 0) & 0x0400:
                                                continue
                                            if entry.is_file(follow_symlinks=False):
                                                p = Path(entry.path)
                                                if p.suffix.lower() == f".{expected_ext.lower()}":
                                                    candidates.append(p)
                                        except OSError:
                                            continue
                            except OSError:
                                pass
                            if len(candidates) == 1:
                                target_file = candidates[0]

                        if target_file is None:
                            raise Exception("下載程式回報成功但找不到輸出檔")

                        # Lock check before moving
                        with self.queue_lock:
                            if (
                                download_item.status == DownloadStatus.CANCELLED
                                or cancel_event.is_set()
                                or self._stopping
                            ):
                                is_cancelled = True
                                if download_item.status == DownloadStatus.DOWNLOADING:
                                    download_item.status = DownloadStatus.CANCELLED
                                    download_item.stage = "cancelled"
                                break

                        # Still in the task folder: files the user already has are never touched
                        try:
                            volume_note = self._normalize_before_moving(download_item, target_file, cancel_event)
                        except process_tracker.ProcessCancelled:
                            is_cancelled = True
                            break

                        if _in_linked_folder(download_item):
                            raise OSError("播放清單資料夾是連結，無法使用")
                        # Move file outside lock
                        output_dir = Path(raw_output_dir)
                        final_dest = move_to_output(
                            target_file,
                            output_dir,
                            final_stem(
                                target_file.stem,
                                str(output_dir.resolve()),
                                target_file.suffix,
                                download_item.custom_title,
                                download_item.track_number,
                                download_item.track_digits,
                            ),
                        )
                        saved_size = final_dest.stat().st_size
                        formatted_size = ytdlp_wrapper.format_bytes(saved_size)

                        with self.queue_lock:
                            if (
                                download_item.status == DownloadStatus.CANCELLED
                                or cancel_event.is_set()
                                or self._stopping
                            ):
                                is_cancelled = True
                                if download_item.status == DownloadStatus.DOWNLOADING:
                                    download_item.status = DownloadStatus.CANCELLED
                                    download_item.stage = "cancelled"
                                break

                            # If title is URL or placeholder, update from final file stem
                            if download_item.title == download_item.url or download_item.title == "未命名歌曲":
                                if final_dest.stem:
                                    download_item.title = final_dest.stem

                            download_item.status = DownloadStatus.COMPLETED
                            download_item.stage = "completed"
                            download_item.completed_at = now
                            download_item.saved_filepath = str(final_dest)
                            download_item.file_size = formatted_size
                            download_item.progress = 100.0
                            download_item.speed = ""
                            download_item.eta = ""
                            download_item.error_code = ""
                            download_item.error_title = ""
                            download_item.error_message = ""

                            if download_item.embed_thumbnail and (
                                cover_degraded
                                or (use_cover and latest_payload.get("cover_embedded") is False)
                            ):
                                notes = ["封面未嵌入"]
                            else:
                                notes = []
                            if volume_note:
                                notes.append(volume_note)
                            download_item.status_note = "；".join(notes)

                            success = True

                        if self.cookie_status_tracker.report_success():
                            self._notify_listeners("cookie_status", "")

                        self.logger.info(
                            "[DL %s] 下載完成 (策略=%s, elapsed=%dms, file=%s, size=%s bytes)",
                            short_id,
                            strategy,
                            elapsed_ms,
                            download_item.saved_filepath or "(unknown)",
                            saved_size,
                        )
                        self.log_download_event(
                            "COMPLETED",
                            download_item.url,
                            f"{download_item.title} | strategy={strategy} | size={saved_size}B",
                        )

                        quality_label = download_item.audio_quality_label or "MP3"
                        if self.notification_manager:
                            self.notification_manager.show_success(
                                "下載完成",
                                f"「{download_item.title}」已存成 {quality_label} 音樂檔！",
                            )

                        break

                    real_error = ytdlp_wrapper.get_last_error()
                    raise Exception(real_error or f"yt-dlp exited with code {exit_code}")

                except Exception as e:
                    if (
                        cancel_event.is_set()
                        or self._stopping
                        or process_tracker.tracker.shutting_down
                        or download_item.status == DownloadStatus.CANCELLED
                    ):
                        is_cancelled = True
                        break

                    elapsed_ms = int((time.perf_counter() - attempt_started) * 1000)
                    self.note_browser_failure(browser, e)
                    if primary_error is None:
                        primary_error = e
                    last_error = e
                    diag = analyze_error(e)
                    error_msg = str(e).lower()
                    # Cookies of another browser cannot repair a connection that is not trusted
                    matched_kw = (
                        [] if diag.code == "NET_SSL" else [kw for kw in _RETRY_KEYWORDS if kw in error_msg]
                    )
                    attempt_logs.append(
                        f"{idx}. {strategy} -> {diag.code} ({elapsed_ms}ms): {diag.raw_excerpt}"
                    )

                    self.logger.warning(
                        "[DL %s] 嘗試失敗 (策略=%s, elapsed=%dms, err_code=%s, category=%s, title=%s, retry_kw=%s): %s",
                        short_id,
                        strategy,
                        elapsed_ms,
                        diag.code,
                        diag.category,
                        diag.title,
                        matched_kw or "none",
                        e,
                    )

                    if matched_kw and idx < len(cookie_browsers):
                        continue
                    self.logger.info(
                        "[DL %s] 停止重試 (err_code=%s, matched_kw=%s)",
                        short_id,
                        diag.code,
                        matched_kw or "none",
                    )
                    break

            if (
                cancel_event.is_set()
                or self._stopping
                or process_tracker.tracker.shutting_down
                or download_item.status == DownloadStatus.CANCELLED
            ):
                is_cancelled = True

            if not success and not is_cancelled:
                effective_error = last_error
                if (
                    primary_error is not None
                    and last_error is not None
                    and primary_error is not last_error
                    and is_local_cookie_error(last_error)
                ):
                    effective_error = primary_error
                    self.logger.info(
                        "[DL %s] 保留原始錯誤供使用者診斷（避免被本機 Cookie 存取失敗覆蓋）: primary=%s | last=%s",
                        short_id,
                        analyze_error(primary_error).code,
                        analyze_error(last_error).code,
                    )

                final_diag = analyze_error(effective_error)
                with self.queue_lock:
                    if (
                        download_item.status == DownloadStatus.CANCELLED
                        or cancel_event.is_set()
                        or self._stopping
                    ):
                        is_cancelled = True
                        if download_item.status == DownloadStatus.DOWNLOADING:
                            download_item.status = DownloadStatus.CANCELLED
                            download_item.stage = "cancelled"
                    else:
                        download_item.status = DownloadStatus.FAILED
                        download_item.stage = "failed"
                        download_item.error_code = final_diag.code
                        download_item.error_title = final_diag.title
                        download_item.error_message = final_diag.full_message()
                        marked_failed = True

                if marked_failed:
                    if self.cookie_status_tracker.report_failure(final_diag.code):
                        self._notify_listeners("cookie_status", "")

                    self.logger.error(
                        "[DL %s] 下載最終失敗 | code=%s | title=%s | attempts=%s",
                        short_id,
                        final_diag.code,
                        final_diag.title,
                        " ; ".join(attempt_logs),
                    )
                    self.log_download_event(
                        "FAILED",
                        download_item.url,
                        f"[{final_diag.code}] {final_diag.title} | raw={final_diag.raw_excerpt}",
                    )

                    if self.error_handler:
                        self.error_handler.handle_download_error(
                            effective_error, download_item.url, show_user=True
                        )

            if marked_failed and download_item.title == download_item.url and final_diag.category != "network":
                # The download failed before it knew its title. Without a connection asking again is useless.
                self.info_fetcher.submit(download_item.id)

            if success or marked_failed:
                try:
                    self.history_manager.add_download(download_item)
                except Exception as e:
                    self.logger.error("儲存歷史紀錄失敗: %s", e)

        finally:
            with self.queue_lock:
                if is_cancelled and download_item.status == DownloadStatus.DOWNLOADING:
                    download_item.status = DownloadStatus.CANCELLED
                    download_item.stage = "cancelled"

            performed_full_remove = False
            performed_partial_clean = False

            while True:
                action = None
                with self.queue_lock:
                    in_queue = any(it.id == download_item.id for it in self.download_queue)
                    is_completed = (download_item.status == DownloadStatus.COMPLETED)

                    if performed_full_remove:
                        if self.active_downloads.get(download_item.id) is threading.current_thread():
                            self.active_downloads.pop(download_item.id, None)
                        if self._cancel_events.get(download_item.id) is cancel_event:
                            self._cancel_events.pop(download_item.id, None)
                        break
                    elif in_queue and not is_completed and performed_partial_clean:
                        if self.active_downloads.get(download_item.id) is threading.current_thread():
                            self.active_downloads.pop(download_item.id, None)
                        if self._cancel_events.get(download_item.id) is cancel_event:
                            self._cancel_events.pop(download_item.id, None)
                        break
                    else:
                        if is_completed or not in_queue:
                            action = "remove_task_dir"
                        else:
                            action = "clean_task_dir_keep_partial"

                try:
                    linked = _in_linked_folder(download_item)
                    if action == "remove_task_dir":
                        if not linked:
                            remove_task_dir(raw_output_dir, download_item.id)
                        performed_full_remove = True
                    elif action == "clean_task_dir_keep_partial":
                        if not linked:
                            clean_task_dir_keep_partial(raw_output_dir, download_item.id)
                        performed_partial_clean = True
                except Exception as e:
                    self.logger.debug("Task dir cleanup error in worker finally: %s", e)
                    with self.queue_lock:
                        if self.active_downloads.get(download_item.id) is threading.current_thread():
                            self.active_downloads.pop(download_item.id, None)
                        if self._cancel_events.get(download_item.id) is cancel_event:
                            self._cancel_events.pop(download_item.id, None)
                    break

            exiting = self._stopping or process_tracker.tracker.shutting_down
            if not exiting:
                self.save_queue()
                flush_logs()
                self._notify_progress_change(download_item.id)
                self._notify_listeners("updated", download_item.id)
                self._process_queue()

    def _apply_download_info(self, info: dict, download_id: str) -> None:
        with self.queue_lock:
            item = next((i for i in self.download_queue if i.id == download_id), None)
            changed = item is not None and item.status == DownloadStatus.DOWNLOADING and apply_info(item, info)
        if changed:
            self.save_queue()
            self._notify_progress_change(download_id)
            self._notify_listeners("updated", download_id)

    def _normalize_before_moving(
        self, item: DownloadItem, path: Path, cancel_event: threading.Event
    ) -> str:
        """Adjust the volume when the user turned that on. Returns a note for the user or ""."""
        if not auto_normalize.is_enabled(self.settings_manager):
            return ""
        if item.skip_normalize:
            return auto_normalize.NOTE_INTERRUPTED
        with self.queue_lock:
            if item.status != DownloadStatus.DOWNLOADING:
                raise process_tracker.ProcessCancelled("no longer downloading")
            item.stage = "normalizing"
            item.normalizing = True
        try:
            # On disk before the first byte is changed. Without the mark, a program that is ended while
            # it adjusts this song would do so again at every start.
            if not self._save_queue_now():
                return auto_normalize.NOTE_PREFIX
            self._notify_progress_change(item.id)
            self._notify_listeners("updated", item.id)
            return auto_normalize.normalize_download(path, self.settings_manager, cancel_event)
        finally:
            with self.queue_lock:
                item.normalizing = False

    def _on_subprocess_progress(self, progress: dict, download_id: str):
        try:
            if self._stopping or process_tracker.tracker.shutting_down:
                return

            if "info" in progress:
                self._apply_download_info(progress["info"], download_id)
                return

            diag = None
            if "error" in progress:
                diag = analyze_error(progress["error"])

            should_notify = False
            with self.queue_lock:
                item = None
                for it in self.download_queue:
                    if it.id == download_id:
                        item = it
                        break

                if not item or item.status != DownloadStatus.DOWNLOADING:
                    return

                stage = progress.get("stage")
                if stage and stage != "completed":
                    item.stage = stage

                percent = progress.get("percent", item.progress)
                if stage != "completed":
                    item.progress = percent
                item.speed = progress.get("speed", "")
                item.eta = progress.get("eta", "")

                total_bytes = progress.get("total_bytes", 0)
                if total_bytes > 0:
                    item.total_bytes = total_bytes
                    item.downloaded_bytes = int(total_bytes * percent / 100)

                if diag is not None:
                    item.status = DownloadStatus.FAILED
                    item.stage = "failed"
                    item.error_code = diag.code
                    item.error_title = diag.title
                    item.error_message = diag.full_message()

                should_notify = True

            if should_notify:
                self._notify_progress_change(download_id)
                self._notify_listeners("updated", download_id)
        except Exception as e:
            self.logger.error("更新下載進度發生錯誤: %s", e)

    def _prepare_ydl_options(
        self,
        download_item: DownloadItem,
        task_dir: Path,
        browser: str = None,
        use_cookies: bool = False,
        cookie_opts: Optional[Dict] = None,
        use_cover: bool = True,
    ):
        """Prepare format-specific audio extraction arguments and paths."""
        output_template = "%(title)s.%(ext)s"

        extra_args = [
            "--paths",
            f"home:{task_dir.resolve()}",
            "--no-playlist",
        ]

        if download_item.audio_format:
            fmt_obj = get_audio_format(download_item.audio_format)
            format_spec = fmt_obj.format_spec
            extra_args.extend(list(fmt_obj.extract_args))
            if use_cover and download_item.embed_thumbnail:
                extra_args.extend(list(COVER_ARGS))
        else:
            format_spec = "bestaudio/best"
            extra_args.extend([
                "--extract-audio",
                "--audio-format",
                "mp3",
                "--audio-quality",
                "0",
            ])

        extra_args.extend(
            ytdlp_wrapper.metadata_args(
                title=download_item.custom_title,
                artist=download_item.custom_artist,
                track=str(download_item.track_number) if download_item.track_number > 0 else "",
            )
        )
        extra_args.extend([
            "--add-metadata",
            "--windows-filenames",
            "--add-header",
            "Accept-Language: zh-TW,zh;q=0.9,en;q=0.8",
            "--add-header",
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        ])

        if use_cookies and browser:
            resolved_opts = (
                cookie_opts
                if cookie_opts is not None
                else self.cookie_manager.get_cookie_options(download_item.url, browser=browser)
            )
            if resolved_opts:
                extra_args.extend(cookie_opts_to_cli(resolved_opts))
        else:
            self.cookie_manager.add_cookie_file_args(extra_args)

        return extra_args, format_spec, output_template

    def _cancel_download(self, download_id: str):
        event_to_cancel = None
        should_notify = False
        with self.queue_lock:
            for item in self.download_queue:
                if item.id == download_id:
                    if item.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING):
                        item.status = DownloadStatus.CANCELLED
                        item.stage = "cancelled"
                        event_to_cancel = self._cancel_events.get(download_id)
                        should_notify = True
                    break

        if event_to_cancel is not None:
            process_tracker.tracker.cancel(event_to_cancel)

        if should_notify:
            self._notify_progress_change(download_id)
            self._notify_listeners("updated", download_id)

    def _notify_progress_change(self, download_id: str):
        if self._is_shutting_down():
            return
        if download_id in self.progress_callbacks:
            for callback in list(self.progress_callbacks[download_id]):
                try:
                    callback()
                except Exception as e:
                    self.logger.error("Progress callback error: %s", e)

    def _notify_queue_change(self):
        if self._is_shutting_down():
            return
        for callback in list(self.download_callbacks):
            try:
                callback()
            except Exception as e:
                self.logger.error("Queue callback error: %s", e)

    def _get_queue_file_path(self) -> Path:
        return self.settings_manager.settings_dir / "download_queue.json"

    def _write_json_with_timeout(self, path: Path, data, timeout: float = 3.0) -> _WriteJsonResult:
        temp_file = path.parent / f"{path.name}.{uuid.uuid4().hex}.tmp"
        cancelled = [False]
        success = [False]
        write_error = [None]

        def _cleanup():
            try:
                if temp_file.exists():
                    temp_file.unlink()
            except Exception:
                pass

        def _do_write():
            try:
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
            except Exception as e:
                write_error[0] = e
                _cleanup()
                return

            with self._write_commit_lock:
                if cancelled[0]:
                    _cleanup()
                    return
                try:
                    replace_file(temp_file, path)
                    success[0] = True
                except Exception as e:
                    write_error[0] = e
                    _cleanup()

        thread = threading.Thread(target=_do_write, daemon=True)
        thread.start()
        thread.join(timeout)

        if not success[0]:
            if write_error[0] is not None:
                _cleanup()
                return _WriteJsonResult("error", error=write_error[0])

            # Timeout occurred; attempt to mark cancelled under commit lock
            lock_acquired = self._write_commit_lock.acquire(timeout=0.5)
            if lock_acquired:
                try:
                    if not success[0]:
                        cancelled[0] = True
                finally:
                    self._write_commit_lock.release()
            else:
                thread.join(timeout=2.0)

            if success[0]:
                return _WriteJsonResult("success")
            if write_error[0] is not None:
                _cleanup()
                return _WriteJsonResult("error", error=write_error[0])
            _cleanup()
            return _WriteJsonResult("timeout")

        return _WriteJsonResult("success")

    def enable_background_saving(self) -> None:
        """From now on the main thread does not wait for the queue file. Called by the main window."""
        if self._writer is None:
            self._writer = BackgroundWriter(self._save_queue_now, "queue-writer")

    def save_queue(self):
        """
        Write the queue file. Worker threads wait for it; the main thread hands it to the writer, so a
        slow disk or a virus scan cannot freeze the window. While closing it is always written here.
        """
        writer = self._writer
        if (
            writer is not None
            and not self._stopping
            and threading.current_thread() is threading.main_thread()
            and writer.request()
        ):
            return
        self._save_queue_now()

    def _save_queue_now(self) -> bool:
        # The snapshot is taken under _save_lock, so an older state can never replace a newer one
        try:
            self.queue_file.parent.mkdir(parents=True, exist_ok=True)
            with self._save_lock:
                with self.queue_lock:
                    queue_data = []
                    for item in self.download_queue:
                        item_dict = asdict(item)
                        if item.id in self._interrupted_task_ids and item.status == DownloadStatus.CANCELLED:
                            item_dict["status"] = "pending"
                            item_dict["stage"] = "preparing"
                            item_dict["progress"] = 0.0
                            item_dict["speed"] = ""
                            item_dict["eta"] = ""
                        else:
                            item_dict["status"] = item.status.value
                        queue_data.append(item_dict)

                res = self._write_json_with_timeout(self.queue_file, queue_data)
                if res.status == "success":
                    flush_logs()
                    return True
                if res.status == "timeout":
                    self.logger.warning("寫入下載佇列逾時")
                else:
                    self.logger.error(
                        "寫入下載佇列失敗 (%s): %s",
                        type(res.error).__name__ if res.error else "Unknown",
                        res.error,
                    )
        except Exception as e:
            self.logger.error("儲存下載佇列失敗: %s", e)
        return False

    def _remove_items(self, predicate: Callable[[DownloadItem], bool]) -> int:
        """
        Unified queue removal helper. Filters queue under queue_lock,
        and removes task directories outside the lock for items not actively downloading.
        """
        removed_items = []
        with self.queue_lock:
            new_queue = []
            for item in self.download_queue:
                if predicate(item):
                    removed_items.append(item)
                else:
                    new_queue.append(item)
            self.download_queue = new_queue
            active_ids = set(self.active_downloads.keys())

        for item in removed_items:
            if item.id not in active_ids:
                try:
                    if not _in_linked_folder(item):
                        remove_task_dir(item.output_path, item.id)
                except Exception as e:
                    self.logger.debug("Failed to remove task dir for item %s: %s", item.id, e)

        for item in removed_items:
            self._notify_listeners("removed", item.id)

        return len(removed_items)

    def load_queue(self):
        try:
            if not self.queue_file.exists():
                return

            with open(self.queue_file, "r", encoding="utf-8") as f:
                queue_data = json.load(f)

            valid_fields = {f.name for f in fields(DownloadItem)}
            loaded_items = []
            for raw_dict in queue_data:
                item_dict = {k: v for k, v in raw_dict.items() if k in valid_fields}
                try:
                    status = DownloadStatus(item_dict.get("status", "pending"))
                except ValueError:
                    status = DownloadStatus.PENDING
                item_dict["status"] = status
                if item_dict.pop("normalizing", False):
                    item_dict["skip_normalize"] = True
                download_item = DownloadItem(**item_dict)
                download_item.track_number = _small_int(download_item.track_number, 0, 99999)
                download_item.track_digits = _small_int(download_item.track_digits, 2, 5)
                for name in ("custom_title", "custom_artist", "subfolder", "output_path"):
                    if not isinstance(getattr(download_item, name), str):
                        setattr(download_item, name, "")

                if not download_item.audio_format:
                    if not download_item.audio_quality_label:
                        download_item.audio_quality_label = "MP3"

                if download_item.status == DownloadStatus.DOWNLOADING:
                    download_item.status = DownloadStatus.PENDING
                    download_item.stage = "preparing"
                    download_item.progress = 0.0
                    download_item.speed = ""
                    download_item.eta = ""
                loaded_items.append(download_item)

            with self.queue_lock:
                self.download_queue = loaded_items

            self._remove_items(lambda it: it.status == DownloadStatus.CANCELLED)
            self._cleanup_old_failed_downloads()
        except Exception as e:
            self.logger.error("讀取下載佇列失敗: %s", e)

    def _cleanup_old_failed_downloads(self):
        try:
            current_time = time.time()
            cleanup_threshold = 24 * 60 * 60
            self._remove_items(
                lambda item: item.status == DownloadStatus.FAILED
                and current_time - item.created_at > cleanup_threshold
            )
        except Exception as e:
            self.logger.error("清理過期失敗佇列錯誤: %s", e)

    def clear_completed_downloads_simple(self):
        try:
            return self._remove_items(
                lambda item: item.status in [
                    DownloadStatus.COMPLETED,
                    DownloadStatus.FAILED,
                    DownloadStatus.CANCELLED,
                ]
            )
        except Exception:
            return 0
