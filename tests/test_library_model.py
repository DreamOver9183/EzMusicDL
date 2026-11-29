# -*- coding: utf-8 -*-
"""
Tests for Library Model (Milestone M10).
Offline verification without Tk root window creation.
"""

import math
import os
from pathlib import Path
import pytest

from ytdlp_gui.gui.library_model import (
    AUDIO_EXTENSIONS,
    ScanResult,
    Track,
    describe_track,
    filter_tracks,
    scan_library,
    visible_tracks,
)


def test_audio_extensions_and_casing(tmp_path: Path):
    """Verify that .mp3, .m4a, .opus files (both lowercase and uppercase) are scanned and normalized."""
    files = [
        "song1.mp3",
        "song2.MP3",
        "song3.m4a",
        "song4.M4A",
        "song5.opus",
        "song6.OPUS",
    ]
    for idx, fname in enumerate(files):
        p = tmp_path / fname
        p.write_bytes(b"DUMMY_AUDIO")
        t = 1700000000.0 + idx
        os.utime(p, (t, t))

    res = scan_library(tmp_path)
    assert res.error == ""
    assert len(res.tracks) == 6

    exts = {t.extension for t in res.tracks}
    assert exts == {".mp3", ".m4a", ".opus"}

    format_labels = {t.format_label for t in res.tracks}
    assert format_labels == {"MP3", "M4A", "OPUS"}

    for t in res.tracks:
        assert t.size == len(b"DUMMY_AUDIO")
        assert t.path.exists()
        assert t.name.startswith("song")


def test_ignore_non_audio_and_subdirectories(tmp_path: Path):
    """Verify non-audio files and all subdirectories (.ezdl-* and others) are strictly ignored."""
    # First-level files
    (tmp_path / "valid.mp3").write_bytes(b"VALID")
    (tmp_path / "text.txt").write_bytes(b"TEXT")
    (tmp_path / "cover.jpg").write_bytes(b"IMAGE")
    (tmp_path / "audio.wav").write_bytes(b"WAV")
    (tmp_path / "data.json").write_bytes(b"JSON")

    # Subdirectories
    sub_normal = tmp_path / "album"
    sub_normal.mkdir()
    (sub_normal / "nested.mp3").write_bytes(b"NESTED")

    sub_ezdl = tmp_path / ".ezdl-0000000000000000"
    sub_ezdl.mkdir()
    (sub_ezdl / "temp.mp3").write_bytes(b"TEMP")

    res = scan_library(tmp_path)
    assert res.error == ""
    assert len(res.tracks) == 1
    assert res.tracks[0].name == "valid"
    assert res.tracks[0].extension == ".mp3"


def test_sorting_order(tmp_path: Path):
    """Verify tracks are sorted by mtime descending; identical mtimes sorted by name ascending."""
    p_old = tmp_path / "old.mp3"
    p_old.write_bytes(b"OLD")
    os.utime(p_old, (1000.0, 1000.0))

    p_new = tmp_path / "new.mp3"
    p_new.write_bytes(b"NEW")
    os.utime(p_new, (3000.0, 3000.0))

    p_mid_b = tmp_path / "mid_b.mp3"
    p_mid_b.write_bytes(b"MID_B")
    os.utime(p_mid_b, (2000.0, 2000.0))

    p_mid_a = tmp_path / "mid_a.mp3"
    p_mid_a.write_bytes(b"MID_A")
    os.utime(p_mid_a, (2000.0, 2000.0))

    res = scan_library(tmp_path)
    assert res.error == ""
    names = [t.name for t in res.tracks]
    assert names == ["new", "mid_a", "mid_b", "old"]


def test_stat_failure_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify single file stat failure is gracefully skipped without aborting scan."""
    (tmp_path / "ok1.mp3").write_bytes(b"OK1")
    (tmp_path / "bad.mp3").write_bytes(b"BAD")
    (tmp_path / "ok2.mp3").write_bytes(b"OK2")

    orig_stat = os.DirEntry.stat

    def _mock_stat(self, *args, **kwargs):
        if self.name == "bad.mp3":
            raise OSError("Simulated stat failure on bad file")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(os.DirEntry, "stat", _mock_stat)

    res = scan_library(tmp_path)
    assert res.error == ""
    scanned_names = {t.name for t in res.tracks}
    assert scanned_names == {"ok1", "ok2"}
    assert "bad" not in scanned_names


def test_folder_errors_and_empty_string(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify four directory error cases and empty string return proper Traditional Chinese messages."""
    # 1. Non-existent folder
    res_missing = scan_library(tmp_path / "does_not_exist_123")
    assert res_missing.tracks == []
    assert res_missing.error == "找不到存檔資料夾"

    # 2. File instead of directory
    f_path = tmp_path / "not_a_dir.txt"
    f_path.write_bytes(b"FILE")
    res_not_dir = scan_library(f_path)
    assert res_not_dir.tracks == []
    assert res_not_dir.error == "存檔位置不是資料夾"

    # 3. PermissionError
    def _perm_err(p):
        raise PermissionError("Access is denied")

    monkeypatch.setattr(os, "scandir", _perm_err)
    res_perm = scan_library(tmp_path)
    assert res_perm.tracks == []
    assert res_perm.error == "沒有權限讀取存檔資料夾"

    # 4. Other OSError
    def _os_err(p):
        raise OSError("I/O failure")

    monkeypatch.setattr(os, "scandir", _os_err)
    res_os = scan_library(tmp_path)
    assert res_os.tracks == []
    assert res_os.error == "無法讀取存檔資料夾"

    # 5. Empty string and None
    for empty_val in ["", "   ", None, "."]:
        res_empty = scan_library(empty_val)
        assert res_empty.tracks == []
        assert res_empty.error == "找不到存檔資料夾"


