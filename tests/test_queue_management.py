# -*- coding: utf-8 -*-
"""
Tests for queue management: batch add, background info fetching, retry lifecycle,
cleanup races, removal, concurrency adjustments, global listeners, and atomic persistence.
Offline tests - no real network or real yt-dlp calls.
"""

import json
import logging
import os
from pathlib import Path
import threading
import time

import pytest

from ytdlp_gui.core import process_tracker, ytdlp_wrapper
from ytdlp_gui.core.download_manager import (
    DownloadItem,
    DownloadManager,
    DownloadStatus,
    _clamp_concurrent,
)
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.task_files import create_task_dir, task_dir_for


def _simulate_successful_download(extra_args=None, progress_callback=None, ext="mp3", filename="out"):
    task_dir = None
    if extra_args:
        for idx, arg in enumerate(extra_args):
            if arg == "--paths" and idx + 1 < len(extra_args):
                val = extra_args[idx + 1]
                if val.startswith("home:"):
                    task_dir = Path(val[5:])
                    break
    if task_dir:
        task_dir.mkdir(parents=True, exist_ok=True)
        out_file = task_dir / f"{filename}.{ext}"
        out_file.write_bytes(b"dummy audio content")
        if progress_callback:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return out_file
    return None


def test_start_lifecycle_and_resumption(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    queue_file = sm.settings_dir / "download_queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)

    task_id = "11112222333344445555666677778888"
    initial_item = {
        "id": task_id,
        "url": "https://www.youtube.com/watch?v=start_test_1",
        "title": "Start Lifecycle Track",
        "output_path": str(app_root),
        "status": "pending",
        "created_at": time.time(),
        "audio_format": "mp3_320",
    }
    queue_file.write_text(json.dumps([initial_item]), encoding="utf-8")

    worker_started = threading.Event()

    def mock_download(*args, extra_args=None, progress_callback=None, **kwargs):
        worker_started.set()
        _simulate_successful_download(extra_args=extra_args, progress_callback=progress_callback)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    dm = DownloadManager(sm)

    # Affirm premise: item is in queue as PENDING before start()
    item = dm.get_download_item(task_id)
    assert item is not None
    assert item.status == DownloadStatus.PENDING
    assert len(dm.active_downloads) == 0
    assert not worker_started.is_set(), "Worker must not start before dm.start()"

    # Call start() -> worker should start
    dm.start()
    assert worker_started.wait(timeout=5.0), "Worker did not start after dm.start()"

    # Wait for completion
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if dm.get_download_item(task_id).status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)
    assert dm.get_download_item(task_id).status == DownloadStatus.COMPLETED

    # Calling start() repeatedly has no negative side effects
    dm.start()
    dm.start()

    # After stop_all_downloads(), start() must have no effect
    dm.stop_all_downloads()
    assert dm._stopping is True

    stopped_pending_id = "99998888777766665555444433332222"
    stopped_item = DownloadItem(
        id=stopped_pending_id,
        url="https://www.youtube.com/watch?v=start_test_after_stop",
        title="Pending After Stop",
        output_path=str(app_root),
        status=DownloadStatus.PENDING,
    )
    with dm.queue_lock:
        dm.download_queue.append(stopped_item)

    dm.start()
    # The worker of the completed song may still be cleaning up; only a new one would be wrong
    deadline = time.time() + 5.0
    while time.time() < deadline and dm.active_downloads:
        time.sleep(0.02)
    assert dm.active_downloads == {}
    assert dm.get_download_item(stopped_pending_id).status == DownloadStatus.PENDING


