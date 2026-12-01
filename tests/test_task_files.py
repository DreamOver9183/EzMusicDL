# -*- coding: utf-8 -*-
"""
Tests for task_files module and DownloadManager task directory lifecycle rules.
Offline tests - no real yt-dlp or network calls.
"""

import hashlib
import json
import os
from pathlib import Path
import platform
import time

import pytest

from ytdlp_gui.core import ytdlp_wrapper
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.task_files import (
    clean_task_dir_keep_partial,
    create_task_dir,
    move_to_output,
    remove_task_dir,
    task_dir_for,
)


def test_task_dir_for_invalid_and_malicious_ids(tmp_path: Path):
    assert task_dir_for(tmp_path, "..") is None
    assert task_dir_for(tmp_path, "") is None
    assert task_dir_for(tmp_path, None) is None
    assert task_dir_for(tmp_path, "too_short") is None
    assert task_dir_for(tmp_path, "1111/2222/3333/4444") is None
    assert task_dir_for(tmp_path, "1111\\2222\\3333\\4444") is None
    assert task_dir_for(tmp_path, "../../../etc/passwd") is None
    assert task_dir_for(tmp_path, "1234567890abcdefghijklmnopqrstuvwxyz") is None  # non-hex
    assert task_dir_for("", "1111222233334444") is None
    assert task_dir_for(None, "1111222233334444") is None

    # Valid UUID
    valid_uuid = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
    res = task_dir_for(tmp_path, valid_uuid)
    assert res is not None
    assert res.name == ".ezdl-a1b2c3d4e5f67890"
    assert res.parent == tmp_path


def test_create_task_dir_invalid_raises_value_error(tmp_path: Path):
    with pytest.raises(ValueError):
        create_task_dir(tmp_path, "invalid_id")
    with pytest.raises(ValueError):
        create_task_dir("", "1111222233334444")


