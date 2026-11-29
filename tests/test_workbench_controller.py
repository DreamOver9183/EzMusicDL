# -*- coding: utf-8 -*-
"""
Tests for WorkbenchController (Milestone M8).
Verifies input classification dispatch, radio expansion, notice formatting,
selection toggling, add_entries delegation, batch imports, error translation,
outdated result suppression, cancellation handling, and shutdown.
"""

from typing import List, Tuple
from unittest.mock import MagicMock, call
import pytest

from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult
from ytdlp_gui.gui.workbench_controller import (
    BatchImportSummary,
    WorkbenchController,
    clipboard_prompt_candidate,
    describe_batch_summary,
)
from ytdlp_gui.utils.error_translations import TranslatedError


class ManualExecutor:
    """Synchronous executor for fine-grained controller testing."""

    def __init__(self):
        self.tasks = []

    def __call__(self, fn):
        self.tasks.append(fn)

    def run_all(self):
        while self.tasks:
            task = self.tasks.pop(0)
            task()


class FakeParsers:

    def __init__(self):
        self.search_calls: List[str] = []
        self.playlist_calls: List[str] = []
        self.search_result: Tuple[List[dict], str] = ([], "")
        self.playlist_result: PlaylistResult = PlaylistResult()

    def search(self, query: str) -> Tuple[List[dict], str]:
        self.search_calls.append(query)
        return self.search_result

    def playlist(self, url: str) -> PlaylistResult:
        self.playlist_calls.append(url)
        return self.playlist_result


@pytest.fixture
def workbench():
    mock_dm = MagicMock()
    mock_sm = MagicMock()
    parsers = FakeParsers()
    executor = ManualExecutor()
    terminate_calls = []

    ctrl = WorkbenchController(
        download_manager=mock_dm,
        settings_manager=mock_sm,
        parsers=parsers,
        run_in_thread=executor,
        terminate_parse=lambda: terminate_calls.append("term"),
    )
    return ctrl, mock_dm, mock_sm, parsers, executor, terminate_calls


def test_workbench_five_classifications_dispatch_properly(workbench):
    """Verify empty, keyword, single_url, radio_url, playlist_url dispatch."""
    ctrl, _, _, parsers, executor, term_calls = workbench

    # 1. empty
    kind = ctrl.submit("   ")
    assert kind == "empty"
    assert len(executor.tasks) == 0
    assert len(term_calls) == 0

    # 2. keyword
    cand_kw = [{"id": "kw1", "title": "KW Song", "url": "https://www.youtube.com/watch?v=kw000000001"}]
    parsers.search_result = (cand_kw, "")
    kind = ctrl.submit("周杰倫 晴天")
    assert kind == "keyword"
    assert len(term_calls) == 1
    assert ctrl.phase == "loading"
    executor.run_all()
    assert parsers.search_calls[-1] == "周杰倫 晴天"
    assert ctrl.poll() is True
    assert ctrl.phase == "results"
    assert len(ctrl.candidates) == 1

    # 3. single_url
    cand_single = [{"id": "s1", "title": "Single Song", "url": "https://www.youtube.com/watch?v=s0000000001"}]
    parsers.search_result = (cand_single, "")
    kind = ctrl.submit("https://www.youtube.com/watch?v=s0000000001")
    assert kind == "single_url"
    assert len(term_calls) == 2
    executor.run_all()
    assert parsers.search_calls[-1] == "https://www.youtube.com/watch?v=s0000000001"
    ctrl.poll()
    assert ctrl.phase == "results"
    assert ctrl.can_expand_radio is False

    # 4. radio_url
    cand_radio = [{"id": "r1", "title": "Radio Song", "url": "https://www.youtube.com/watch?v=r0000000001"}]
    parsers.search_result = (cand_radio, "")
    radio_url = "https://www.youtube.com/watch?v=r0000000001&list=RDMM12345"
    kind = ctrl.submit(radio_url)
    assert kind == "radio_url"
    assert len(term_calls) == 3
    executor.run_all()
    assert parsers.search_calls[-1] == "https://www.youtube.com/watch?v=r0000000001"
    ctrl.poll()
    assert ctrl.phase == "results"
    assert ctrl.can_expand_radio is True

    # 5. playlist_url
    cand_pl = [
        {"id": "p1", "title": "PL Song 1", "url": "https://www.youtube.com/watch?v=p0000000001"},
        {"id": "p2", "title": "PL Song 2", "url": "https://www.youtube.com/watch?v=p0000000002"},
    ]
    parsers.playlist_result = PlaylistResult(title="My Playlist", entries=cand_pl)
    kind = ctrl.submit("https://www.youtube.com/playlist?list=PL123456789")
    assert kind == "playlist_url"
    assert len(term_calls) == 4
    executor.run_all()
    assert parsers.playlist_calls[-1] == "https://www.youtube.com/playlist?list=PL123456789"
    ctrl.poll()
    assert ctrl.phase == "results"
    assert len(ctrl.candidates) == 2


