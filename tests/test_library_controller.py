# -*- coding: utf-8 -*-
"""
Tests for Library Controller (Milestone M10).
Offline verification without Tk root window creation.
"""

from pathlib import Path
import threading
import time
import pytest

from ytdlp_gui.gui.library_controller import LibraryController
from ytdlp_gui.gui.library_model import ScanResult, Track


def test_controller_poll_applies_background_result():
    """Verify poll applies scan results on the main thread and returns True on changes."""
    t1 = Track(path=Path("t1.mp3"), name="Track 1", extension=".mp3", format_label="MP3", size=100, mtime=1.0)
    t2 = Track(path=Path("t2.mp3"), name="Track 2", extension=".mp3", format_label="MP3", size=200, mtime=2.0)

    # Use synchronous execution helper for testing
    def _sync_thread(fn, *args):
        fn(*args)

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=lambda f: ScanResult(tracks=[t1, t2], error=""),
        run_in_thread=_sync_thread,
    )

    assert ctrl.phase == "idle"
    assert ctrl.total == 0
    assert ctrl.matches == []

    ctrl.refresh()
    # At this point, worker ran and result is in queue
    changed = ctrl.poll()
    assert changed is True
    assert ctrl.phase == "ready"
    assert ctrl.total == 2
    assert ctrl.matches == [t2, t1]  # newest first, whatever order the scan had
    assert ctrl.visible == [t2, t1]
    assert ctrl.hidden_count == 0

    # Subsequent poll without new results returns False
    assert ctrl.poll() is False


def test_controller_discards_outdated_results():
    """Verify results from an older sequence number are discarded even if they finish later."""
    track_old = Track(path=Path("old.mp3"), name="Old A", extension=".mp3", format_label="MP3", size=100, mtime=1.0)
    track_new = Track(path=Path("new.mp3"), name="New B", extension=".mp3", format_label="MP3", size=200, mtime=2.0)

    first_started = threading.Event()
    gate_old = threading.Event()
    first_finished = threading.Event()
    call_count = [0]

    def _race_scan(f):
        call_count[0] += 1
        num = call_count[0]
        if num == 1:
            first_started.set()
            gate_old.wait(timeout=5.0)
            res = ScanResult(tracks=[track_old], error="")
            first_finished.set()
            return res
        else:
            return ScanResult(tracks=[track_new], error="")

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=_race_scan,
    )

    # 1. Trigger first scan (slow)
    ctrl.refresh()
    assert first_started.wait(2.0), "第一個掃描執行緒未在 2 秒內進入假函式"

    # 2. Trigger second scan (fast)
    ctrl.refresh()

    # 3. 兩階段驗證第一階段：放行慢掃描之前，輪詢到 poll() 套用快掃描結果並斷言內容
    start_t = time.time()
    applied_fast = False
    while time.time() - start_t < 2.0:
        if ctrl.poll():
            applied_fast = True
            break
        time.sleep(0.01)

    assert applied_fast is True, "快掃描結果未在 2 秒內套用"
    assert ctrl.total == 1
    assert ctrl.matches[0].name == "New B"

    # 4. 放行慢掃描，並確認慢執行緒已結束放入結果
    gate_old.set()
    assert first_finished.wait(2.0), "慢掃描執行緒未在 2 秒內結束"

    # 5. 兩階段驗證第二階段：放行後斷言 poll() 為 False 且內容仍是快掃描的
    assert ctrl.poll() is False
    assert ctrl.total == 1
    assert ctrl.matches[0].name == "New B"


def test_controller_exception_becomes_error_state():
    """Verify scanner exception transitions controller to error phase with message."""
    def _failing_scan(f):
        raise RuntimeError("Disk I/O error occurred")

    def _sync_thread(fn, *args):
        fn(*args)

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=_failing_scan,
        run_in_thread=_sync_thread,
    )

    ctrl.refresh()
    changed = ctrl.poll()
    assert changed is True
    assert ctrl.phase == "error"
    assert ctrl.error == "無法讀取存檔資料夾"
    assert ctrl.total == 0
    assert ctrl.matches == []


def test_controller_search_applies_to_all_not_just_first_100():
    """Verify search filter searches across all 105 files, not just the 100 visible files."""
    dummy_tracks = [
        Track(path=Path(f"{i}.mp3"), name=f"Bulk Song {i}", extension=".mp3", format_label="MP3", size=100, mtime=float(i))
        for i in range(1, 106)
    ]

    def _sync_thread(fn, *args):
        fn(*args)

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=lambda f: ScanResult(tracks=dummy_tracks, error=""),
        run_in_thread=_sync_thread,
    )

    ctrl.refresh()
    ctrl.poll()

    assert ctrl.total == 105
    assert len(ctrl.visible) == 100
    assert ctrl.hidden_count == 5

    # Song 105 is beyond visible 100
    ctrl.set_query("105")
    assert len(ctrl.matches) == 1
    assert ctrl.matches[0].name == "Bulk Song 105"
    assert len(ctrl.visible) == 1
    assert ctrl.hidden_count == 0


