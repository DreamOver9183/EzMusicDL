# -*- coding: utf-8 -*-
"""
Tests for maintenance pause mechanism across core modules (Milestone M11a).
Verifies that maintenance pause properly reverts downloading items to pending,
preserves partial downloads, suppresses worker spawning, resumes cleanly without duplicate workers,
ignores late errors/progress, coordinates with InfoFetcher, and respects ProcessTracker lifecycle.
"""

import json
from pathlib import Path
import threading
import time
from typing import Any, Dict, List, Optional
import uuid
import pytest

from ytdlp_gui.core import process_tracker, task_files, ytdlp_wrapper
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.process_tracker import ProcessCancelled, ProcessTracker
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.task_files import create_task_dir


def wait_until(condition_fn, timeout: float = 3.0, interval: float = 0.02) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition_fn():
            return True
        time.sleep(interval)
    return bool(condition_fn())


# ---------------------------------------------------------------------------
# 1. ProcessTracker Maintenance Lifecycle
# ---------------------------------------------------------------------------
def test_process_tracker_maintenance_lifecycle():
    """Verify begin_maintenance rejects spawn, end_maintenance restores it, and shutdown cannot be revived."""
    tracker = ProcessTracker()

    # 1. begin_maintenance rejects spawn
    tracker.begin_maintenance()
    assert tracker.in_maintenance is True
    with pytest.raises(ProcessCancelled):
        tracker.spawn(["dummy"], group="test")

    # 2. end_maintenance restores spawn capability
    tracker.end_maintenance()
    assert tracker.in_maintenance is False

    # 3. shutdown cannot be revived by end_maintenance
    tracker.shutdown()
    assert tracker.shutting_down is True
    with pytest.raises(ProcessCancelled):
        tracker.spawn(["dummy"], group="test")

    tracker.end_maintenance()
    assert tracker.in_maintenance is False
    # Still shutting down, spawn still raises ProcessCancelled
    with pytest.raises(ProcessCancelled):
        tracker.spawn(["dummy"], group="test")


