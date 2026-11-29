# -*- coding: utf-8 -*-
"""
Tests for ytdlp_wrapper.extract_playlist_entries using mocked subprocess.
Offline tests - no real yt-dlp or network calls.
"""

import json
from unittest.mock import MagicMock

import pytest

from ytdlp_gui.core import process_tracker, ytdlp_wrapper


class DummyProcess:
    def __init__(self, returncode=0, stdout_text="", stderr_text=""):
        self.returncode = returncode
        self.stdout_text = stdout_text
        self.stderr_text = stderr_text
        self.pid = 12345

    def communicate(self, timeout=None):
        return self.stdout_text, self.stderr_text

    def poll(self):
        return self.returncode


def test_extract_playlist_entries_cmd_arguments(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    captured_cmds = []

    def fake_spawn(cmd, *args, **kwargs):
        captured_cmds.append(list(cmd))
        mock_data = {
            "_type": "playlist",
            "title": "Test Playlist",
            "entries": [
                {"id": f"vid_{i:02d}", "title": f"Song {i}", "duration": 180, "uploader": "Artist"}
                for i in range(5)
            ],
        }
        return DummyProcess(returncode=0, stdout_text=json.dumps(mock_data))

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLtest",
        max_entries=50,
    )

    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]

    assert "--flat-playlist" in cmd
    assert "--dump-single-json" in cmd
    assert "--playlist-end" in cmd
    assert cmd[cmd.index("--playlist-end") + 1] == "51"
    assert "--no-playlist" not in cmd
    assert "https://www.youtube.com/playlist?list=PLtest" in cmd
    assert res.title == "Test Playlist"
    assert len(res.entries) == 5
    assert not res.truncated
    assert res.skipped_count == 0
    assert res.error == ""


def test_extract_playlist_entries_truncated_over_50(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    def fake_spawn(cmd, *args, **kwargs):
        mock_data = {
            "_type": "playlist",
            "title": "Large Playlist",
            "entries": [
                {"id": f"vid_{i:03d}", "title": f"Song {i}", "duration": 120}
                for i in range(55)
            ],
        }
        return DummyProcess(returncode=0, stdout_text=json.dumps(mock_data))

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLlarge",
        max_entries=50,
    )

    assert res.truncated is True
    assert len(res.entries) == 50
    assert res.skipped_count == 0
    assert res.error == ""


def test_extract_playlist_entries_skips_private_and_deleted(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    def fake_spawn(cmd, *args, **kwargs):
        mock_data = {
            "_type": "playlist",
            "title": "Mixed Playlist",
            "entries": [
                {"id": "ok_1", "title": "Valid Track 1"},
                {"id": "priv_1", "title": "[Private video]"},
                {"id": "del_1", "title": "[Deleted video]"},
                {"id": "priv_2", "title": "Secret Track", "availability": "private"},
                {"id": "no_title", "title": "   "},
                {"id": "ok_2", "title": "Valid Track 2"},
            ],
        }
        return DummyProcess(returncode=0, stdout_text=json.dumps(mock_data))

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLmixed",
        max_entries=50,
    )

    assert res.skipped_count == 4
    assert len(res.entries) == 2
    assert [e["title"] for e in res.entries] == ["Valid Track 1", "Valid Track 2"]
    assert res.truncated is False


def test_extract_playlist_entries_fills_50_after_skipping(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    entries = []
    # 5 private entries first
    for i in range(5):
        entries.append({"id": f"priv_{i}", "title": "[Private video]"})
    # then 55 valid entries
    for i in range(55):
        entries.append({"id": f"valid_{i:03d}", "title": f"Valid Song {i}"})

    def fake_spawn(cmd, *args, **kwargs):
        mock_data = {
            "_type": "playlist",
            "title": "Skip and Fill Playlist",
            "entries": entries,
        }
        return DummyProcess(returncode=0, stdout_text=json.dumps(mock_data))

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLfill",
        max_entries=50,
    )

    assert res.skipped_count == 5
    assert len(res.entries) == 50
    assert res.truncated is True
    assert res.entries[0]["title"] == "Valid Song 0"
    assert res.entries[-1]["title"] == "Valid Song 49"