def test_no_downloads_before_start_even_with_queue_triggering_operations(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    queue_file = sm.settings_dir / "download_queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)

    pending_id_1 = "aaaa0000111122223333444455556666"
    pending_id_2 = "bbbb0000111122223333444455556666"
    failed_id_1 = "cccc0000111122223333444455556666"

    initial_items = [
        {
            "id": pending_id_1,
            "url": "https://www.youtube.com/watch?v=before_start_p1",
            "title": "Pending 1",
            "output_path": str(app_root),
            "status": "pending",
            "created_at": time.time(),
            "audio_format": "mp3_320",
        },
        {
            "id": pending_id_2,
            "url": "https://www.youtube.com/watch?v=before_start_p2",
            "title": "Pending 2",
            "output_path": str(app_root),
            "status": "pending",
            "created_at": time.time(),
            "audio_format": "mp3_320",
        },
        {
            "id": failed_id_1,
            "url": "https://www.youtube.com/watch?v=before_start_f1",
            "title": "Failed 1",
            "output_path": str(app_root),
            "status": "failed",
            "created_at": time.time(),
            "audio_format": "mp3_320",
        },
    ]
    queue_file.write_text(json.dumps(initial_items), encoding="utf-8")

    download_called = threading.Event()

    def mock_download(*args, extra_args=None, progress_callback=None, **kwargs):
        download_called.set()
        _simulate_successful_download(extra_args=extra_args, progress_callback=progress_callback)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    dm = DownloadManager(sm)
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})

    assert len(dm.active_downloads) == 0
    assert not download_called.wait(timeout=0.3)

    # 1. set_max_concurrent(3)
    dm.set_max_concurrent(3)
    assert len(dm.active_downloads) == 0
    assert not download_called.wait(timeout=0.3), "set_max_concurrent before start() must not trigger downloads"

    # 2. remove_download(pending_id_1)
    res_rem = dm.remove_download(pending_id_1)
    assert res_rem is True
    assert len(dm.active_downloads) == 0
    assert not download_called.wait(timeout=0.3), "remove_download before start() must not trigger downloads"

    # 3. clear_failed_downloads()
    cleared = dm.clear_failed_downloads()
    assert cleared == 1
    assert len(dm.active_downloads) == 0
    assert not download_called.wait(timeout=0.3), "clear_failed_downloads before start() must not trigger downloads"

    # Finally, calling start() must actually start downloading the remaining pending item
    dm.start()
    assert download_called.wait(timeout=5.0), "Remaining pending item must start after dm.start()"

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(pending_id_2)
        if item and item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)
    assert dm.get_download_item(pending_id_2).status == DownloadStatus.COMPLETED