# ---------------------------------------------------------------------------
# 2. Pause Reverts DOWNLOADING to PENDING and Persists
# ---------------------------------------------------------------------------
def test_pause_reverts_downloading_to_pending_and_persists(tmp_path: Path):
    """Verify pause_for_maintenance reverts active downloads to pending, clears speed/eta, and saves."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    id1 = uuid.uuid4().hex
    id2 = uuid.uuid4().hex
    id3 = uuid.uuid4().hex
    item1 = DownloadItem(id=id1, url="https://youtube.com/watch?v=item0000001", status=DownloadStatus.DOWNLOADING, speed="1.2 MB/s", eta="00:30", output_path=out_dir)
    item2 = DownloadItem(id=id2, url="https://youtube.com/watch?v=item0000002", status=DownloadStatus.DOWNLOADING, speed="500 KB/s", eta="01:10", output_path=out_dir)
    item3 = DownloadItem(id=id3, url="https://youtube.com/watch?v=item0000003", status=DownloadStatus.PENDING, output_path=out_dir)

    with dm.queue_lock:
        dm.download_queue = [item1, item2, item3]

    paused_count = dm.pause_for_maintenance()
    assert paused_count == 2
    assert dm.paused_for_maintenance is True

    # In-memory status check
    assert item1.status == DownloadStatus.PENDING
    assert item1.stage == "preparing"
    assert item1.speed == ""
    assert item1.eta == ""
    assert item2.status == DownloadStatus.PENDING
    assert item3.status == DownloadStatus.PENDING

    # Disk persistence check
    assert dm.queue_file.exists()
    saved_data = json.loads(dm.queue_file.read_text(encoding="utf-8"))
    statuses = {d["id"]: d["status"] for d in saved_data}
    assert statuses[id1] == "pending"
    assert statuses[id2] == "pending"
    assert statuses[id3] == "pending"

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 3. Worker Cleanup Keeps PENDING and Retains .part Files
# ---------------------------------------------------------------------------
def test_worker_cleanup_keeps_pending_and_part_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify that worker finishing during maintenance stays pending and preserves .part files."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=w0000000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    worker_started = threading.Event()
    allow_worker_finish = threading.Event()

    def fake_download(*args, **kwargs):
        # Create a .part file in task directory to simulate partial download
        td = create_task_dir(out_dir, item_id)
        (td / "song.mp3.part").write_bytes(b"partial-audio-content")
        (td / "song.mp3.ytdl").write_bytes(b"partial-ytdl-content")
        worker_started.set()
        allow_worker_finish.wait(timeout=3.0)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    dm.start()
    assert worker_started.wait(timeout=2.0)

    # Pause while worker is blocked inside download
    dm.pause_for_maintenance()
    assert item.status == DownloadStatus.PENDING

    # Release worker so it exits download and enters finally block
    allow_worker_finish.set()
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    # Worker cleanup MUST leave item as PENDING (not completed, failed, or cancelled)
    assert item.status == DownloadStatus.PENDING
    assert item.stage == "preparing"

    # .part and .ytdl files MUST be preserved in task dir
    td = task_files.task_dir_for(out_dir, item_id)
    assert td.exists()
    assert (td / "song.mp3.part").exists()
    assert (td / "song.mp3.ytdl").exists()

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 4. Spawning Suppressed During Pause
# ---------------------------------------------------------------------------
def test_pause_prevents_workers_from_starting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify start, add, retry, and concurrent adjustments never spawn workers during pause."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    worker_calls = []
    monkeypatch.setattr(dm, "_download_worker", lambda item_id: worker_calls.append(item_id))
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=f0000000001", status=DownloadStatus.FAILED, output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    dm.pause_for_maintenance()

    # None of these should spawn workers
    dm.start()
    dm.add_download("https://youtube.com/watch?v=new000000001")
    dm.retry_download(item_id)
    dm.set_max_concurrent(3)

    assert len(dm.active_downloads) == 0
    assert len(worker_calls) == 0

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 5. Clean Resume Without Duplicate Workers
# ---------------------------------------------------------------------------
def test_resume_restarts_queue_and_no_duplicate_workers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify resume_after_maintenance starts pending downloads without duplicate workers for same id."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    worker_started = threading.Event()
    allow_finish = threading.Event()
    worker_spawn_count = 0

    def fake_download(*args, **kwargs):
        nonlocal worker_spawn_count
        worker_spawn_count += 1
        worker_started.set()
        allow_finish.wait(timeout=3.0)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=s0000000001", status=DownloadStatus.PENDING, output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    dm.pause_for_maintenance()
    dm.start()
    assert len(dm.active_downloads) == 0

    # Resume triggers worker start
    dm.resume_after_maintenance()
    assert worker_started.wait(timeout=2.0)
    assert len(dm.active_downloads) == 1
    assert item_id in dm.active_downloads
    assert worker_spawn_count == 1

    # Calling resume or start again should not duplicate worker
    dm.resume_after_maintenance()
    dm.start()
    assert worker_spawn_count == 1
    assert len(dm.active_downloads) == 1

    allow_finish.set()
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 6. Resume Earlier Than Old Worker Finish
# ---------------------------------------------------------------------------
def test_resume_earlier_than_worker_finish(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """When resume is called while old worker is still unwinding, old worker unregister triggers restart."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    first_worker_running = threading.Event()
    allow_first_finish = threading.Event()
    second_worker_started = threading.Event()
    allow_second_finish = threading.Event()
    call_count = 0

    def fake_download(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            first_worker_running.set()
            allow_first_finish.wait(timeout=3.0)
            return 1
        else:
            second_worker_started.set()
            allow_second_finish.wait(timeout=3.0)
            return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=ov000000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    dm.start()
    assert first_worker_running.wait(timeout=2.0)

    # Pause reverts to PENDING
    dm.pause_for_maintenance()
    assert item.status == DownloadStatus.PENDING

    # Resume occurs BEFORE old worker finishes!
    dm.resume_after_maintenance()
    assert dm.paused_for_maintenance is False

    # Old worker is still active, so call_count is still 1
    assert call_count == 1

    # Now let old worker finish and unregister
    allow_first_finish.set()

    # Second worker should be automatically started by old worker finally
    assert second_worker_started.wait(timeout=3.0)
    assert call_count == 2
    assert item_id in dm.active_downloads

    allow_second_finish.set()
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 7. Interleaved Completion Does Not Mark Completed
# ---------------------------------------------------------------------------
def test_interleaved_completion_does_not_mark_completed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """If download finishes right as pause occurs, item must not be marked completed."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    reached_completion_gate = threading.Event()
    allow_complete_proceed = threading.Event()
    item_id = uuid.uuid4().hex

    def fake_download(*args, **kwargs):
        # Create output file
        td = create_task_dir(out_dir, item_id)
        (td / "song.mp3").write_bytes(b"audio-data")
        reached_completion_gate.set()
        allow_complete_proceed.wait(timeout=3.0)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=g0000000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    dm.start()
    assert reached_completion_gate.wait(timeout=2.0)

    # Interleave pause right before completion
    dm.pause_for_maintenance()

    # Unblock worker
    allow_complete_proceed.set()
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    # Must NOT be completed!
    assert item.status == DownloadStatus.PENDING

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


# ---------------------------------------------------------------------------
# 8. Late Progress and Error Lines Ignored for Non-Downloading Items
# ---------------------------------------------------------------------------
def test_late_progress_and_error_ignored_for_pending_items():
    """Progress or error callbacks arriving late for items in PENDING do not change status."""
    sm = SettingsManager()
    dm = DownloadManager(sm)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, status=DownloadStatus.PENDING, stage="preparing", progress=0.0)
    with dm.queue_lock:
        dm.download_queue = [item]

    # Late progress payload
    dm._on_subprocess_progress({"percent": 75.0, "stage": "downloading", "speed": "1 MB/s"}, item_id)
    assert item.status == DownloadStatus.PENDING
    assert item.progress == 0.0
    assert item.speed == ""

    # Late error payload
    dm._on_subprocess_progress({"error": "Late fatal error occurred"}, item_id)
    assert item.status == DownloadStatus.PENDING
    assert item.error_code == ""
    assert item.error_message == ""


# ---------------------------------------------------------------------------
# 9. Resume While Stopping Does Not Start
# ---------------------------------------------------------------------------
def test_resume_while_stopping_does_not_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Calling resume_after_maintenance when manager is stopping does not start any worker."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    worker_calls = []
    monkeypatch.setattr(dm, "_download_worker", lambda item_id: worker_calls.append(item_id))

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, status=DownloadStatus.PENDING, output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]
        dm._stopping = True

    dm.resume_after_maintenance()
    assert len(dm.active_downloads) == 0
    assert len(worker_calls) == 0


# ---------------------------------------------------------------------------
# 10. InfoFetcher Coordinates with Maintenance Pause
# ---------------------------------------------------------------------------
def test_info_fetcher_pauses_and_resumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """InfoFetcher pauses during maintenance, doesn't busy-loop, and fetches after resume."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    fetch_called = threading.Event()
    extracted_urls = []

    def fake_extract_info(url, extra_args=None):
        extracted_urls.append(url)
        fetch_called.set()
        return {"title": "Fetched Title", "uploader": "Artist"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", fake_extract_info)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=inf00000001", title="https://youtube.com/watch?v=inf00000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    # Pause download manager before submitting
    dm.pause_for_maintenance()

    dm.info_fetcher.submit(item_id)
    time.sleep(0.3)

    # Should NOT have extracted during pause
    assert len(extracted_urls) == 0

    # Resume allows fetch to proceed
    dm.resume_after_maintenance()
    assert fetch_called.wait(timeout=2.0)
    assert len(extracted_urls) == 1
    assert wait_until(lambda: item.title == "Fetched Title", timeout=2.0)

    dm.info_fetcher.shutdown()
    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


def test_info_fetcher_in_flight_extract_paused_and_retried_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When extract_info is in-flight when pause_for_maintenance occurs, its result is discarded,
    and after resume_after_maintenance it is refetched and updates the item title."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    in_extract = threading.Event()
    allow_extract = threading.Event()
    call_count = 0
    lock = threading.Lock()

    def fake_extract_info(url, extra_args=None):
        nonlocal call_count
        with lock:
            call_count += 1
            current = call_count

        if current == 1:
            in_extract.set()
            assert allow_extract.wait(timeout=2.0), "Timed out waiting to allow first extract"
            return {"title": "Interrupted Title", "uploader": "Artist"}
        else:
            return {"title": "Resumed Title", "uploader": "Artist"}

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", fake_extract_info)

    item_id = uuid.uuid4().hex
    initial_title = "https://youtube.com/watch?v=mid_fetch_001"
    item = DownloadItem(
        id=item_id,
        url=initial_title,
        title=initial_title,
        output_path=out_dir,
    )
    with dm.queue_lock:
        dm.download_queue = [item]

    try:
        dm.info_fetcher.submit(item_id)
        assert in_extract.wait(timeout=2.0), "Timed out waiting for extract_info to start"

        # Call pause while extract_info is executing
        dm.pause_for_maintenance()

        # Let the in-flight extract finish
        allow_extract.set()

        # Give info_fetcher thread time to handle interrupted result
        time.sleep(0.3)

        # Discarded: title must NOT be "Interrupted Title"
        assert item.title != "Interrupted Title"
        assert item.title == initial_title

        # Resume maintenance
        dm.resume_after_maintenance()

        # Wait for refetch to complete and set "Resumed Title"
        assert wait_until(lambda: item.title == "Resumed Title", timeout=3.0)
        assert item.title == "Resumed Title"
    finally:
        dm.stop_all_downloads()


# ---------------------------------------------------------------------------
# 11. Additional Bounded Cleanup and Error Flow Tests (Fix-1 Item 18)
# ---------------------------------------------------------------------------
def test_item_removed_during_pause_unregisters_and_fully_deletes_task_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When an item is removed from queue during maintenance pause, the unwinding worker
    unregisters in bounded time and fully deletes the task directory."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    worker_started = threading.Event()
    allow_finish = threading.Event()

    def fake_download(*args, **kwargs):
        worker_started.set()
        allow_finish.wait(timeout=3.0)
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=rem00000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    # Pre-create task dir and some partial files
    td = task_files.create_task_dir(out_dir, item_id)
    (td / "song.mp3.part").write_bytes(b"partial-data")
    assert td.exists()

    dm.start()
    assert worker_started.wait(timeout=2.0)
    assert item_id in dm.active_downloads

    # Pause maintenance
    dm.pause_for_maintenance()
    assert dm.paused_for_maintenance is True

    # Remove item while paused
    dm.remove_download(item_id)
    with dm.queue_lock:
        assert item_id not in [i.id for i in dm.download_queue]

    # Allow worker to finish unwinding
    allow_finish.set()

    # Worker must unregister in bounded time
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    # Task directory must be completely removed (not kept!)
    assert not td.exists()

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0


def test_pause_during_worker_cleanup_unregisters_without_infinite_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When download finishes and pause occurs during worker cleanup, worker unregisters
    without infinite busy loop, cleanup calls are bounded, and status remains COMPLETED."""
    from ytdlp_gui.core import download_manager as dm_mod

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    in_cleanup = threading.Event()
    release_cleanup = threading.Event()

    remove_calls: List[str] = []
    clean_calls: List[str] = []

    orig_remove = dm_mod.remove_task_dir
    orig_clean = dm_mod.clean_task_dir_keep_partial

    def mock_remove(path, item_id):
        remove_calls.append(item_id)
        if len(remove_calls) == 1:
            in_cleanup.set()
            release_cleanup.wait(timeout=3.0)
        return orig_remove(path, item_id)

    def mock_clean(path, item_id):
        clean_calls.append(item_id)
        return orig_clean(path, item_id)

    monkeypatch.setattr(dm_mod, "remove_task_dir", mock_remove)
    monkeypatch.setattr(dm_mod, "clean_task_dir_keep_partial", mock_clean)

    item_id = uuid.uuid4().hex

    def fake_download(*args, **kwargs):
        # Create output file in task dir
        td = task_files.create_task_dir(out_dir, item_id)
        (td / "song.mp3").write_bytes(b"downloaded")
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", fake_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=cln00000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    try:
        dm.start()
        assert in_cleanup.wait(timeout=2.0), "Timed out waiting for remove_task_dir to be entered"

        # Assert premise: item.status == COMPLETED and item_id still in active_downloads
        assert item.status == DownloadStatus.COMPLETED
        with dm.queue_lock:
            assert item_id in dm.active_downloads

        initial_clean_count = len(clean_calls)

        # Trigger maintenance pause while worker is held in remove_task_dir
        dm.pause_for_maintenance()

        # Release cleanup to allow worker to proceed
        release_cleanup.set()

        # Worker must unregister in bounded time
        assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

        # Assertions
        assert 1 <= len(remove_calls) <= 2
        clean_after_pause = len(clean_calls) - initial_clean_count
        assert clean_after_pause == 0
        assert item.status == DownloadStatus.COMPLETED
    finally:
        dm.stop_all_downloads()
        assert len(dm.active_downloads) == 0


def test_download_exception_with_error_progress_invokes_error_handler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """When ytdlp_wrapper.download sends {"error": ...} progress and raises an exception
    without pause, the worker must run error handling and invoke error_handler."""
    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = str(tmp_path / "downloads")
    sm.set("output_directory", out_dir)

    error_handler_calls: List[Any] = []

    class MockErrorHandler:
        def handle_download_error(self, error, url, show_user=True):
            error_handler_calls.append((error, url, show_user))

    monkeypatch.setattr(dm, "error_handler", MockErrorHandler())

    def failing_download(*args, **kwargs):
        # Emits error progress which sets item.status = DownloadStatus.FAILED
        cb = kwargs.get("progress_callback")
        if cb:
            cb({"error": "Sign in to confirm you are not a bot", "stage": "error"})
        raise RuntimeError("Process exited with code 1")

    monkeypatch.setattr(ytdlp_wrapper, "download", failing_download)
    monkeypatch.setattr(dm, "_get_video_info", lambda it: None)

    item_id = uuid.uuid4().hex
    item = DownloadItem(id=item_id, url="https://youtube.com/watch?v=err00000001", output_path=out_dir)
    with dm.queue_lock:
        dm.download_queue = [item]

    dm.start()

    # Wait for worker to finish
    assert wait_until(lambda: item_id not in dm.active_downloads, timeout=3.0)

    # error_handler must have been called exactly once
    assert len(error_handler_calls) == 1
    err, url, show_user = error_handler_calls[0]
    assert "Process exited with code 1" in str(err)
    assert url == item.url
    assert show_user is True

    dm.stop_all_downloads()
    assert len(dm.active_downloads) == 0