def test_workbench_expand_radio(workbench):
    """Expanding radio mix calls playlist on the original full URL."""
    ctrl, _, _, parsers, executor, term_calls = workbench
    radio_url = "https://www.youtube.com/watch?v=r0000000001&list=RDr0000000001"
    parsers.search_result = ([{"id": "r1", "title": "Single", "url": "https://www.youtube.com/watch?v=r0000000001"}], "")

    ctrl.submit(radio_url)
    executor.run_all()
    ctrl.poll()
    assert ctrl.can_expand_radio is True

    # Trigger expand
    expanded_entries = [
        {"id": f"rad{i}", "title": f"Radio Track {i}", "url": f"https://www.youtube.com/watch?v=rad0000000{i}"}
        for i in range(5)
    ]
    parsers.playlist_result = PlaylistResult(title="Mix", entries=expanded_entries)
    assert len(ctrl.candidates) == 1  # premise: the single-track preview is still there
    ctrl.toggle_selected(0)
    ctrl.expand_radio()

    assert ctrl.phase == "loading"
    assert ctrl.candidates == []
    assert ctrl.selected == set()
    assert ctrl.preview_index == 0
    assert ctrl.can_expand_radio is False
    assert len(term_calls) == 2  # submit then expand both terminate old
    executor.run_all()

    assert parsers.playlist_calls[-1] == radio_url
    ctrl.poll()
    assert ctrl.phase == "results"
    assert len(ctrl.candidates) == 5


def test_workbench_playlist_truncation_and_skipped_notice(workbench):
    """Notices for truncation and skipped private items are both formatted into notice string."""
    ctrl, _, _, parsers, executor, _ = workbench
    entries = [{"id": f"pl{i}", "title": f"Song {i}", "url": f"https://www.youtube.com/watch?v=pl00000000{i}"} for i in range(50)]
    parsers.playlist_result = PlaylistResult(
        title="Big List",
        entries=entries,
        truncated=True,
        skipped_count=4,
    )

    ctrl.submit("https://www.youtube.com/playlist?list=PLbig")
    executor.run_all()
    ctrl.poll()

    assert "僅顯示前 50 首" in ctrl.notice
    assert "已略過 4 個私人或已刪除的項目" in ctrl.notice


def test_workbench_selection_and_primary_label(workbench):
    """Selection state toggling, clear, and primary_label formatting."""
    ctrl, _, _, parsers, executor, _ = workbench
    entries = [
        {"id": "c1", "title": "Song 1", "url": "https://www.youtube.com/watch?v=c0000000001"},
        {"id": "c2", "title": "Song 2", "url": "https://www.youtube.com/watch?v=c0000000002"},
        {"id": "c3", "title": "Song 3", "url": "https://www.youtube.com/watch?v=c0000000003"},
    ]
    parsers.playlist_result = PlaylistResult(title="Test", entries=entries)

    ctrl.submit("https://www.youtube.com/playlist?list=PLtest")
    executor.run_all()
    ctrl.poll()

    # Initially nothing checked
    assert len(ctrl.selected) == 0
    assert ctrl.primary_label() == "加入下載佇列"

    # Toggle selection
    ctrl.toggle_selected(0)
    ctrl.toggle_selected(2)
    assert ctrl.selected == {0, 2}
    assert ctrl.primary_label() == "加入已選 2 首至佇列"

    # Toggle off
    ctrl.toggle_selected(0)
    assert ctrl.selected == {2}
    assert ctrl.primary_label() == "加入已選 1 首至佇列"

    # Clear
    ctrl.clear_selection()
    assert len(ctrl.selected) == 0
    assert ctrl.primary_label() == "加入下載佇列"