def test_filter_tracks_query_terms_and_casefold():
    """Verify search filter splits by whitespace, uses casefold, matches all terms, and preserves order."""
    tracks = [
        Track(path=Path("1.mp3"), name="Taylor Swift - Love Story", extension=".mp3", format_label="MP3", size=100, mtime=1.0),
        Track(path=Path("2.mp3"), name="Taylor Swift - Blank Space", extension=".mp3", format_label="MP3", size=100, mtime=2.0),
        Track(path=Path("3.mp3"), name="Ed Sheeran - Perfect", extension=".mp3", format_label="MP3", size=100, mtime=3.0),
        Track(path=Path("4.mp3"), name="周杰倫 - 晴天", extension=".mp3", format_label="MP3", size=100, mtime=4.0),
        Track(path=Path("5.mp3"), name="周杰倫 - 稻香", extension=".mp3", format_label="MP3", size=100, mtime=5.0),
    ]

    # Empty query returns full list unchanged
    assert filter_tracks(tracks, "") == tracks
    assert filter_tracks(tracks, "   ") == tracks
    assert filter_tracks(tracks, None) == tracks

    # Single term casefold
    r_swift = filter_tracks(tracks, "swift")
    assert [t.name for t in r_swift] == [
        "Taylor Swift - Love Story",
        "Taylor Swift - Blank Space",
    ]

    # Multi-term space-separated (order of query words does not matter)
    r_multi = filter_tracks(tracks, "STORY taylor")
    assert [t.name for t in r_multi] == ["Taylor Swift - Love Story"]

    # Chinese query terms
    r_jay = filter_tracks(tracks, "周杰倫 晴")
    assert [t.name for t in r_jay] == ["周杰倫 - 晴天"]

    # No match
    r_none = filter_tracks(tracks, "周杰倫 Perfect")
    assert r_none == []


def test_visible_tracks_limit():
    """Verify visible_tracks clamps up to limit and computes hidden_count accurately."""
    dummy_tracks = [
        Track(path=Path(f"{i}.mp3"), name=f"Track {i}", extension=".mp3", format_label="MP3", size=100, mtime=float(i))
        for i in range(105)
    ]

    vis_100, hidden_5 = visible_tracks(dummy_tracks, limit=100)
    assert len(vis_100) == 100
    assert hidden_5 == 5
    assert vis_100[0].name == "Track 0"
    assert vis_100[-1].name == "Track 99"

    vis_50, hidden_55 = visible_tracks(dummy_tracks, limit=50)
    assert len(vis_50) == 50
    assert hidden_55 == 55

    vis_200, hidden_0 = visible_tracks(dummy_tracks, limit=200)
    assert len(vis_200) == 105
    assert hidden_0 == 0

    vis_0, hidden_all = visible_tracks(dummy_tracks, limit=0)
    assert len(vis_0) == 0
    assert hidden_all == 105


def test_describe_track_normal_and_abnormal_timestamp():
    """Verify describe_track formatting and robust fallback on timestamp overflow/errors."""
    # 1. Normal track
    t_normal = Track(
        path=Path("normal.mp3"),
        name="normal",
        extension=".mp3",
        format_label="MP3",
        size=1048576,  # 1 MB
        mtime=1700000000.0,
    )
    desc_normal = describe_track(t_normal)
    assert "1.0 MB" in desc_normal
    assert " · " in desc_normal
    assert "2023" in desc_normal

    # 2. Timestamp overflow (year > 9999 or float overflow)
    t_overflow = Track(
        path=Path("overflow.mp3"),
        name="overflow",
        extension=".mp3",
        format_label="MP3",
        size=2097152,  # 2 MB
        mtime=1e20,
    )
    desc_ov = describe_track(t_overflow)
    assert desc_ov == "2.0 MB"  # Displays size only, no exception

    # 3. NaN or Inf timestamp
    t_nan = Track(
        path=Path("nan.mp3"),
        name="nan",
        extension=".mp3",
        format_label="MP3",
        size=512,
        mtime=float("nan"),
    )
    desc_nan = describe_track(t_nan)
    assert desc_nan == "512.0 B"