def test_batch_downloads_non_blocking_and_filtering(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    extract_called = threading.Event()
    block_extract = threading.Event()

    def mock_extract(url, *args, **kwargs):
        extract_called.set()
        block_extract.wait(timeout=5.0)
        return {"title": f"Title for {url}", "duration": 120, "uploader": "Artist"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract)

    urls = [
        "",  # Empty string skipped
        "   ",  # Whitespace skipped
        "https://www.youtube.com/playlist?list=PL_TEST_PLAYLIST",  # Pure playlist skipped
        "https://www.youtube.com/watch?v=batch_01",
        "https://www.youtube.com/watch?v=batch_01",  # Duplicate in same call skipped
        "https://www.youtube.com/watch?v=batch_02",
    ]

    t0 = time.time()
    added_ids = dm.add_batch_downloads(urls)
    elapsed = time.time() - t0

    assert elapsed < 1.0, f"add_batch_downloads took too long ({elapsed}s), must return non-blockingly"
    assert len(added_ids) == 2
    for aid in added_ids:
        it = dm.get_download_item(aid)
        assert it is not None
        assert it.title == it.url

    block_extract.set()


def test_batch_downloads_worker_concurrency_limit(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    dm.engine_gate = lambda: False  # only waiting items are looked up separately (M19)
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    current_concurrent = [0]
    max_concurrent = [0]
    lock = threading.Lock()

    def mock_extract_concurrent(url, *args, **kwargs):
        with lock:
            current_concurrent[0] += 1
            if current_concurrent[0] > max_concurrent[0]:
                max_concurrent[0] = current_concurrent[0]
        time.sleep(0.08)
        with lock:
            current_concurrent[0] -= 1
        return {"title": f"Title for {url}"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract_concurrent)

    batch_urls = [f"https://www.youtube.com/watch?v=conc_{i}" for i in range(6)]
    dm.add_batch_downloads(batch_urls)

    deadline = time.time() + 5.0
    while time.time() < deadline:
        with lock:
            if max_concurrent[0] >= 2 and current_concurrent[0] == 0:
                break
        time.sleep(0.05)

    assert max_concurrent[0] == 2, f"InfoFetcher workers must be max 2, got {max_concurrent[0]}"


def test_batch_downloads_stop_within_timeout_and_discards_queue(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    hold_extract = threading.Event()
    extract_call_count = [0]
    lock = threading.Lock()

    def mock_extract_hang(url, *args, **kwargs):
        with lock:
            extract_call_count[0] += 1
        hold_extract.wait(timeout=10.0)
        return {"title": "Slow Title"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract_hang)

    urls_50 = [f"https://www.youtube.com/watch?v=slow_{i}" for i in range(50)]
    dm.add_batch_downloads(urls_50)

    # Affirm premise: some extract_info is in progress
    wait_deadline = time.time() + 3.0
    while time.time() < wait_deadline:
        with lock:
            if extract_call_count[0] > 0:
                break
        time.sleep(0.05)
    with lock:
        assert extract_call_count[0] > 0

    t_stop_0 = time.time()
    dm.stop_all_downloads()
    stop_duration = time.time() - t_stop_0
    assert stop_duration < 3.0, f"stop_all_downloads took {stop_duration}s, must be < 3.0s"

    with lock:
        count_at_stop = extract_call_count[0]

    hold_extract.set()
    time.sleep(0.2)

    with lock:
        assert extract_call_count[0] == count_at_stop, "No new extract_info calls after stop_all_downloads"


def test_batch_downloads_removed_item_not_resurrected(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    dm.engine_gate = lambda: False  # only waiting items are looked up separately (M19)
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    unblock_extract = threading.Event()
    extract_started = threading.Event()

    def mock_extract_rem(url, *args, **kwargs):
        extract_started.set()
        unblock_extract.wait(timeout=5.0)
        return {"title": "Zombie Title"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract_rem)

    item_ids = dm.add_batch_downloads(["https://www.youtube.com/watch?v=remove_test"])
    rem_id = item_ids[0]
    assert extract_started.wait(timeout=5.0)

    dm.remove_download(rem_id)
    assert dm.get_download_item(rem_id) is None

    unblock_extract.set()
    time.sleep(0.2)
    assert dm.get_download_item(rem_id) is None, "Removed item must not be resurrected by info writeback"


def test_batch_downloads_info_fetch_preserves_custom_title(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    dm.engine_gate = lambda: False  # only waiting items are looked up separately (M19)
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    unblock_extract = threading.Event()
    extract_started = threading.Event()

    def mock_extract(url, *args, **kwargs):
        extract_started.set()
        unblock_extract.wait(timeout=5.0)
        return {
            "title": "Fetched Title From Web",
            "uploader": "Test Uploader",
            "duration": 200,
        }

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract)

    item_ids = dm.add_batch_downloads(["https://www.youtube.com/watch?v=custom_title_test"])
    target_id = item_ids[0]
    assert extract_started.wait(timeout=5.0)

    # While info fetcher is blocked, change the item title under queue_lock
    custom_title = "Custom User Renamed Title"
    with dm.queue_lock:
        it = None
        for item in dm.download_queue:
            if item.id == target_id:
                it = item
                break
        assert it is not None
        it.title = custom_title

    unblock_extract.set()

    # Wait until info fetcher writeback happens (uploader is filled)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(target_id)
        if item and item.uploader == "Test Uploader":
            break
        time.sleep(0.05)

    item = dm.get_download_item(target_id)
    assert item is not None
    assert item.uploader == "Test Uploader", "Uploader must be filled by background fetch"
    assert item.title == custom_title, "Background info writeback must not overwrite existing custom title"


def test_batch_downloads_info_fail_stem_title_fallback(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)

    def mock_extract_fail(url, *args, **kwargs):
        return None

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", mock_extract_fail)

    def mock_dl_success(url, *args, extra_args=None, progress_callback=None, **kwargs):
        _simulate_successful_download(extra_args=extra_args, progress_callback=progress_callback, filename="SongStem")
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_dl_success)

    ids = dm.add_batch_downloads(["https://www.youtube.com/watch?v=stem_test"])
    stem_id = ids[0]

    deadline = time.time() + 5.0
    while time.time() < deadline:
        it = dm.get_download_item(stem_id)
        if it and it.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    completed_item = dm.get_download_item(stem_id)
    assert completed_item is not None
    assert completed_item.status == DownloadStatus.COMPLETED
    assert completed_item.title == "SongStem"


def test_retry_download_lifecycle(monkeypatch: pytest.MonkeyPatch, app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})

    # 1. retry_download only accepts FAILED items
    pending_id = "aaaa1111222233334444555566667777"
    pending_item = DownloadItem(
        id=pending_id,
        url="https://www.youtube.com/watch?v=pending_song",
        title="Pending Song",
        output_path=str(app_root),
        status=DownloadStatus.PENDING,
    )
    with dm.queue_lock:
        dm.download_queue.append(pending_item)

    assert dm.retry_download(pending_id) is False

    # 2. Field clearing on retry
    failed_id = "bbbb1111222233334444555566667777"
    failed_item = DownloadItem(
        id=failed_id,
        url="https://www.youtube.com/watch?v=failed_song",
        title="Failed Song",
        output_path=str(app_root),
        status=DownloadStatus.FAILED,
        error_code="YT_BOT_CHECK",
        error_title="Bot Check",
        error_message="Full message",
        progress=45.0,
        speed="100KB/s",
        eta="00:10",
        saved_filepath="some/path",
        status_note="some note",
        completed_at=time.time(),
        downloaded_bytes=1000,
        total_bytes=2000,
    )
    with dm.queue_lock:
        dm.download_queue.append(failed_item)

    monkeypatch.setattr(ytdlp_wrapper, "download", lambda *args, **kwargs: 0)

    res = dm.retry_download(failed_id)
    assert res is True

    it = dm.get_download_item(failed_id)
    assert it.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING, DownloadStatus.COMPLETED)
    assert it.error_code == ""
    assert it.error_title == ""
    assert it.error_message == ""
    assert it.speed == ""
    assert it.eta == ""
    assert it.saved_filepath == ""
    assert it.status_note == ""
    assert it.completed_at is None
    assert it.downloaded_bytes == 0

    # Wait for the item retried in section 2 to finish so active_downloads is empty
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if failed_id not in dm.active_downloads:
            break
        time.sleep(0.05)

    # 3. Old worker still cleaning when retry occurs: new worker must wait until old worker deregisters
    retry_id = "dddd1111222233334444555566667777"
    retry_item = DownloadItem(
        id=retry_id,
        url="https://www.youtube.com/watch?v=retry_lifecycle_song",
        title="Retry Lifecycle Song",
        output_path=str(app_root),
        status=DownloadStatus.PENDING,
    )
    with dm.queue_lock:
        dm.download_queue.append(retry_item)

    first_download_called = threading.Event()
    cleanup_entered = threading.Event()
    unblock_cleanup = threading.Event()
    new_worker_started = threading.Event()
    unblock_new_download = threading.Event()

    import ytdlp_gui.core.download_manager as dm_module

    orig_clean_partial = dm_module.clean_task_dir_keep_partial

    def mock_clean_partial(out_path, tid):
        if tid == retry_id and first_download_called.is_set() and not cleanup_entered.is_set():
            assert first_download_called.is_set()
            cleanup_entered.set()
            unblock_cleanup.wait(timeout=5.0)
        return orig_clean_partial(out_path, tid)

    monkeypatch.setattr(dm_module, "clean_task_dir_keep_partial", mock_clean_partial)

    retry_task_dir = task_dir_for(app_root, retry_id)

    def mock_fail_then_retry(*args, extra_args=None, progress_callback=None, **kwargs):
        if not first_download_called.is_set():
            first_download_called.set()
            raise RuntimeError("Fail first time")
        else:
            task_path = None
            if extra_args:
                for idx, arg in enumerate(extra_args):
                    if arg == "--paths" and idx + 1 < len(extra_args):
                        val = extra_args[idx + 1]
                        if val.startswith("home:"):
                            task_path = Path(val[5:])
                            break
            if not task_path:
                task_path = retry_task_dir
            task_path.mkdir(parents=True, exist_ok=True)
            part_file = task_path / "test.part"
            part_file.write_bytes(b"new worker partial content")
            new_worker_started.set()
            unblock_new_download.wait(timeout=5.0)
            _simulate_successful_download(extra_args=extra_args, progress_callback=progress_callback)
            return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_fail_then_retry)

    dm._process_queue()

    assert cleanup_entered.wait(timeout=5.0), "Old worker cleanup did not start"
    assert retry_id in dm.active_downloads

    item_in_dm = dm.get_download_item(retry_id)
    assert item_in_dm is not None
    assert item_in_dm.status == DownloadStatus.FAILED, "Item must truly be written as FAILED by old worker"

    retry_ok = dm.retry_download(retry_id)
    assert retry_ok is True
    assert item_in_dm.status == DownloadStatus.PENDING

    assert not new_worker_started.wait(timeout=0.3), "New worker must not start while old worker is cleaning"

    unblock_cleanup.set()
    assert new_worker_started.wait(timeout=5.0), "New worker did not start after old worker finished cleanup"

    part_file = retry_task_dir / "test.part"
    assert part_file.exists(), ".part created when new download starts must still exist during download"

    unblock_new_download.set()

    deadline = time.time() + 5.0
    while time.time() < deadline:
        if dm.get_download_item(retry_id).status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)
    assert dm.get_download_item(retry_id).status == DownloadStatus.COMPLETED