def test_controller_selection_persistence_and_clearing():
    """Verify selection is retained across rescans, kept during search filtering, and cleared on deletion."""
    p1 = Path("song_a.mp3")
    p2 = Path("song_b.mp3")
    t1_v1 = Track(path=p1, name="Song A", extension=".mp3", format_label="MP3", size=100, mtime=100.0)
    t2_v1 = Track(path=p2, name="Song B", extension=".mp3", format_label="MP3", size=200, mtime=200.0)

    current_tracks = [t1_v1, t2_v1]

    def _sync_thread(fn, *args):
        fn(*args)

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=lambda f: ScanResult(tracks=list(current_tracks), error=""),
        run_in_thread=_sync_thread,
    )

    ctrl.refresh()
    ctrl.poll()

    # 1. Select p1
    ctrl.select(p1)
    assert ctrl.selected is not None
    assert ctrl.selected.name == "Song A"

    # 2. Rescan with updated track instance (mtime changed)
    t1_v2 = Track(path=p1, name="Song A", extension=".mp3", format_label="MP3", size=150, mtime=999.0)
    current_tracks = [t1_v2, t2_v1]
    ctrl.refresh()
    ctrl.poll()
    assert ctrl.selected is not None
    assert ctrl.selected.path == p1
    assert ctrl.selected.mtime == 999.0  # Retained with updated Track instance

    # 3. Search that filters out selected track still retains selection
    ctrl.set_query("Song B")
    assert [t.name for t in ctrl.matches] == ["Song B"]
    assert ctrl.selected is not None
    assert ctrl.selected.path == p1  # Still selected for bottom bar operations

    # Clear query
    ctrl.set_query("")

    # 4. Rescan where selected file was deleted
    current_tracks = [t2_v1]
    ctrl.refresh()
    ctrl.poll()
    assert ctrl.selected is None  # Cleared because track no longer exists

    # 5. Selecting non-existent track is ignored
    ctrl.select(Path("non_existent.mp3"))
    assert ctrl.selected is None

    # 6. Explicit clear selection
    ctrl.select(p2)
    assert ctrl.selected is not None
    ctrl.clear_selection()
    assert ctrl.selected is None


def test_controller_change_folder_clears_old_list_and_selection():
    """Verify changing output folder immediately clears previous tracks and selection."""
    p1 = Path("dir1_song.mp3")
    t1 = Track(path=p1, name="Dir 1 Song", extension=".mp3", format_label="MP3", size=100, mtime=1.0)

    cur_folder = ["/folder/dir1"]

    def _sync_thread(fn, *args):
        fn(*args)

    ctrl = LibraryController(
        folder_provider=lambda: cur_folder[0],
        scan=lambda f: ScanResult(tracks=[t1], error=""),
        run_in_thread=_sync_thread,
    )

    ctrl.refresh()
    ctrl.poll()
    ctrl.select(p1)

    assert ctrl.total == 1
    assert ctrl.selected is not None

    # Change folder
    cur_folder[0] = "/folder/dir2"
    ctrl.refresh()

    # Changing folder clears immediately upon refresh
    assert ctrl.total == 0
    assert ctrl.matches == []
    assert ctrl.selected is None


def test_controller_shutdown():
    """Verify shutdown halts further refresh and poll always returns False without joining."""
    t1 = Track(path=Path("t1.mp3"), name="Track 1", extension=".mp3", format_label="MP3", size=100, mtime=1.0)
    scanned = [False]

    def _scan(f):
        scanned[0] = True
        return ScanResult(tracks=[t1], error="")

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=_scan,
    )

    ctrl.shutdown()
    ctrl.refresh()
    assert scanned[0] is False
    assert ctrl.poll() is False


def test_controller_shutdown_discards_subsequent_queued_results():
    """Verify worker results arriving after shutdown are ignored by poll() without mutating state."""
    t1 = Track(path=Path("t1.mp3"), name="Track 1", extension=".mp3", format_label="MP3", size=100, mtime=1.0)
    deferred_work = []

    def _defer_thread(fn, *args):
        deferred_work.append((fn, args))

    ctrl = LibraryController(
        folder_provider=lambda: "/dummy/music",
        scan=lambda f: ScanResult(tracks=[t1], error=""),
        run_in_thread=_defer_thread,
    )

    ctrl.refresh()
    assert len(deferred_work) == 1
    initial_phase = ctrl.phase
    initial_total = ctrl.total
    initial_matches = list(ctrl.matches)

    ctrl.shutdown()
    assert ctrl._is_shutdown is True

    # Execute deferred worker after shutdown so result enters queue
    fn, args = deferred_work.pop(0)
    fn(*args)

    assert ctrl.poll() is False
    assert ctrl.matches == initial_matches
    assert ctrl.total == initial_total
    assert ctrl.phase == initial_phase
