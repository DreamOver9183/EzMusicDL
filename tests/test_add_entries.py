# -*- coding: utf-8 -*-
"""
Tests for DownloadManager.add_entries (Milestone M8).
Verifies non-blocking structured track batching, field assignment, single-save,
selective info fetching, duplicate filtering, and event emission.
"""

import threading
from unittest.mock import MagicMock, patch
import pytest

from ytdlp_gui.core import ytdlp_wrapper
from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
from ytdlp_gui.core.settings_manager import SettingsManager


@pytest.fixture
def manager(tmp_path, monkeypatch):
    block_event = threading.Event()

    def _blocking_download(*args, **kwargs):
        cancel_event = kwargs.get("cancel_event")
        if cancel_event is not None:
            while not block_event.is_set() and not cancel_event.is_set():
                if cancel_event.wait(timeout=0.05):
                    break
        else:
            block_event.wait(timeout=10.0)
        return -1

    monkeypatch.setattr(ytdlp_wrapper, "download", _blocking_download)

    settings = SettingsManager()
    settings.set("output_directory", str(tmp_path / "downloads"))
    mgr = DownloadManager(settings)
    yield mgr
    block_event.set()
    mgr.stop_all_downloads()


def test_add_entries_field_writing_and_single_save(manager, monkeypatch):
    """Fields are properly written, format is applied, and save_queue is called once."""
    process_calls = []
    monkeypatch.setattr(manager, "_process_queue", lambda: process_calls.append(1))

    entries = [
        {
            "url": "https://www.youtube.com/watch?v=entry000001",
            "title": "Track One",
            "uploader": "Artist One",
            "thumbnail": "https://example.com/thumb1.jpg",
            "duration_str": "3:45",
        },
        {
            "url": "https://www.youtube.com/watch?v=entry000002",
            "title": "Track Two",
            "uploader": "Artist Two",
            "thumbnail": "https://example.com/thumb2.jpg",
            "duration_str": "4:12",
        },
    ]

    with patch.object(manager, "save_queue", wraps=manager.save_queue) as mock_save, \
         patch.object(manager.info_fetcher, "submit") as mock_fetch:

        added_ids = manager.add_entries(
            entries,
            audio_format="opus",
            embed_thumbnail=False,
        )

        assert len(added_ids) == 2
        mock_save.assert_called_once()
        # Non-empty titles must NOT be submitted to info_fetcher
        mock_fetch.assert_not_called()
        assert len(process_calls) > 0

        snapshot = manager.get_snapshot()
        item1 = next(it for it in snapshot if it.id == added_ids[0])
        assert item1.title == "Track One"
        assert item1.uploader == "Artist One"
        assert item1.thumbnail == "https://example.com/thumb1.jpg"
        assert item1.duration_str == "3:45"
        assert item1.audio_format == "opus"
        assert item1.embed_thumbnail is False
        assert item1.status == DownloadStatus.PENDING

        item2 = next(it for it in snapshot if it.id == added_ids[1])
        assert item2.title == "Track Two"
        assert item2.audio_format == "opus"
        assert item2.status == DownloadStatus.PENDING


def test_add_entries_blank_title_delegated_to_info_fetcher(manager):
    """Items with empty or missing titles use URL as title and submit to info_fetcher."""
    entries = [
        {
            "url": "https://www.youtube.com/watch?v=entry000003",
            "title": "",
            "uploader": "",
        },
        {
            "url": "https://www.youtube.com/watch?v=entry000004",
            # missing title
        },
        {
            "url": "https://www.youtube.com/watch?v=entry000005",
            "title": "Has Explicit Title",
        },
    ]

    # Items that start at once get their title from the download (M19): keep these waiting
    manager.engine_gate = lambda: False
    with patch.object(manager.info_fetcher, "submit") as mock_fetch:
        added_ids = manager.add_entries(entries)
        assert len(added_ids) == 3

        # Only the two blank-title items should be submitted
        assert mock_fetch.call_count == 2
        called_ids = [call.args[0] for call in mock_fetch.call_args_list]
        assert added_ids[0] in called_ids
        assert added_ids[1] in called_ids
        assert added_ids[2] not in called_ids

        snapshot = manager.get_snapshot()
        item0 = next(it for it in snapshot if it.id == added_ids[0])
        assert item0.title == "https://www.youtube.com/watch?v=entry000003"
        item2 = next(it for it in snapshot if it.id == added_ids[2])
        assert item2.title == "Has Explicit Title"


def test_add_entries_skips_pure_playlists_and_duplicates(manager):
    """Pure playlist URLs and duplicate URLs within the same batch are silently skipped."""
    entries = [
        {"url": "https://www.youtube.com/watch?v=valid000001", "title": "Valid 1"},
        {"url": "https://www.youtube.com/playlist?list=PL1234567890", "title": "Pure Playlist"},
        {"url": "https://www.youtube.com/watch?v=valid000001", "title": "Duplicate of 1"},
        {"url": "", "title": "Empty URL"},
        {"url": "https://www.youtube.com/watch?v=valid000002", "title": "Valid 2"},
    ]

    added_ids = manager.add_entries(entries)
    assert len(added_ids) == 2
    snapshot = manager.get_snapshot()
    titles = [it.title for it in snapshot]
    assert "Valid 1" in titles
    assert "Valid 2" in titles
    assert "Pure Playlist" not in titles


def test_add_entries_events_emitted(manager):
    """Listener receives 'added' notification for each successfully added entry."""
    events = []

    def _listener(evt, item_id):
        events.append((evt, item_id))

    manager.add_listener(_listener)

    entries = [
        {"url": "https://www.youtube.com/watch?v=evt00000001", "title": "Event 1"},
        {"url": "https://www.youtube.com/watch?v=evt00000002", "title": "Event 2"},
    ]
    added_ids = manager.add_entries(entries)

    added_events = [e for e in events if e[0] == "added"]
    assert len(added_events) == 2
    assert added_events[0] == ("added", added_ids[0])
    assert added_events[1] == ("added", added_ids[1])