def test_remove_during_worker_cleanup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    rem_id = "cccc1111222233334444555566667777"
    td = task_dir_for(out_dir, rem_id)

    download_called = threading.Event()
    cleanup_started = threading.Event()
    unblock_cleanup = threading.Event()

    import ytdlp_gui.core.download_manager as dm_module

    orig_clean = dm_module.clean_task_dir_keep_partial

    def mock_clean(path, tid):
        if tid == rem_id and download_called.is_set() and not cleanup_started.is_set():
            assert download_called.is_set(), "Cleanup must only block after download has been called"
            cleanup_started.set()
            unblock_cleanup.wait(timeout=5.0)
        return orig_clean(path, tid)

    monkeypatch.setattr(dm_module, "clean_task_dir_keep_partial", mock_clean)

    def mock_fail(*args, extra_args=None, **kwargs):
        download_called.set()
        task_path = None
        if extra_args:
            for idx, arg in enumerate(extra_args):
                if arg == "--paths" and idx + 1 < len(extra_args):
                    val = extra_args[idx + 1]
                    if val.startswith("home:"):
                        task_path = Path(val[5:])
                        break
        if not task_path:
            task_path = td
        task_path.mkdir(parents=True, exist_ok=True)
        (task_path / "x.part").write_bytes(b"part data")
        raise RuntimeError("Force fail")

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_fail)

    item = DownloadItem(
        id=rem_id,
        url="https://www.youtube.com/watch?v=clean_rem_test",
        title="Clean Rem Test",
        output_path=str(out_dir),
        status=DownloadStatus.PENDING,
    )
    with dm.queue_lock:
        dm.download_queue.append(item)
    dm.start()

    assert cleanup_started.wait(timeout=5.0)
    assert rem_id in dm.active_downloads
    assert td.exists(), "Task directory must exist before remove_download"
    assert (td / "x.part").exists(), "Partial file must exist before remove_download"

    dm.remove_download(rem_id)
    unblock_cleanup.set()

    deadline = time.time() + 5.0
    while time.time() < deadline:
        if rem_id not in dm.active_downloads:
            break
        time.sleep(0.05)

    assert rem_id not in dm.active_downloads
    assert not td.exists(), "Task directory must be completely removed after remove_download during cleanup"