def test_workbench_add_selected_calls_download_manager_once(workbench):
    """add_selected passes items to add_entries in single call and deduplicates."""
    ctrl, mock_dm, _, parsers, executor, _ = workbench
    entries = [
        {"id": "c1", "title": "Song 1", "url": "https://www.youtube.com/watch?v=c0000000001"},
        {"id": "c2", "title": "Song 2", "url": "https://www.youtube.com/watch?v=c0000000002"},
        {"id": "c3", "title": "Song 3", "url": "https://www.youtube.com/watch?v=c0000000001"},  # duplicate URL
    ]
    parsers.playlist_result = PlaylistResult(title="Test", entries=entries)

    ctrl.submit("https://www.youtube.com/playlist?list=PLtest")
    executor.run_all()
    ctrl.poll()

    ctrl.toggle_selected(0)
    ctrl.toggle_selected(1)
    ctrl.toggle_selected(2)
    mock_dm.add_entries.return_value = ["id1", "id2"]

    added_count = ctrl.add_selected(audio_format="opus", embed_thumbnail=True)

    assert added_count == 2
    mock_dm.add_entries.assert_called_once()
    passed_entries = mock_dm.add_entries.call_args[0][0]
    # Unique URLs only: 2 items
    assert len(passed_entries) == 2
    assert ctrl.selected == set()  # Selection cleared after add


def test_workbench_batch_import_and_description(workbench):
    """Batch import only forwards valid URLs and provides Traditional Chinese summary."""
    ctrl, mock_dm, _, _, _, _ = workbench
    mock_dm.add_batch_downloads.return_value = ["a1", "a2"]

    batch_text = (
        "https://www.youtube.com/watch?v=valid000001\n"
        "https://www.youtube.com/watch?v=valid000002\n"
        "https://www.youtube.com/watch?v=valid000001\n"  # duplicate
        "not a url\n"
        "https://www.spotify.com/track/123\n"  # non-youtube
        "https://www.youtube.com/playlist?list=PL123\n"  # playlist_only
    )

    summary = ctrl.import_batch(batch_text, audio_format="m4a", embed_thumbnail=False)
    assert summary.added == 2
    assert summary.duplicate == 1
    assert summary.not_url == 1
    assert summary.non_youtube == 1
    assert summary.playlist_only == 1

    lines = describe_batch_summary(summary)
    assert any("成功加入 2 首" in l for l in lines)
    assert any("同批重複" in l for l in lines)
    assert any("非網址" in l for l in lines)
    assert any("非 YouTube" in l for l in lines)
    assert any("純播放清單網址" in l and "單獨貼上展開" in l for l in lines)

    # Empty/all invalid batch does not call add_batch_downloads
    mock_dm.add_batch_downloads.reset_mock()
    empty_summary = ctrl.import_batch("just junk text")
    mock_dm.add_batch_downloads.assert_not_called()
    assert empty_summary.added == 0


def test_workbench_error_translation_and_no_results(workbench):
    """Search errors are converted to TranslatedError with code, title, detail, suggestion."""
    ctrl, _, _, parsers, executor, _ = workbench

    # 1. Age restriction error
    parsers.search_result = ([], "Sign in to confirm your age. This video may be inappropriate for some users.")
    ctrl.submit("https://www.youtube.com/watch?v=age00000001")
    executor.run_all()
    ctrl.poll()

    assert ctrl.phase == "error"
    assert ctrl.error is not None
    assert ctrl.error.code == "YT_AGE_RESTRICTED"
    assert ctrl.error.title != ""

    # 2. No error string and no results -> NO_RESULTS
    parsers.search_result = ([], "")
    ctrl.submit("query with zero hits")
    executor.run_all()
    ctrl.poll()

    assert ctrl.phase == "error"
    assert ctrl.error is not None
    assert ctrl.error.code == "NO_RESULTS"
    assert ctrl.error.title == "找不到符合的歌曲"


def test_workbench_exception_becomes_error_state(workbench):
    """Exceptions raised in parser threads are translated to error phase."""
    ctrl, _, _, parsers, executor, _ = workbench

    def _exploding_search(q):
        raise ConnectionResetError("Remote server closed connection forcibly")

    parsers.search = _exploding_search
    ctrl.submit("query causing exception")
    executor.run_all()
    ctrl.poll()

    assert ctrl.phase == "error"
    assert ctrl.error is not None


