# -*- coding: utf-8 -*-
"""
Tests for ThumbnailLoader (Milestone M8).
Verifies worker concurrency, caching, request coalescing, rapid switching,
release disassociation, exception containment, failure handling, shutdown latency,
and proxy credential privacy.
"""

import io
import logging
import threading
import time
from typing import List
from PIL import Image
import pytest

from ytdlp_gui.gui.thumbnail_loader import ThumbnailLoader


def _make_png_bytes(width: int = 64, height: int = 36, color=(255, 0, 0)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_thumbnail_loader_worker_concurrency_capped_at_three():
    """Worker concurrency is capped at exactly 3 workers under load."""
    active = 0
    max_active = 0
    lock = threading.Lock()
    gate = threading.Event()
    three_workers_reached = threading.Event()

    def fetch(url, **kwargs):
        nonlocal active, max_active
        with lock:
            active += 1
            if active > max_active:
                max_active = active
            if active == 3:
                three_workers_reached.set()
        gate.wait(timeout=2.0)
        with lock:
            active -= 1
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=fetch, workers=3)
    for i in range(10):
        loader.request(f"slot_{i}", f"https://example.com/img_{i}.png", lambda img: None)

    assert three_workers_reached.wait(timeout=2.0)
    assert max_active == 3
    gate.set()
    loader.shutdown()


def test_thumbnail_loader_cache_fetches_once():
    """Cached images are retrieved from memory without repeated fetch calls."""
    fetch_count = 0

    def fetch(url, **kwargs):
        nonlocal fetch_count
        fetch_count += 1
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=fetch)
    loader.request("slot1", "https://example.com/cached.png", lambda img: None)
    time.sleep(0.2)
    loader.poll()
    assert fetch_count == 1

    received = []
    loader.request("slot2", "https://example.com/cached.png", lambda img: received.append(img))
    loader.poll()
    assert len(received) == 1
    assert fetch_count == 1


def test_thumbnail_loader_coalesces_same_url():
    """Multiple slots requesting the same in-flight URL are coalesced into a single fetch."""
    fetch_count = 0
    gate = threading.Event()

    def fetch(url, **kwargs):
        nonlocal fetch_count
        fetch_count += 1
        gate.wait(timeout=2.0)
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=fetch)
    r1, r2 = [], []
    loader.request("s1", "https://example.com/same.png", lambda img: r1.append(img))
    loader.request("s2", "https://example.com/same.png", lambda img: r2.append(img))

    gate.set()
    time.sleep(0.2)
    loader.poll()

    assert fetch_count == 1
    assert len(r1) == 1 and len(r2) == 1


def test_thumbnail_loader_rapid_url_switch_discards_old_result():
    """Switching a slot's desired URL before the old fetch returns ignores the old result."""
    gate_slow = threading.Event()

    def fetch(url, **kwargs):
        if "slow" in url:
            gate_slow.wait(timeout=2.0)
            return _make_png_bytes(color=(1, 1, 1))
        return _make_png_bytes(color=(2, 2, 2))

    loader = ThumbnailLoader(fetch=fetch)
    delivered = []
    loader.request("slot", "https://example.com/slow.png", lambda img: delivered.append("slow"))
    loader.request("slot", "https://example.com/fast.png", lambda img: delivered.append("fast"))

    gate_slow.set()
    time.sleep(0.2)
    loader.poll()

    assert delivered == ["fast"]


def test_thumbnail_loader_release_prevents_delivery():
    """Released slots never receive thumbnail deliveries."""
    gate = threading.Event()
    fetch_completed = threading.Event()

    def fetch(url, **kwargs):
        gate.wait(timeout=2.0)
        res = _make_png_bytes()
        fetch_completed.set()
        return res

    loader = ThumbnailLoader(fetch=fetch)
    delivered = []
    loader.request("slot_x", "https://example.com/x.png", lambda img: delivered.append(img))
    loader.release("slot_x")

    gate.set()
    assert fetch_completed.wait(timeout=2.0)
    t0 = time.monotonic()
    queue_ready = False
    while time.monotonic() - t0 < 2.0:
        if not loader._delivery_queue.empty():
            queue_ready = True
            break
        time.sleep(0.01)
    assert queue_ready, "Delivery queue should be non-empty before polling"
    assert not loader._delivery_queue.empty()
    loader.poll()

    assert delivered == []
    loader.shutdown()


def test_thumbnail_loader_apply_exception_contained():
    """Exceptions in slot apply callbacks are silenced and do not block other deliveries."""
    loader = ThumbnailLoader(fetch=lambda url, **kwargs: _make_png_bytes())
    delivered = []

    def bad_apply(img):
        raise RuntimeError("Widget already destroyed")

    def good_apply(img):
        delivered.append("ok")

    loader.request("bad_slot", "https://example.com/1.png", bad_apply)
    loader.request("good_slot", "https://example.com/2.png", good_apply)

    time.sleep(0.2)
    loader.poll()

    assert delivered == ["ok"]