def test_remove_download_during_partial_clean_before_deregister(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", lambda *args, **kwargs: {})
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    rem_id = "eeee9999888877776666555544443333"
    td = task_dir_for(out_dir, rem_id)

    download_called = threading.Event()
    clean_finished = threading.Event()
    unblock_after_clean = threading.Event()

    import ytdlp_gui.core.download_manager as dm_module
    orig_clean = dm_module.clean_task_dir_keep_partial

    def mock_clean(path, tid):
        res = orig_clean(path, tid)
        if tid == rem_id and download_called.is_set() and not clean_finished.is_set():
            assert download_called.is_set(), "Cleanup must only block after download has been called"
            clean_finished.set()
            unblock_after_clean.wait(timeout=5.0)
        return res

    monkeypatch.setattr(dm_module, "clean_task_dir_keep_partial", mock_clean)

    def mock_fail(*args, extra_args=None, **kwargs):
        download_called.set()
        task_path = None
        if extra_args:
            for idx, arg in enumerate(extra_args):
                if arg == "--paths" and idx + 1 < len(extra_args):
                    val = extra_args[idx + 1]
                    if val.startswith("home:"):
                        task_path = Path(val[5:])
                        break
        if not task_path:
            task_path = td
        task_path.mkdir(parents=True, exist_ok=True)
        (task_path / "x.part").write_bytes(b"part data")
        raise RuntimeError("Force fail")

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_fail)

    item = DownloadItem(
        id=rem_id,
        url="https://www.youtube.com/watch?v=clean_interrupted",
        title="Clean Interrupted",
        output_path=str(out_dir),
        status=DownloadStatus.PENDING,
    )
    with dm.queue_lock:
        dm.download_queue.append(item)
    dm.start()

    # Wait until clean_task_dir_keep_partial has finished executing and is blocked
    assert clean_finished.wait(timeout=5.0)
    assert rem_id in dm.active_downloads
    assert td.exists(), "Task directory must exist before remove_download"
    assert (td / "x.part").exists(), "Partial file must exist before remove_download"

    # Call remove_download in this window
    dm.remove_download(rem_id)

    # Unblock
    unblock_after_clean.set()

    deadline = time.time() + 5.0
    while time.time() < deadline:
        if rem_id not in dm.active_downloads:
            break
        time.sleep(0.05)

    assert rem_id not in dm.active_downloads
    assert not td.exists(), "Task directory must not exist after removal交接 during cleanup"


