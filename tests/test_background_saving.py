# -*- coding: utf-8 -*-
"""Saving without blocking the window, idle workers, lazy imports (M18, M20)."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from ytdlp_gui.core import settings_manager as sm
from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus, _WriteJsonResult
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.gui.thumbnail_loader import ThumbnailLoader
from ytdlp_gui.utils.background_writer import BackgroundWriter

REPO = Path(__file__).resolve().parents[1]
URL = "https://www.youtube.com/watch?v=abcdefghijk"


def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


# ---- BackgroundWriter ----------------------------------------------------------------------------


def test_requests_during_a_save_are_merged_and_the_last_state_is_written():
    state, written = [0], []
    first, go_on = threading.Event(), threading.Event()

    def save():
        written.append(state[0])
        first.set()
        go_on.wait(5)

    writer = BackgroundWriter(save, "test")
    assert writer.request()
    assert first.wait(5)
    for n in range(1, 50):
        state[0] = n
        assert writer.request()
    go_on.set()
    assert wait_for(lambda: len(written) >= 2)
    time.sleep(0.1)
    assert written == [0, 49]
    writer.close()


def test_request_does_not_wait():
    go_on = threading.Event()
    writer = BackgroundWriter(lambda: go_on.wait(5), "test")
    started = time.monotonic()
    for _ in range(100):
        writer.request()
    assert time.monotonic() - started < 0.2
    go_on.set()
    writer.close()


def test_closed_writer_refuses_and_its_thread_ends():
    saved = []
    writer = BackgroundWriter(lambda: saved.append(1), "test")
    writer.close()
    assert writer.request() is False
    writer._thread.join(5)
    assert not writer._thread.is_alive() and saved == []


def test_failing_save_does_not_end_the_writer():
    calls = []

    def save():
        calls.append(1)
        raise OSError("disk")

    writer = BackgroundWriter(save, "test")
    writer.request()
    assert wait_for(lambda: len(calls) == 1)
    writer.request()
    assert wait_for(lambda: len(calls) == 2)
    writer.close()


# ---- queue file --------------------------------------------------------------------------------------


@pytest.fixture
def manager(monkeypatch):
    m = DownloadManager(SettingsManager())
    m.engine_gate = lambda: False
    monkeypatch.setattr(m.info_fetcher, "submit", lambda item_id: None)
    yield m
    m.stop_all_downloads()


def _saved(m):
    return [entry["url"] for entry in json.loads(m.queue_file.read_text(encoding="utf-8"))]


def test_without_a_window_saving_is_immediate(manager):
    manager.add_batch_downloads([URL])
    assert _saved(manager) == [URL]


def test_slow_disk_does_not_block_the_main_thread(manager, monkeypatch):
    go_on = threading.Event()
    real = manager._write_json_with_timeout
    monkeypatch.setattr(manager, "_write_json_with_timeout", lambda *a: (go_on.wait(5), real(*a))[1])
    manager.enable_background_saving()
    started = time.monotonic()
    manager.add_batch_downloads([URL])
    assert time.monotonic() - started < 0.5
    go_on.set()
    assert wait_for(lambda: manager.queue_file.exists() and _saved(manager) == [URL])


def test_worker_threads_still_wait_for_the_file(manager):
    manager.enable_background_saving()
    result = []

    def work():
        manager.add_batch_downloads([URL])
        result.append(_saved(manager))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(10)
    assert result == [[URL]]


def test_closing_writes_the_final_state_before_it_returns(manager, monkeypatch):
    manager.enable_background_saving()
    [item_id] = manager.add_batch_downloads([URL])
    with manager.queue_lock:
        manager.download_queue[0].title = "newest title"
        manager.download_queue[0].status = DownloadStatus.DOWNLOADING
    manager.stop_all_downloads()
    [entry] = json.loads(manager.queue_file.read_text(encoding="utf-8"))
    assert entry["title"] == "newest title" and entry["status"] == "pending"


def test_an_older_state_never_replaces_a_newer_one(manager, monkeypatch):
    """A slow background save that began earlier must not finish after the final save."""
    order = []
    begun, go_on = threading.Event(), threading.Event()
    real = manager._write_json_with_timeout

    def slow(path, data, *rest):
        if not order:
            order.append("slow")
            begun.set()
            go_on.wait(2)
        return real(path, data, *rest)

    monkeypatch.setattr(manager, "_write_json_with_timeout", slow)
    manager.enable_background_saving()
    manager.add_batch_downloads([URL])
    assert begun.wait(5)
    second = "https://www.youtube.com/watch?v=bbbbbbbbbbb"
    manager.add_batch_downloads([second])
    threading.Timer(0.3, go_on.set).start()
    manager.stop_all_downloads()
    time.sleep(0.3)
    assert _saved(manager) == [URL, second]


def test_failed_write_keeps_the_last_good_file(manager, monkeypatch):
    manager.add_batch_downloads([URL])
    monkeypatch.setattr(manager, "_write_json_with_timeout", lambda *a: _WriteJsonResult("error", OSError("x")))
    manager.add_batch_downloads(["https://www.youtube.com/watch?v=bbbbbbbbbbb"])
    assert _saved(manager) == [URL]


def test_file_that_is_being_read_for_a_moment_is_replaced(manager):
    manager.add_batch_downloads([URL])
    with open(manager.queue_file, "rb"):
        # Without closing it the replacement is refused; another thread closes the program's view of it
        handle = open(manager.queue_file, "rb")
        threading.Timer(0.3, handle.close).start()
    manager.add_batch_downloads(["https://www.youtube.com/watch?v=bbbbbbbbbbb"])
    assert _saved(manager) == [URL, "https://www.youtube.com/watch?v=bbbbbbbbbbb"]


def test_replace_gives_up_after_a_while(tmp_path, monkeypatch):
    from ytdlp_gui.utils import atomic_replace

    monkeypatch.setattr(atomic_replace, "DELAY_S", 0)
    source, target = tmp_path / "a", tmp_path / "b"
    source.write_bytes(b"new")
    target.write_bytes(b"old")
    with open(target, "rb"):
        with pytest.raises(PermissionError):
            atomic_replace.replace_file(source, target)
    assert target.read_bytes() == b"old" and source.exists()
    with pytest.raises(FileNotFoundError):
        atomic_replace.replace_file(tmp_path / "missing", target)


# ---- settings file ------------------------------------------------------------------------------------


def _settings(s):
    return json.loads(s.settings_file.read_text(encoding="utf-8"))


def test_interrupted_settings_write_keeps_the_old_file(monkeypatch):
    s = SettingsManager()
    s.set("default_audio_format", "m4a")
    s.save_settings()
    monkeypatch.setattr(sm, "replace_file", lambda *a: (_ for _ in ()).throw(PermissionError("x")))
    s.set("default_audio_format", "opus")
    s.save_settings()
    assert _settings(s)["default_audio_format"] == "m4a"
    assert [p.name for p in s.settings_dir.iterdir() if p.suffix == ".tmp"] == []


def test_settings_write_that_is_too_late_is_dropped(tmp_path, monkeypatch):
    target = tmp_path / "settings.json"
    go_on = threading.Event()
    real = os.fsync
    with monkeypatch.context() as m:
        m.setattr(sm.os, "fsync", lambda fd: (go_on.wait(5), real(fd))[1])
        assert sm._write_json_with_timeout(target, {"v": "old"}, timeout=0.1) is False
        go_on.set()
        time.sleep(0.3)
        assert not target.exists(), "the abandoned write was committed"
    assert sm._write_json_with_timeout(target, {"v": "new"}) is True
    time.sleep(0.2)
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": "new"}
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_settings_write_is_dropped_between_two_attempts_to_replace_the_file(tmp_path):
    folder = tmp_path / "own"
    folder.mkdir()
    target = folder / "settings.json"
    target.write_text("{}", encoding="utf-8")
    with open(target, "rb"):
        assert sm._write_json_with_timeout(target, {"v": "old"}, timeout=0.2) is False
    time.sleep(0.3)
    assert target.read_text(encoding="utf-8") == "{}", "an abandoned write came through"
    assert [p.name for p in folder.iterdir()] == ["settings.json"]


def test_slow_disk_does_not_block_changing_a_setting(monkeypatch):
    s = SettingsManager()
    go_on = threading.Event()
    real = sm._write_json_with_timeout
    monkeypatch.setattr(sm, "_write_json_with_timeout", lambda *a: (go_on.wait(5), real(*a))[1])
    s.enable_background_saving()
    started = time.monotonic()
    s.set("default_audio_format", "opus")
    s.save_settings()
    assert time.monotonic() - started < 0.5
    go_on.set()
    s.finish_saving()
    assert _settings(s)["default_audio_format"] == "opus"


def test_finish_saving_writes_the_newest_settings():
    s = SettingsManager()
    s.enable_background_saving()
    for value in ("m4a", "opus", "mp3_320"):
        s.set("default_audio_format", value)
        s.save_settings()
    s.finish_saving()
    assert _settings(s)["default_audio_format"] == "mp3_320"
    s.set("default_audio_format", "m4a")
    s.save_settings()  # after closing it is written directly again
    assert _settings(s)["default_audio_format"] == "m4a"


# ---- idle workers ---------------------------------------------------------------------------------------


def test_thumbnail_workers_wait_without_polling_and_end_on_shutdown():
    loader = ThumbnailLoader(fetch=lambda *a, **k: b"", workers=3)
    loader.request("slot", "https://i.ytimg.com/x.jpg", lambda img: None)
    assert wait_for(lambda: not loader._in_flight)
    calls = []
    real = loader._work_queue.get
    loader._work_queue.get = lambda *a, **k: (calls.append((a, k)), real(*a, **k))[1]
    time.sleep(0.6)
    assert len(calls) == 0, "an idle worker must not wake up"
    loader.shutdown()
    for thread in loader._workers:
        thread.join(2)
    assert not any(t.is_alive() for t in loader._workers)


def test_info_workers_wait_without_polling_and_end_on_shutdown(monkeypatch):
    m = DownloadManager(SettingsManager())
    fetched = threading.Event()
    monkeypatch.setattr(m.info_fetcher, "_fetch_item_info", lambda item_id: fetched.set())
    m.info_fetcher.submit("id")
    assert fetched.wait(5)
    calls = []
    real = m.info_fetcher._queue.get
    m.info_fetcher._queue.get = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
    time.sleep(0.6)
    assert calls == []
    m.info_fetcher.shutdown()
    for thread in m.info_fetcher._workers:
        thread.join(2)
    assert not any(t.is_alive() for t in m.info_fetcher._workers)


def test_info_worker_ends_on_shutdown_while_paused():
    m = DownloadManager(SettingsManager())
    m.parse_gate = lambda: False
    m.info_fetcher.submit("id")
    time.sleep(0.2)
    m.info_fetcher.shutdown()
    for thread in m.info_fetcher._workers:
        thread.join(2)
    assert not any(t.is_alive() for t in m.info_fetcher._workers)


# ---- lazy import -------------------------------------------------------------------------------------------


def test_requests_is_not_imported_at_start(tmp_path):
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "import ytdlp_gui.utils.redaction, ytdlp_gui.core.binary_manager, ytdlp_gui.core.update_checker,"
        " ytdlp_gui.utils.logger, ytdlp_gui.core.engine_service;"
        "from ytdlp_gui.utils import redaction; redaction.scrub_log_text('x'); redaction.register_proxy('http://a:b@c:1');"
        "assert 'requests' not in sys.modules;"
        "import ytdlp_gui.utils.redaction as r; print(r.error_for_log(ValueError('plain')));"
        "import requests; print(r.error_for_log(requests.exceptions.InvalidURL('http://u:p@x')))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(REPO / "src")], capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, cwd=tmp_path, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    from ytdlp_gui.utils.redaction import OMITTED

    assert result.stdout.splitlines() == ["plain", OMITTED]


def test_lazy_module_behaves_like_the_module(monkeypatch):
    import requests as real

    from ytdlp_gui.utils.lazy import requests as lazy

    assert lazy.get is real.get and lazy.exceptions is real.exceptions
    with monkeypatch.context() as m:
        m.setattr(lazy, "get", "patched")
        assert real.get == "patched"
    assert callable(real.get)
    with pytest.raises(AttributeError):
        lazy.does_not_exist
    try:
        raise real.exceptions.Timeout("x")
    except lazy.RequestException:
        pass