def test_extract_playlist_entries_failure_returns_error(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    def fake_spawn(cmd, *args, **kwargs):
        stderr = "ERROR: [youtube:tab] PLnotfound: The playlist does not exist.\n"
        return DummyProcess(returncode=1, stdout_text="", stderr_text=stderr)

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLnotfound",
        max_entries=50,
    )

    assert len(res.entries) == 0
    assert "The playlist does not exist" in res.error
    assert ytdlp_wrapper.get_last_error() != ""


def test_extract_playlist_entries_cancelled(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
):
    def fake_spawn(cmd, *args, **kwargs):
        raise process_tracker.ProcessCancelled("Operation cancelled")

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    res = original_wrapper_functions.extract_playlist_entries(
        "https://www.youtube.com/playlist?list=PLcancel",
        max_entries=50,
    )

    assert res.error == "已取消"
    assert len(res.entries) == 0


def test_format_duration_text():
    """Verify format_duration_text formats short durations to mm:ss and retains colon strings."""
    from ytdlp_gui.core.ytdlp_wrapper import format_duration_text

    # 1. 19 seconds duration_string becomes "00:19"
    assert format_duration_text({"duration_string": "19"}) == "00:19"

    # 2. duration_string with colon is preserved directly
    assert format_duration_text({"duration_string": "3:21"}) == "3:21"
    assert format_duration_text({"duration_string": "1:05:30"}) == "1:05:30"

    # 3. Neither duration nor duration_string -> "未知長度"
    assert format_duration_text({}) == "未知長度"
    assert format_duration_text(None) == "未知長度"
    assert format_duration_text({"duration": None, "duration_string": ""}) == "未知長度"

    # 4. Numeric duration fallback
    assert format_duration_text({"duration": 19}) == "00:19"
    assert format_duration_text({"duration": 201}) == "03:21"


def test_format_duration_abnormal_inputs():
    """Verify _format_duration and format_duration_text return '未知長度' on all abnormal inputs without exceptions."""
    import math
    from ytdlp_gui.core.ytdlp_wrapper import _format_duration, format_duration_text, _normalize_entry

    abnormal_values = [
        None,
        "abc",
        [],
        {},
        float("nan"),
        "nan",
        float("inf"),
        "inf",
        float("-inf"),
        "-inf",
        "1e400",
        float("1e400"),
        10 ** 1000,
        0,
        0.0,
        "0",
        -1,
        -0.5,
        "-1",
    ]

    for val in abnormal_values:
        assert _format_duration(val) == "未知長度", f"Failed for _format_duration({val!r})"
        assert format_duration_text({"duration": val}) == "未知長度", f"Failed for format_duration_text duration={val!r}"
        if isinstance(val, (str, int, float)) and not (isinstance(val, float) and math.isnan(val)):
            assert format_duration_text({"duration_string": str(val)}) == "未知長度", f"Failed for duration_string={val!r}"

    # Verify normal values
    assert _format_duration(19) == "00:19"
    assert _format_duration("19") == "00:19"
    assert _format_duration(201) == "03:21"
    assert format_duration_text({"duration": 19}) == "00:19"
    assert format_duration_text({"duration_string": "19"}) == "00:19"
    assert format_duration_text({"duration_string": "3:21"}) == "3:21"
    assert format_duration_text({"duration": float("inf"), "duration_string": "3:21"}) == "3:21"

    # _normalize_entry with duration=float('inf') still returns an item
    entry_inf = {
        "id": "12345678901",
        "title": "Infinity Duration Track",
        "duration": float("inf"),
    }
    item_inf = _normalize_entry(entry_inf)
    assert item_inf is not None
    assert item_inf["id"] == "12345678901"
    assert item_inf["title"] == "Infinity Duration Track"
    assert item_inf["duration_str"] == "未知長度"

    # _normalize_entry with duration_string='1e400'
    entry_huge = {
        "id": "12345678902",
        "title": "Huge Duration Track",
        "duration_string": "1e400",
    }
    item_huge = _normalize_entry(entry_huge)
    assert item_huge is not None
    assert item_huge["duration_str"] == "未知長度"