def test_remove_download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    dm.max_concurrent_downloads = 1
    out_dir = tmp_path / "remove_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    dl_waiting = threading.Event()
    next_started = threading.Event()

    def mock_download(url, *args, cancel_event=None, **kwargs):
        if "active_to_remove" in url:
            dl_waiting.set()
            if cancel_event:
                cancel_event.wait(timeout=5.0)
            return -1
        elif "next_in_queue" in url:
            next_started.set()
            return 0
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    id1 = dm.add_download(
        "https://www.youtube.com/watch?v=active_to_remove",
        output_path=str(out_dir),
        video_title="Active To Remove",
    )
    id2 = dm.add_download(
        "https://www.youtube.com/watch?v=next_in_queue",
        output_path=str(out_dir),
        video_title="Next In Queue",
    )

    assert dl_waiting.wait(timeout=5.0)
    assert id1 in dm.active_downloads

    # Remove active download
    removed = dm.remove_download(id1)
    assert removed is True
    assert dm.get_download_item(id1) is None

    # Next pending item must start
    assert next_started.wait(timeout=5.0), "Next pending item did not start after remove_download"

    # Removing non-existent ID returns False
    assert dm.remove_download("non_existent_id") is False

    # Removing COMPLETED item does NOT delete its output file
    completed_out = out_dir / "preserved.mp3"
    completed_out.write_bytes(b"preserved song content")
    comp_id = "dddd1111222233334444555566667777"
    comp_item = DownloadItem(
        id=comp_id,
        url="https://www.youtube.com/watch?v=comp_preserve",
        title="Completed Song",
        output_path=str(out_dir),
        saved_filepath=str(completed_out),
        status=DownloadStatus.COMPLETED,
    )
    with dm.queue_lock:
        dm.download_queue.append(comp_item)

    rem_comp = dm.remove_download(comp_id)
    assert rem_comp is True
    assert completed_out.exists(), "Completed output file must not be deleted when item is removed from queue"


def test_clear_completed_and_clear_failed_and_removal_events(tmp_path: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)

    removed_events = []
    dm.add_listener(lambda ev, dl_id: removed_events.append((ev, dl_id)))

    id_comp = "eeee1111222233334444555566667777"
    id_fail = "ffff1111222233334444555566667777"
    id_pend = "00001111222233334444555566667777"

    with dm.queue_lock:
        dm.download_queue.extend([
            DownloadItem(id=id_comp, status=DownloadStatus.COMPLETED, title="Comp"),
            DownloadItem(id=id_fail, status=DownloadStatus.FAILED, title="Fail"),
            DownloadItem(id=id_pend, status=DownloadStatus.PENDING, title="Pend"),
        ])

    cleared_comp = dm.clear_completed()
    assert cleared_comp == 1
    assert dm.get_download_item(id_comp) is None
    assert dm.get_download_item(id_fail) is not None
    assert dm.get_download_item(id_pend) is not None
    assert removed_events == [("removed", id_comp)]

    removed_events.clear()
    cleared_fail = dm.clear_failed_downloads()
    assert cleared_fail == 1
    assert dm.get_download_item(id_fail) is None
    assert dm.get_download_item(id_pend) is not None
    assert removed_events == [("removed", id_fail)]

    # remove_download must also fire removed exactly once
    removed_events.clear()
    removed_pend = dm.remove_download(id_pend)
    assert removed_pend is True
    assert dm.get_download_item(id_pend) is None
    assert removed_events == [("removed", id_pend)]


