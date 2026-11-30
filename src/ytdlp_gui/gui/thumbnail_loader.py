# -*- coding: utf-8 -*-
"""
Thumbnail Loader - Asynchronous, offline-safe, multi-worker thumbnail loader.
Handles fetching, caching, PIL decoding, and slot delivery via main-thread polling.
"""

from collections import OrderedDict
import io
import logging
import queue
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)


class ThumbnailLoader:
    """
    Asynchronous image fetcher and LRU cache with fixed worker threads.
    Decoupled from Tk widgets: results are delivered via thread-safe polling.
    """

    def __init__(
        self,
        fetch: Optional[Callable] = None,
        workers: int = 3,
        timeout: float = 8.0,
        cache_size: int = 200,
        proxies_provider: Optional[Callable[[], Optional[dict]]] = None,
    ):
        self._fetch = fetch or self._default_fetch
        self._max_workers = workers
        self._timeout = timeout
        self._cache_size = cache_size
        self._proxies_provider = proxies_provider

        self._lock = threading.Lock()
        self._started = False
        self._stopped = False
        self._slots: Dict[Any, Tuple[str, Callable]] = {}
        self._work_queue: queue.Queue = queue.Queue()
        self._in_flight: Set[str] = set()
        self._failed_urls: Set[str] = set()
        self._cache: OrderedDict = OrderedDict()
        self._delivery_queue: queue.Queue = queue.Queue()
        self._workers: List[threading.Thread] = []

    def request(self, slot: Any, url: Optional[str], apply: Callable) -> None:
        """Register a slot desiring a specific thumbnail URL."""
        with self._lock:
            if self._stopped:
                return

            clean_url = (url or "").strip()
            self._slots[slot] = (clean_url, apply)

            if not clean_url or not (clean_url.startswith("http://") or clean_url.startswith("https://")):
                return

            # Check memory cache
            if clean_url in self._cache:
                self._cache.move_to_end(clean_url)
                img = self._cache[clean_url]
                self._delivery_queue.put((clean_url, img))
                return

            # Check previously failed
            if clean_url in self._failed_urls:
                return

            # Check in flight
            if clean_url in self._in_flight:
                return

            self._in_flight.add(clean_url)
            self._ensure_started()
            self._work_queue.put(clean_url)

    def release(self, slot: Any) -> None:
        """Disassociate slot so it no longer receives thumbnail deliveries."""
        with self._lock:
            self._slots.pop(slot, None)

    def poll(self) -> None:
        """Process completed image downloads on the UI main thread."""
        with self._lock:
            if self._stopped:
                return

            deliveries: List[Tuple[str, Any]] = []
            while not self._delivery_queue.empty():
                try:
                    deliveries.append(self._delivery_queue.get_nowait())
                except queue.Empty:
                    break

            slots_snapshot = dict(self._slots)

        for url, img in deliveries:
            for slot, (expected_url, apply_fn) in list(slots_snapshot.items()):
                with self._lock:
                    curr = self._slots.get(slot)
                    if not curr or curr[0] != url:
                        continue
                try:
                    apply_fn(img)
                except Exception as exc:
                    logger.debug("Slot apply 交付異常: %s", type(exc).__name__)

    def shutdown(self) -> None:
        """Stop fetching, discard unstarted requests, clear slots without joining threads."""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            self._slots.clear()

            while not self._work_queue.empty():
                try:
                    self._work_queue.get_nowait()
                    self._work_queue.task_done()
                except Exception:
                    break

            while not self._delivery_queue.empty():
                try:
                    self._delivery_queue.get_nowait()
                except Exception:
                    break

            # Wake the workers, which wait without a timeout
            for _ in self._workers:
                self._work_queue.put(None)

    def _ensure_started(self) -> None:
        if not self._started and not self._stopped:
            self._started = True
            for i in range(self._max_workers):
                t = threading.Thread(
                    target=self._worker_loop,
                    name=f"ThumbnailWorker-{i+1}",
                    daemon=True,
                )
                self._workers.append(t)
                t.start()

    def _worker_loop(self) -> None:
        while True:
            # Waits without a timeout: an idle program does nothing at all
            url = self._work_queue.get()
            if url is None:
                break

            with self._lock:
                if self._stopped:
                    self._work_queue.task_done()
                    break

            try:
                proxies = None
                if self._proxies_provider:
                    try:
                        proxies = self._proxies_provider()
                    except Exception as p_err:
                        logger.debug("取得 proxies 失敗: %s", type(p_err).__name__)

                raw_bytes = self._fetch(url, timeout=self._timeout, proxies=proxies)
                if not raw_bytes or len(raw_bytes) > 5 * 1024 * 1024:
                    raise ValueError("Payload size outside limits")

                from PIL import Image

                img = Image.open(io.BytesIO(raw_bytes))
                if img.width > 4000 or img.height > 4000:
                    raise ValueError("Image dimension exceeds 4000x4000")

                img.load()
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.mode else "RGB")

                with self._lock:
                    if self._stopped:
                        break
                    self._in_flight.discard(url)
                    self._cache[url] = img
                    if len(self._cache) > self._cache_size:
                        self._cache.popitem(last=False)
                    self._delivery_queue.put((url, img))
            except Exception as exc:
                # Log ONLY exception type name to never leak proxy credentials
                logger.debug("縮圖抓取或解碼失敗 (url=%s, err_type=%s)", url, type(exc).__name__)
                with self._lock:
                    self._in_flight.discard(url)
                    self._failed_urls.add(url)
            finally:
                self._work_queue.task_done()

    @staticmethod
    def _default_fetch(url: str, timeout: float = 8.0, proxies: Optional[dict] = None) -> bytes:
        import time
        import requests

        resp = requests.get(url, timeout=timeout, proxies=proxies, stream=True)
        try:
            if resp.status_code != 200:
                raise ValueError(f"HTTP status {resp.status_code}")

            chunks: List[bytes] = []
            total = 0
            max_bytes = 5 * 1024 * 1024
            start_time = time.monotonic()
            max_duration = timeout * 3
            for chunk in resp.iter_content(chunk_size=16384):
                if time.monotonic() - start_time > max_duration:
                    raise TimeoutError("Overall thumbnail download duration exceeded timeout limit")
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError("Exceeded 5MB limit")
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            # A streamed response keeps its socket until closed.
            resp.close()