def test_thumbnail_loader_failures_silent_and_cached():
    """Non-images, oversized payloads, and timeouts fail silently and are not refetched."""
    call_count = 0

    def bad_fetch(url, **kwargs):
        nonlocal call_count
        call_count += 1
        if "not_image" in url:
            return b"THIS IS NOT A VALID IMAGE"
        elif "huge" in url:
            return b"X" * (6 * 1024 * 1024)
        elif "timeout" in url:
            raise TimeoutError("Simulated network timeout")
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=bad_fetch)
    delivered = []

    loader.request("s1", "https://example.com/not_image.png", lambda img: delivered.append(img))
    loader.request("s2", "https://example.com/huge.png", lambda img: delivered.append(img))
    loader.request("s3", "https://example.com/timeout.png", lambda img: delivered.append(img))

    time.sleep(0.3)
    loader.poll()
    assert delivered == []

    # Re-requesting failed URLs must not trigger new fetches
    initial_calls = call_count
    loader.request("s1_again", "https://example.com/not_image.png", lambda img: delivered.append(img))
    time.sleep(0.1)
    assert call_count == initial_calls


def test_thumbnail_loader_non_http_urls_ignored():
    """Non-http URLs are completely ignored without triggering fetch calls."""
    fetch_called = False

    def fetch(url, **kwargs):
        nonlocal fetch_called
        fetch_called = True
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=fetch)
    loader.request("s1", "ftp://example.com/thumb.png", lambda img: None)
    loader.request("s2", "", lambda img: None)
    loader.request("s3", "file:///C:/test.png", lambda img: None)

    time.sleep(0.1)
    assert fetch_called is False


def test_thumbnail_loader_shutdown_latency_and_unstarted_discard():
    """Shutdown with 50 queued items returns within 3s and cancels pending jobs."""
    block_gate = threading.Event()
    workers_started = threading.Event()
    fetch_attempts = 0
    lock = threading.Lock()

    def blocking_fetch(url, **kwargs):
        nonlocal fetch_attempts
        with lock:
            fetch_attempts += 1
            if fetch_attempts == 3:
                workers_started.set()
        block_gate.wait(timeout=5.0)
        return _make_png_bytes()

    loader = ThumbnailLoader(fetch=blocking_fetch, workers=3)
    for i in range(50):
        loader.request(f"slot_{i}", f"https://example.com/bulk_{i}.png", lambda img: None)

    assert workers_started.wait(timeout=2.0)
    with lock:
        assert fetch_attempts == 3
    assert loader._work_queue.qsize() > 0

    t0 = time.time()
    loader.shutdown()
    duration = time.time() - t0
    assert duration < 3.0

    # Unblock in-flight workers
    block_gate.set()
    time.sleep(0.1)

    with lock:
        # None of the remaining 47 queued tasks were started
        assert fetch_attempts == 3


def test_thumbnail_loader_logs_contain_no_proxy_password(caplog):
    """Logs and exceptions never leak proxy user/password credentials."""
    secret_url = "http://myuser:s3cretPassword@proxyserver.com:8080"
    exception_fired = threading.Event()

    def leaky_fetch(url, timeout=8.0, proxies=None):
        exception_fired.set()
        raise RuntimeError(f"Connection failed via proxy: {secret_url}")

    loader = ThumbnailLoader(
        fetch=leaky_fetch,
        proxies_provider=lambda: {"http": secret_url, "https": secret_url},
    )

    with caplog.at_level(logging.DEBUG):
        loader.request("slot_secret", "https://example.com/target.png", lambda img: None)
        assert exception_fired.wait(timeout=2.0)
        for _ in range(50):
            if caplog.records:
                break
            time.sleep(0.02)

    assert exception_fired.is_set()
    assert len(caplog.records) > 0
    assert any("RuntimeError" in record.getMessage() for record in caplog.records)
    for record in caplog.records:
        msg = record.getMessage()
        assert "s3cretPassword" not in msg
        assert "myuser" not in msg
    loader.shutdown()


def test_default_fetch_overall_timeout_raises_timeout_error(monkeypatch):
    """Default fetch aborts and raises TimeoutError if streaming exceeds timeout * 3."""
    import time
    from unittest.mock import MagicMock

    fake_resp = MagicMock()
    fake_resp.status_code = 200

    time_state = {"now": 100.0}

    def slow_iter_content(chunk_size=16384):
        yield b"chunk1"
        time_state["now"] += 30.0
        yield b"chunk2"

    fake_resp.iter_content = slow_iter_content

    monkeypatch.setattr(time, "monotonic", lambda: time_state["now"])

    import requests
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: fake_resp)

    with pytest.raises(TimeoutError, match="exceeded timeout limit"):
        ThumbnailLoader._default_fetch("https://example.com/slow.png", timeout=5.0)
    fake_resp.close.assert_called_once()


def test_default_fetch_closes_response_on_http_error(monkeypatch):
    """A rejected response must not keep its connection open."""
    from unittest.mock import MagicMock
    import requests

    fake_resp = MagicMock()
    fake_resp.status_code = 404
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: fake_resp)

    with pytest.raises(ValueError, match="404"):
        ThumbnailLoader._default_fetch("https://example.com/missing.png", timeout=5.0)
    fake_resp.close.assert_called_once()


def test_default_fetch_success(monkeypatch):
    """Default fetch successfully downloads and returns bytes."""
    from unittest.mock import MagicMock
    import requests

    png_data = _make_png_bytes(64, 36)
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.iter_content = lambda chunk_size=16384: [png_data]
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: fake_resp)

    result = ThumbnailLoader._default_fetch("https://example.com/ok.png", timeout=5.0)
    assert result == png_data
    fake_resp.close.assert_called_once()