def test_set_max_concurrent(monkeypatch: pytest.MonkeyPatch):
    sm = SettingsManager()
    dm = DownloadManager(sm)

    # 1. Clamping to 1-3
    assert dm.set_max_concurrent(0) == 1
    assert sm.get("max_concurrent_downloads") == 1
    assert dm.set_max_concurrent(5) == 3
    assert sm.get("max_concurrent_downloads") == 3
    assert dm.set_max_concurrent("invalid") == 2
    assert sm.get("max_concurrent_downloads") == 2

    # 2. Concurrency increase starts pending downloads immediately
    dm.set_max_concurrent(1)
    d1_started = threading.Event()
    d2_started = threading.Event()

    def mock_dl(url, *args, cancel_event=None, **kwargs):
        if "item_c1" in url:
            d1_started.set()
            if cancel_event:
                cancel_event.wait(timeout=5.0)
            return 0
        elif "item_c2" in url:
            d2_started.set()
            if cancel_event:
                cancel_event.wait(timeout=5.0)
            return 0
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_dl)

    id1 = dm.add_download("https://www.youtube.com/watch?v=item_c1", video_title="C1")
    id2 = dm.add_download("https://www.youtube.com/watch?v=item_c2", video_title="C2")

    assert d1_started.wait(timeout=5.0)
    assert not d2_started.is_set(), "C2 must not start when concurrent limit is 1"

    # Increase to 2 -> C2 should start immediately
    dm.set_max_concurrent(2)
    assert d2_started.wait(timeout=5.0), "C2 must start immediately after max_concurrent increased"

    # 3. Lowering concurrency does not interrupt active downloads
    dm.set_max_concurrent(1)
    assert id1 in dm.active_downloads
    assert id2 in dm.active_downloads

    dm.stop_all_downloads()


def test_listeners_and_snapshot(tmp_path: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)

    lock_held_during_callbacks = []
    received_events = []

    def on_event(ev, dl_id):
        # Assert queue_lock is NOT held during listener callback
        acquired = dm.queue_lock.acquire(blocking=False)
        if acquired:
            dm.queue_lock.release()
            lock_held_during_callbacks.append(False)
        else:
            lock_held_during_callbacks.append(True)
        received_events.append((ev, dl_id))

    unsub = dm.add_listener(on_event)

    # Isolated faulty listener
    def bad_listener(ev, dl_id):
        raise RuntimeError("Faulty listener explosion")

    dm.add_listener(bad_listener)

    # 1. Trigger added
    test_id = "test_item_id_1"
    item = DownloadItem(id=test_id, url="https://www.youtube.com/watch?v=listener_test", title="Listener Test")
    with dm.queue_lock:
        dm.download_queue.append(item)
    dm._notify_listeners("added", test_id)

    assert ("added", test_id) in received_events
    assert len(lock_held_during_callbacks) > 0
    assert not any(lock_held_during_callbacks), "queue_lock must not be held during listener callback"

    # 2. Trigger updated
    dm._notify_listeners("updated", test_id)
    assert ("updated", test_id) in received_events

    # 3. Unsubscribe
    unsub()
    received_events.clear()
    dm._notify_listeners("removed", test_id)
    assert len(received_events) == 0, "Unsubscribed listener must not be called"

    # 4. Stop disables listener notifications
    dm.add_listener(on_event)
    dm._stopping = True
    dm._notify_listeners("added", "after_stop")
    assert ("added", "after_stop") not in received_events

    # 5. Snapshot is a shallow copy with format_info dict copied
    dm._stopping = False
    with dm.queue_lock:
        dm.download_queue.clear()
        dm.download_queue.append(DownloadItem(id="snap_1", title="Original", format_info={"ext": "mp3"}))

    snap = dm.get_snapshot()
    assert len(snap) == 1
    snap[0].title = "Modified In Snapshot"
    snap[0].format_info["ext"] = "wav"

    original = dm.get_download_item("snap_1")
    assert original.title == "Original"
    assert original.format_info["ext"] == "mp3"


def test_save_queue_timeout_and_race_prevention(app_root: Path, monkeypatch: pytest.MonkeyPatch):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    target_file = dm.queue_file

    first_dump_started = threading.Event()
    unblock_first_dump = threading.Event()
    dump_count = [0]
    first_writer_thread = []
    orig_dump = json.dump

    def mock_dump(obj, fp, *args, **kwargs):
        dump_count[0] += 1
        if dump_count[0] == 1:
            first_writer_thread.append(threading.current_thread())
            first_dump_started.set()
            unblock_first_dump.wait(timeout=5.0)
        return orig_dump(obj, fp, *args, **kwargs)

    import json as json_mod
    monkeypatch.setattr(json_mod, "dump", mock_dump)

    # 1. First save call with short timeout (0.2s)
    res1 = dm._write_json_with_timeout(target_file, [{"version": 1}], timeout=0.2)
    assert first_dump_started.is_set(), "First dump must have entered blocking"
    assert res1.status == "timeout"

    # 2. Second save call with newer content while first is still blocked
    res2 = dm._write_json_with_timeout(target_file, [{"version": 2}], timeout=2.0)
    assert res2.status == "success"

    # 3. Release the first dump
    unblock_first_dump.set()

    # 4. Wait for first writer thread to finish
    assert len(first_writer_thread) == 1
    first_writer_thread[0].join(timeout=5.0)
    assert not first_writer_thread[0].is_alive(), "First writer thread must terminate"

    # 5. Assert target file contains new content and no lingering *.tmp files
    content = json.loads(target_file.read_text(encoding="utf-8"))
    assert content == [{"version": 2}]
    tmp_files = list(target_file.parent.glob("*.tmp"))
    assert len(tmp_files) == 0, f"Found lingering temporary files: {tmp_files}"