def test_workbench_outdated_results_discarded(workbench):
    """Late finishing previous sequence result does not overwrite current result."""
    ctrl, _, _, parsers, executor, _ = workbench

    def custom_search(query: str):
        parsers.search_calls.append(query)
        if query == "query 1":
            return ([{"id": "q1", "title": "Song 1", "url": "https://www.youtube.com/watch?v=11111111111"}], "")
        if query == "query 2":
            return ([{"id": "q2", "title": "Song 2", "url": "https://www.youtube.com/watch?v=22222222222"}], "")
        return ([], "")

    parsers.search = custom_search

    # Query 1
    ctrl.submit("query 1")  # seq 1
    task1 = executor.tasks.pop(0)

    # Query 2
    ctrl.submit("query 2")  # seq 2
    task2 = executor.tasks.pop(0)

    # Run query 2 first
    task2()
    ctrl.poll()
    assert ctrl.candidates[0]["id"] == "q2"

    # Now run query 1 (outdated seq 1 discarded)
    task1()
    ctrl.poll()
    # Still q2!
    assert ctrl.candidates[0]["id"] == "q2"
    assert "query 1" in parsers.search_calls
    assert "query 2" in parsers.search_calls


def test_workbench_cancelled_error_discarded(workbench):
    """Results with error='已取消' are silently discarded."""
    ctrl, _, _, parsers, executor, _ = workbench
    parsers.search_result = ([], "已取消")

    ctrl.submit("query to cancel")
    executor.run_all()
    changed = ctrl.poll()

    assert changed is False
    assert ctrl.phase == "loading"  # Did not transition to error


def test_workbench_shutdown_inactivates_controller(workbench):
    """Shutdown ignores submits, expand_radio, and stops polling."""
    ctrl, _, _, parsers, executor, term_calls = workbench
    ctrl.shutdown()

    assert ctrl.submit("query after shutdown") == "empty"
    assert ctrl.expand_radio() is None
    assert ctrl.poll() is False
    assert len(executor.tasks) == 0


def test_clipboard_prompt_candidate_filter():
    """Verify clipboard candidate filter logic for YouTube URLs, non-YouTube, text, length, and duplicates."""
    seen = {"https://www.youtube.com/watch?v=already0001"}

    # 1. Non-YouTube URLs
    assert clipboard_prompt_candidate("https://example.com/watch?v=123", seen) is None
    assert clipboard_prompt_candidate("http://github.com/repo", seen) is None
    assert clipboard_prompt_candidate("https://bilibili.com/video/BV123", seen) is None

    # 2. General text / search queries
    assert clipboard_prompt_candidate("周杰倫 晴天", seen) is None
    assert clipboard_prompt_candidate("hello world", seen) is None
    assert clipboard_prompt_candidate("", seen) is None
    assert clipboard_prompt_candidate("   ", seen) is None
    assert clipboard_prompt_candidate(None, seen) is None

    # 3. Over 2048 chars
    long_text = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&extra=" + "a" * 2050
    assert clipboard_prompt_candidate(long_text, seen) is None

    # 4. Already seen
    assert clipboard_prompt_candidate("https://www.youtube.com/watch?v=already0001", seen) is None

    # 5. YouTube single track
    single_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert clipboard_prompt_candidate(single_url, seen) == single_url

    short_url = "https://youtu.be/dQw4w9WgXcQ"
    assert clipboard_prompt_candidate(short_url, seen) == short_url

    # 6. YouTube radio mix
    radio_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"
    assert clipboard_prompt_candidate(radio_url, seen) == radio_url

    # 7. YouTube playlist
    playlist_url = "https://www.youtube.com/playlist?list=PL1234567890abcdef"
    assert clipboard_prompt_candidate(playlist_url, seen) == playlist_url