def test_create_and_remove_task_dir(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "11112222333344445555666677778888"
    td = create_task_dir(out_dir, task_id)
    assert td.exists()
    assert td.is_dir()

    # Create dummy files and subdirs inside
    (td / "sub").mkdir()
    (td / "sub" / "file.txt").write_text("hello")
    (td / "song.mp3").write_bytes(b"data")

    remove_task_dir(out_dir, task_id)
    assert not td.exists()


def test_clean_task_dir_keep_partial_rules(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "aaaabbbbccccddddeeeeffff00001111"
    td = create_task_dir(out_dir, task_id)

    # Partial files to keep
    p1 = td / "song.mp3.part"
    p1.write_bytes(b"part data")
    p2 = td / "song.part-Frag3"
    p2.write_bytes(b"frag data")
    p3 = td / "song.ytdl"
    p3.write_bytes(b"ytdl data")
    p4 = td / "song.YTDL-Frag1"
    p4.write_bytes(b"ytdl frag data")

    # Non-partial files to delete
    d1 = td / "thumb.jpg"
    d1.write_bytes(b"thumb data")
    d2 = td / "song.mp3"
    d2.write_bytes(b"completed mp3")
    sub = td / "subfolder"
    sub.mkdir()
    d3 = sub / "temp.wav"
    d3.write_bytes(b"wav")

    clean_task_dir_keep_partial(out_dir, task_id)

    assert td.exists()
    assert p1.exists()
    assert p2.exists()
    assert p3.exists()
    assert p4.exists()

    assert not d1.exists()
    assert not d2.exists()
    assert not d3.exists()
    assert not sub.exists(), "Empty subfolder must be removed"


def test_clean_task_dir_removes_whole_dir_if_empty(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "22223333444455556666777788889999"
    td = create_task_dir(out_dir, task_id)
    (td / "temp.txt").write_text("only non-partial")

    clean_task_dir_keep_partial(out_dir, task_id)
    assert not td.exists(), "Task dir must be removed if it became completely empty"


def _create_junction(target: Path, link: Path, canary_name: str = "canary.txt", canary_content: str = "CANARY DO NOT DELETE"):
    assert not os.path.lexists(link), f"Junction link path already exists: {link}"
    created = False
    is_windows = platform.system() == "Windows"
    win_err = None
    if is_windows:
        try:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
            created = True
        except Exception as e:
            win_err = e
    if not created:
        try:
            os.symlink(str(target), str(link), target_is_directory=True)
            created = True
        except OSError:
            pass

    if not created:
        if is_windows:
            pytest.fail(f"Failed to create junction on Windows (target={target}, link={link}): {win_err}")
        else:
            pytest.skip("Junction/symlink creation unsupported in this environment")

    link_canary = link / canary_name
    canary_ok = False
    try:
        if link_canary.exists() and link_canary.read_text(encoding="utf-8") == canary_content:
            canary_ok = True
    except OSError:
        canary_ok = False

    if not canary_ok:
        if is_windows:
            pytest.fail(f"Junction link cannot read target canary on Windows: {link_canary}")
        else:
            pytest.skip("Junction link cannot read target canary")


def test_junction_safety_remove_task_dir_top_level(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "11112222333344445555666677778888"
    td = create_task_dir(out_dir, task_id)

    external_dir = tmp_path / "external_target_1"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 1 INTACT", encoding="utf-8")

    junction_path = td / "junc_top"
    _create_junction(external_dir, junction_path, canary_content="CANARY 1 INTACT")

    assert (junction_path / "canary.txt").read_text(encoding="utf-8") == "CANARY 1 INTACT"

    remove_task_dir(out_dir, task_id)

    assert not td.exists(), "Task dir should be removed"
    assert external_dir.exists(), "External target dir must not be deleted"
    assert canary.exists(), "Canary must not be deleted"
    assert canary.read_text(encoding="utf-8") == "CANARY 1 INTACT"


def test_junction_safety_remove_task_dir_subdir(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "22223333444455556666777788889999"
    td = create_task_dir(out_dir, task_id)
    subdir = td / "nested" / "inner"
    subdir.mkdir(parents=True, exist_ok=True)

    external_dir = tmp_path / "external_target_2"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 2 INTACT", encoding="utf-8")

    junction_path = subdir / "junc_sub"
    _create_junction(external_dir, junction_path, canary_content="CANARY 2 INTACT")

    assert (junction_path / "canary.txt").read_text(encoding="utf-8") == "CANARY 2 INTACT"

    remove_task_dir(out_dir, task_id)

    assert not td.exists(), "Task dir should be removed"
    assert external_dir.exists(), "External target dir must not be deleted"
    assert canary.exists(), "Canary must not be deleted"
    assert canary.read_text(encoding="utf-8") == "CANARY 2 INTACT"


def test_junction_safety_clean_keep_partial_external_files(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    task_id = "33334444555566667777888899990000"
    td = create_task_dir(out_dir, task_id)

    (td / "dummy.txt").write_text("dummy")
    (td / "local.part").write_bytes(b"local partial")

    external_dir = tmp_path / "external_target_3"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 3 INTACT", encoding="utf-8")
    ext_mp3 = external_dir / "x.mp3"
    ext_mp3.write_bytes(b"external mp3 data")
    ext_part = external_dir / "y.part"
    ext_part.write_bytes(b"external part data")

    junction_path = td / "junc_partial"
    _create_junction(external_dir, junction_path, canary_content="CANARY 3 INTACT")

    assert (junction_path / "canary.txt").read_text(encoding="utf-8") == "CANARY 3 INTACT"
    assert (junction_path / "x.mp3").read_bytes() == b"external mp3 data"
    assert (junction_path / "y.part").read_bytes() == b"external part data"

    clean_task_dir_keep_partial(out_dir, task_id)

    assert td.exists(), "Task dir should still exist because local.part is kept"
    assert (td / "local.part").exists()
    assert not (td / "dummy.txt").exists()

    assert external_dir.exists(), "External dir must not be deleted"
    assert canary.exists() and canary.read_text(encoding="utf-8") == "CANARY 3 INTACT"
    assert ext_mp3.exists() and ext_mp3.read_bytes() == b"external mp3 data"
    assert ext_part.exists() and ext_part.read_bytes() == b"external part data"


def test_junction_safety_task_dir_itself_is_junction_clean_keep_partial(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    external_dir = tmp_path / "external_target_4a"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 4A INTACT", encoding="utf-8")
    ext_mp3 = external_dir / "target.mp3"
    ext_mp3.write_bytes(b"target mp3")

    task_id_a = "44445555666677778888999900001111"
    td_a = task_dir_for(out_dir, task_id_a)
    assert td_a is not None
    _create_junction(external_dir, td_a, canary_content="CANARY 4A INTACT")
    assert (td_a / "canary.txt").read_text(encoding="utf-8") == "CANARY 4A INTACT"

    clean_task_dir_keep_partial(out_dir, task_id_a)
    assert external_dir.exists(), "External target dir must not be deleted by clean_task_dir_keep_partial"
    assert canary.exists() and canary.read_text(encoding="utf-8") == "CANARY 4A INTACT"
    assert ext_mp3.exists() and ext_mp3.read_bytes() == b"target mp3"


def test_junction_safety_task_dir_itself_is_junction_remove_task_dir(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    external_dir = tmp_path / "external_target_4b"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 4B INTACT", encoding="utf-8")
    ext_mp3 = external_dir / "target.mp3"
    ext_mp3.write_bytes(b"target mp3")

    task_id_b = "88889999000011112222333344445555"
    td_b = task_dir_for(out_dir, task_id_b)
    assert td_b is not None
    _create_junction(external_dir, td_b, canary_content="CANARY 4B INTACT")
    assert (td_b / "canary.txt").read_text(encoding="utf-8") == "CANARY 4B INTACT"

    remove_task_dir(out_dir, task_id_b)
    assert not os.path.lexists(td_b), "Task dir junction link itself must be removed"
    assert os.path.lexists(td_b) is False
    assert external_dir.exists(), "External target dir must not be deleted by remove_task_dir"
    assert canary.exists() and canary.read_text(encoding="utf-8") == "CANARY 4B INTACT"
    assert ext_mp3.exists() and ext_mp3.read_bytes() == b"target mp3"


def test_junction_safety_download_flow_does_not_move_external_mp3(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "dl_out"
    out_dir.mkdir(parents=True, exist_ok=True)

    external_dir = tmp_path / "external_music"
    external_dir.mkdir(parents=True, exist_ok=True)
    canary = external_dir / "canary.txt"
    canary.write_text("CANARY 5 INTACT", encoding="utf-8")
    ext_mp3 = external_dir / "external_song.mp3"
    ext_mp3.write_bytes(b"do not move me")

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        td = None
        for idx, a in enumerate(extra_args or []):
            if a == "--paths" and idx + 1 < len(extra_args):
                td = Path(extra_args[idx + 1][5:])
                break
        assert td is not None
        junc = td / "junc_dir"
        _create_junction(external_dir, junc, canary_content="CANARY 5 INTACT")
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=55555555555",
        output_path=str(out_dir),
        video_title="Junction Download Safety",
        audio_format="mp3_320",
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            break
        time.sleep(0.05)

    assert item is not None
    assert item.status == DownloadStatus.FAILED
    assert "找不到輸出檔" in (item.error_message or "")

    assert external_dir.exists(), "External target dir must not be deleted"
    assert canary.exists() and canary.read_text(encoding="utf-8") == "CANARY 5 INTACT"
    assert ext_mp3.exists() and ext_mp3.read_bytes() == b"do not move me"
    assert not (out_dir / "external_song.mp3").exists()


def test_other_task_dirs_and_download_dir_files_unaffected(tmp_path: Path):
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Image file in download directory
    image_in_dl = out_dir / "cover.jpg"
    image_in_dl.write_bytes(b"cover image")

    # Task dir 1 (to be removed)
    id1 = "44445555666677778888999900001111"
    td1 = create_task_dir(out_dir, id1)
    (td1 / "thumb.jpg").write_bytes(b"thumb1")

    # Task dir 2 (belonging to another task/instance - MUST NOT be deleted)
    id2 = "55556666777788889999000011112222"
    td2 = create_task_dir(out_dir, id2)
    (td2 / "thumb.jpg").write_bytes(b"thumb2")

    remove_task_dir(out_dir, id1)

    assert not td1.exists()
    assert td2.exists(), "Other task dir was wrongly deleted!"
    assert (td2 / "thumb.jpg").exists()
    assert image_in_dl.exists(), "Download dir file was wrongly deleted!"


def test_move_to_output_collision_numbering(tmp_path: Path):
    out_dir = tmp_path / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    src_dir = tmp_path / "src"
    src_dir.mkdir(parents=True, exist_ok=True)

    # Target already has Track.mp3
    existing = out_dir / "Track.mp3"
    existing.write_bytes(b"version 1")

    # Move new Track.mp3 from src
    f2 = src_dir / "Track.mp3"
    f2.write_bytes(b"version 2")
    dest2 = move_to_output(f2, out_dir)
    assert dest2 == out_dir / "Track (2).mp3"
    assert dest2.read_bytes() == b"version 2"
    assert existing.read_bytes() == b"version 1"

    # Move another Track.mp3
    f3 = src_dir / "Track.mp3"
    f3.write_bytes(b"version 3")
    dest3 = move_to_output(f3, out_dir)
    assert dest3 == out_dir / "Track (3).mp3"
    assert dest3.read_bytes() == b"version 3"


def test_download_manager_cleans_task_dirs_on_success_and_clear(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "dm_task_test"
    out_dir.mkdir(parents=True, exist_ok=True)

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        task_dir = None
        for idx, a in enumerate(extra_args or []):
            if a == "--paths" and idx + 1 < len(extra_args):
                task_dir = Path(extra_args[idx + 1][5:])
                break
        assert task_dir is not None
        out_f = task_dir / "song.mp3"
        out_f.write_bytes(b"music")
        if progress_callback:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_f)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=11111111111",
        output_path=str(out_dir),
        video_title="DM Clean Test",
    )
    td = task_dir_for(out_dir, item_id)

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.COMPLETED
    # The folder is removed after the status changed, before the worker is done
    while time.time() < deadline and item_id in dm.active_downloads:
        time.sleep(0.02)
    assert not td.exists(), "Task dir must be completely removed on success"


def test_download_manager_load_queue_discards_and_removes_cancelled(
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "load_test_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    sm = SettingsManager()
    queue_file = sm.settings_dir / "download_queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)

    cancelled_id = "66667777888899990000111122223333"
    td_cancelled = create_task_dir(out_dir, cancelled_id)
    (td_cancelled / "partial.part").write_bytes(b"part")

    items = [{
        "id": cancelled_id,
        "url": "https://www.youtube.com/watch?v=cancelled11",
        "title": "Cancelled Song",
        "output_path": str(out_dir),
        "status": "cancelled",
        "created_at": time.time(),
    }]
    queue_file.write_text(json.dumps(items), encoding="utf-8")

    dm = DownloadManager(sm)

    # Cancelled item must be discarded from queue
    assert dm.get_download_item(cancelled_id) is None
    # Task dir must be completely removed
    assert not td_cancelled.exists(), "Task dir of discarded cancelled item must be deleted"


def test_download_manager_clear_failed_downloads_removes_task_dir(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "clear_failed_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    failed_id = "77778888999900001111222233334444"
    td = create_task_dir(out_dir, failed_id)
    (td / "failed.part").write_bytes(b"failed partial")

    failed_item = DownloadItem(
        id=failed_id,
        url="https://www.youtube.com/watch?v=failed11111",
        title="Failed Song",
        output_path=str(out_dir),
        status=DownloadStatus.FAILED,
    )
    with dm.queue_lock:
        dm.download_queue.append(failed_item)

    assert td.exists()
    cleared = dm.clear_failed_downloads()
    assert cleared == 1
    assert not td.exists(), "clear_failed_downloads must remove task directory"