def test_save_queue_write_error_logging(
    app_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    sm = SettingsManager()
    dm = DownloadManager(sm)

    def mock_dump_err(*args, **kwargs):
        raise OSError("Disk write error simulated 12345")

    import json as json_mod
    monkeypatch.setattr(json_mod, "dump", mock_dump_err)

    with caplog.at_level(logging.DEBUG):
        caplog.clear()
        dm.save_queue()

        error_logs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
        assert any("OSError" in l for l in error_logs)
        assert any("Disk write error simulated 12345" in l for l in error_logs)
        assert not any("逾時" in l for l in error_logs)


def test_stop_all_downloads_task_preservation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Existing user file in downloads directory that must remain untouched
    existing_user_song = out_dir / "ExistingSong.mp3"
    existing_user_song.write_bytes(b"existing user music")

    sm = SettingsManager()
    dm = DownloadManager(sm)

    worker_started = threading.Event()
    stop_called = threading.Event()

    def mock_dl(url, *args, extra_args=None, cancel_event=None, **kwargs):
        task_dir = None
        for idx, a in enumerate(extra_args or []):
            if a == "--paths" and idx + 1 < len(extra_args):
                task_dir = Path(extra_args[idx + 1][5:])
                break
        assert task_dir is not None
        task_dir.mkdir(parents=True, exist_ok=True)
        # Create .part, .ytdl, and non-partial .jpg, .webm
        (task_dir / "song.mp3.part").write_bytes(b"partial mp3")
        (task_dir / "song.ytdl").write_bytes(b"ytdl metadata")
        (task_dir / "thumb.jpg").write_bytes(b"thumbnail")
        (task_dir / "video.webm").write_bytes(b"video temp")

        worker_started.set()
        stop_called.wait(timeout=5.0)
        if cancel_event:
            cancel_event.wait(timeout=5.0)
        return -1

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_dl)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=interrupted_1",
        output_path=str(out_dir),
        video_title="Interrupted Song",
    )

    assert worker_started.wait(timeout=5.0)
    td = task_dir_for(out_dir, item_id)
    assert td is not None and td.exists()

    # Stop all downloads
    stop_called.set()
    dm.stop_all_downloads()

    # In memory: item is CANCELLED
    item = dm.get_download_item(item_id)
    assert item is not None
    assert item.status == DownloadStatus.CANCELLED

    # In saved queue file: status is pending, progress 0, stage preparing
    content = json.loads(dm.queue_file.read_text(encoding="utf-8"))
    saved_item = next(it for it in content if it["id"] == item_id)
    assert saved_item["status"] == "pending"
    assert saved_item["stage"] == "preparing"
    assert saved_item["progress"] == 0.0
    assert saved_item["speed"] == ""
    assert saved_item["eta"] == ""

    # Task directory exists and only contains .part and .ytdl
    assert td.exists()
    assert (td / "song.mp3.part").exists()
    assert (td / "song.ytdl").exists()
    assert not (td / "thumb.jpg").exists(), ".jpg should have been cleaned"
    assert not (td / "video.webm").exists(), ".webm should have been cleaned"

    # Existing user file remains completely intact
    assert existing_user_song.exists()
    assert existing_user_song.read_bytes() == b"existing user music"

    # Performing an operation after stop (e.g. clear_completed) keeps interrupted item as pending
    dm.clear_completed()
    content_after_clear = json.loads(dm.queue_file.read_text(encoding="utf-8"))
    saved_item2 = next(it for it in content_after_clear if it["id"] == item_id)
    assert saved_item2["status"] == "pending"