def test_default_parsers_search_and_playlist(monkeypatch: pytest.MonkeyPatch):
    """Verify _DefaultParsers passes arguments (max_results=8, max_entries=50, timeout=30) and reads last error."""
    from ytdlp_gui.core import ytdlp_wrapper
    from ytdlp_gui.gui.workbench_controller import _DefaultParsers

    captured_search = []
    captured_playlist = []

    def fake_search(query, max_results=8, timeout=30):
        captured_search.append((query, max_results, timeout))
        if query == "empty_res":
            return []
        return [{"id": "res_1", "title": "Track 1"}]

    def fake_last_error():
        return "模擬 YouTube 搜尋失敗"

    def fake_extract_playlist(url, max_entries=50, timeout=30):
        captured_playlist.append((url, max_entries, timeout))
        return ytdlp_wrapper.PlaylistResult(title="Mock Playlist", entries=[{"id": "p_1"}])

    monkeypatch.setattr(ytdlp_wrapper, "search_youtube", fake_search)
    monkeypatch.setattr(ytdlp_wrapper, "get_last_error", fake_last_error)
    monkeypatch.setattr(ytdlp_wrapper, "extract_playlist_entries", fake_extract_playlist)

    parsers = _DefaultParsers()

    # 1. Search with results -> error is empty string
    results, err = parsers.search("周杰倫")
    assert len(results) == 1
    assert err == ""
    assert captured_search[-1] == ("周杰倫", 8, 30)

    # 2. Search with empty results -> error reads get_last_error()
    results_empty, err_empty = parsers.search("empty_res")
    assert results_empty == []
    assert err_empty == "模擬 YouTube 搜尋失敗"
    assert captured_search[-1] == ("empty_res", 8, 30)

    # 3. Playlist extraction parameters
    pl = parsers.playlist("https://www.youtube.com/playlist?list=PLtest123")
    assert pl.title == "Mock Playlist"
    assert captured_playlist[-1] == ("https://www.youtube.com/playlist?list=PLtest123", 50, 30)


def test_workbench_controller_blocked_mechanism(workbench):
    """Verify set_blocked prevents parsing, terminates active parses, and resumes on unblock."""
    ctrl, _, _, parsers, executor, term_calls = workbench

    # 1. Block while idle
    ctrl.set_blocked("系統修復中，暫停解析")
    assert ctrl.blocked is True
    assert ctrl.notice == "系統修復中，暫停解析"
    assert ctrl.poll() is True
    assert ctrl.poll() is False

    # submit is blocked
    res = ctrl.submit("周杰倫 晴天")
    assert res == "blocked"
    assert len(executor.tasks) == 0
    assert ctrl.notice == "系統修復中，暫停解析"

    # expand_radio does nothing
    ctrl.expand_radio()
    assert len(executor.tasks) == 0

    # 2. Unblock restores normal parsing
    ctrl.set_blocked(None)
    assert ctrl.blocked is False
    assert ctrl.notice == ""
    assert ctrl.poll() is True
    assert ctrl.poll() is False

    cand_kw = [{"id": "kw1", "title": "KW Song", "url": "https://www.youtube.com/watch?v=kw000000001"}]
    parsers.search_result = (cand_kw, "")
    res = ctrl.submit("周杰倫 晴天")
    assert res == "keyword"
    assert len(executor.tasks) == 1
    assert ctrl.phase == "loading"

    # 3. Block while parsing (loading) terminates parse and returns to idle
    term_count_before = len(term_calls)
    ctrl.set_blocked("引擎維護中")
    assert ctrl.blocked is True
    assert len(term_calls) == term_count_before + 1
    assert ctrl.phase == "idle"
    assert ctrl.notice == "引擎維護中"

    # Old background task completes, poll() returns True from set_blocked but ignores old result
    executor.run_all()
    assert ctrl.poll() is True
    assert ctrl.poll() is False
    assert ctrl.phase == "idle"
    assert ctrl.notice == "引擎維護中"

    # Unblock clears notice
    ctrl.set_blocked(None)
    assert ctrl.blocked is False
    assert ctrl.notice == ""
    assert ctrl.poll() is True
    assert ctrl.poll() is False


def test_set_blocked_triggers_poll_true(workbench):
    """Verify set_blocked causes next poll() to return True for UI redraw (Item 14 & 18)."""
    ctrl, _, _, _, _, _ = workbench
    assert ctrl.poll() is False
    ctrl.set_blocked("維護中")
    assert ctrl.poll() is True
    assert ctrl.poll() is False
    ctrl.set_blocked(None)
    assert ctrl.poll() is True
    assert ctrl.poll() is False
