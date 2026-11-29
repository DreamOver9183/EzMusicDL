# -*- coding: utf-8 -*-
"""
Tests for download formats, cover embedding, cover degradation, collision prevention,
and ytdlp_wrapper.download unit behaviors.
Offline tests - no real yt-dlp or network calls.
"""

import hashlib
import json
import os
from pathlib import Path
import threading
import time

import pytest

from ytdlp_gui.core import process_tracker, ytdlp_wrapper
from ytdlp_gui.core.audio_formats import AUDIO_FORMATS, COVER_ARGS, get_audio_format
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.task_files import task_dir_for


def _create_fake_output_file(extra_args, filename="out.mp3", content=b"fake audio data"):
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
        fp = task_dir / filename
        fp.write_bytes(content)
        return fp
    return None


def test_three_formats_and_cover_toggle_cli_arguments(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    captured_calls = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        out_file = _create_fake_output_file(extra_args, filename="test.audio")
        captured_calls.append({
            "format_spec": format_spec,
            "extra_args": list(extra_args or []),
        })
        if progress_callback and out_file:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = tmp_path / "downloads"
    out_dir.mkdir(parents=True, exist_ok=True)

    test_cases = [
        ("mp3_320", True),
        ("mp3_320", False),
        ("m4a", True),
        ("m4a", False),
        ("opus", True),
        ("opus", False),
    ]

    for fmt_key, embed in test_cases:
        captured_calls.clear()
        dm.download_queue.clear()

        item_id = dm.add_download(
            "https://www.youtube.com/watch?v=11111111111",
            output_path=str(out_dir),
            video_title=f"Test {fmt_key} {embed}",
            audio_format=fmt_key,
            embed_thumbnail=embed,
        )

        # Wait for worker to finish
        deadline = time.time() + 5.0
        while time.time() < deadline:
            item = dm.get_download_item(item_id)
            if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
                break
            time.sleep(0.05)

        assert item.status == DownloadStatus.COMPLETED
        assert len(captured_calls) == 1
        call_info = captured_calls[0]
        f_spec = call_info["format_spec"]
        args = call_info["extra_args"]

        fmt_obj = get_audio_format(fmt_key)
        assert f_spec == fmt_obj.format_spec

        for ea in fmt_obj.extract_args:
            assert ea in args

        if fmt_key == "mp3_320":
            assert "320K" in args
        else:
            assert "320K" not in args

        if embed:
            for ca in COVER_ARGS:
                assert ca in args
        else:
            assert "--embed-thumbnail" not in args
            assert "--convert-thumbnails" not in args


def test_legacy_queue_json_loading(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    captured_calls = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        out_file = _create_fake_output_file(extra_args, filename="legacy.mp3")
        captured_calls.append({
            "format_spec": format_spec,
            "extra_args": list(extra_args or []),
        })
        if progress_callback and out_file:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    queue_file = sm.settings_dir / "download_queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)

    out_dir = tmp_path / "legacy_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    legacy_item = {
        "id": "1111222233334444",
        "url": "https://www.youtube.com/watch?v=legacy11111",
        "title": "Legacy Track",
        "output_path": str(out_dir),
        "status": "pending",
        "created_at": time.time(),
    }
    queue_file.write_text(json.dumps([legacy_item]), encoding="utf-8")

    dm = DownloadManager(sm)
    dm.start()
    item = dm.get_download_item("1111222233334444")
    assert item is not None
    assert item.audio_format == ""
    assert item.audio_quality_label == "MP3"

    deadline = time.time() + 5.0
    while time.time() < deadline:
        if item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.COMPLETED
    assert len(captured_calls) == 1
    call_args = captured_calls[0]["extra_args"]
    assert captured_calls[0]["format_spec"] == "bestaudio/best"
    assert "mp3" in call_args
    assert "0" in call_args
    assert "--embed-thumbnail" not in call_args


def test_settings_default_format_and_old_caller_compatibility(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    captured_calls = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        out_file = _create_fake_output_file(extra_args, filename="test.m4a")
        captured_calls.append({"format_spec": format_spec, "extra_args": list(extra_args or [])})
        if progress_callback and out_file:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    sm.set("default_audio_format", "m4a")
    sm.set("embed_thumbnail", False)
    dm = DownloadManager(sm)

    # Old caller passes format_info={"audio_format": "mp3"}
    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=22222222222",
        format_info={"audio_format": "mp3", "audio_quality": "0"},
        video_title="Compatibility Test",
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.COMPLETED
    assert item.audio_format == "m4a"
    assert item.audio_quality_label == "M4A"
    assert not item.embed_thumbnail
    assert len(captured_calls) == 1
    assert "bestaudio[ext=m4a]" in captured_calls[0]["format_spec"]


def test_pure_playlist_url_raises_value_error(app_root: Path):
    sm = SettingsManager()
    dm = DownloadManager(sm)
    with pytest.raises(ValueError, match="無法直接下載播放清單網址"):
        dm.add_download("https://www.youtube.com/playlist?list=PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl")


def test_cover_degradation_on_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    call_attempts = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        call_attempts.append(list(extra_args or []))
        if len(call_attempts) == 1:
            # First attempt: fail with cover_failed=True
            if progress_callback:
                progress_callback({
                    "stage": "failed",
                    "percent": 0,
                    "cover_failed": True,
                    "error": "ERROR: mutagen could not embed cover",
                })
            return 1
        else:
            # Second attempt (degraded retry): success
            out_file = _create_fake_output_file(extra_args, filename="song.mp3")
            if progress_callback and out_file:
                progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
            return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = tmp_path / "degrade_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=33333333333",
        output_path=str(out_dir),
        video_title="Degrade Test",
        audio_format="mp3_320",
        embed_thumbnail=True,
    )

    time.sleep(0.05)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if item_id not in dm.active_downloads and len(call_attempts) > 0:
            break
        time.sleep(0.05)

    assert item_id not in dm.active_downloads
    item = dm.get_download_item(item_id)
    assert item is not None
    assert item.status == DownloadStatus.COMPLETED
    assert item.status_note == "封面未嵌入"
    assert len(call_attempts) == 2
    assert "--embed-thumbnail" in call_attempts[0]
    assert "--embed-thumbnail" not in call_attempts[1]


def test_cover_failed_false_does_not_degrade(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    call_attempts = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        call_attempts.append(list(extra_args or []))
        if progress_callback:
            progress_callback({
                "stage": "failed",
                "percent": 0,
                "cover_failed": False,
                "error": "HTTP Error 403: Forbidden",
            })
        ytdlp_wrapper._set_last_error("HTTP Error 403: Forbidden")
        return 1

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = tmp_path / "no_degrade_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=44444444444",
        output_path=str(out_dir),
        video_title="No Degrade Test",
        audio_format="mp3_320",
        embed_thumbnail=True,
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status == DownloadStatus.FAILED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.FAILED
    assert item.status_note == ""
    # Should not have done a cover degradation retry on the same strategy
    # (it might try other cookie browsers, but all with embed_thumbnail since cover_failed was False)
    for args in call_attempts:
        assert "--embed-thumbnail" in args


def test_exit_code_zero_without_output_file_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        # Do not create any file in task dir, do not report filepath in payload
        if progress_callback:
            progress_callback({"stage": "completed", "percent": 100.0})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = tmp_path / "missing_file_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=55555555555",
        output_path=str(out_dir),
        video_title="Missing File Test",
        audio_format="mp3_320",
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.FAILED
    assert "找不到輸出檔" in item.error_message


def test_destination_collision_does_not_overwrite(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "collision_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    # Existing file in download directory
    existing_file = out_dir / "Song Title.mp3"
    orig_content = b"ORIGINAL CONTENT"
    existing_file.write_bytes(orig_content)
    orig_hash = hashlib.md5(orig_content).hexdigest()

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        out_file = _create_fake_output_file(extra_args, filename="Song Title.mp3", content=b"NEW DOWNLOAD CONTENT")
        if progress_callback and out_file:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=66666666666",
        output_path=str(out_dir),
        video_title="Song Title",
        audio_format="mp3_320",
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.COMPLETED

    # Assert original file is UNCHANGED in content and hash
    assert existing_file.exists()
    assert existing_file.read_bytes() == orig_content
    assert hashlib.md5(existing_file.read_bytes()).hexdigest() == orig_hash

    # Assert new file is saved as (2)
    new_file = out_dir / "Song Title (2).mp3"
    assert new_file.exists()
    assert new_file.read_bytes() == b"NEW DOWNLOAD CONTENT"
    assert item.saved_filepath == str(new_file.resolve())


def test_non_ascii_destination_directory(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "下載 音樂 'Special' %20 測試"
    out_dir.mkdir(parents=True, exist_ok=True)

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        out_file = _create_fake_output_file(extra_args, filename="音樂.m4a", content=b"audio data")
        if progress_callback and out_file:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_file)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=77777777777",
        output_path=str(out_dir),
        video_title="音樂",
        audio_format="m4a",
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status == DownloadStatus.COMPLETED:
            break
        time.sleep(0.05)

    assert item.status == DownloadStatus.COMPLETED
    final_path = Path(item.saved_filepath)
    assert final_path.exists()
    assert final_path.parent == out_dir.resolve()


class MockDownloadSubprocess:
    def __init__(self, cmd, stdout_text="", stderr_text="", returncode=0, write_path_file=None):
        import io
        self.cmd = list(cmd)
        self.returncode = returncode
        self.stdout = io.BytesIO(stdout_text.encode("utf-8"))
        self.stderr = io.BytesIO(stderr_text.encode("utf-8"))
        self.pid = 43210

        if write_path_file is not None:
            # Find path file from cmd
            try:
                idx = self.cmd.index("--print-to-file")
                pf = Path(self.cmd[idx + 2])
                pf.write_text(str(write_path_file) + "\n", encoding="utf-8")
            except (ValueError, IndexError):
                pass

    def wait(self):
        return self.returncode

    def poll(self):
        return self.returncode


def test_download_path_file_deleted_on_success_fail_cancel(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    path_file_paths = []

    # 1. Success case
    def fake_spawn_success(cmd, *args, **kwargs):
        idx = cmd.index("--print-to-file")
        pf = Path(cmd[idx + 2])
        path_file_paths.append(pf)
        fake_out = tmp_path / "success.mp3"
        fake_out.write_bytes(b"data")
        return MockDownloadSubprocess(cmd, returncode=0, write_path_file=fake_out)

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn_success)
    rc = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
    )
    assert rc == 0
    assert len(path_file_paths) == 1
    assert not path_file_paths[0].exists(), "Path file must be deleted on success"

    # 2. Failure case
    def fake_spawn_fail(cmd, *args, **kwargs):
        idx = cmd.index("--print-to-file")
        pf = Path(cmd[idx + 2])
        path_file_paths.append(pf)
        return MockDownloadSubprocess(cmd, returncode=1, stderr_text="ERROR: Failed")

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn_fail)
    rc = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
    )
    assert rc != 0
    assert len(path_file_paths) == 2
    assert not path_file_paths[1].exists(), "Path file must be deleted on failure"

    # 3. Cancel case
    cancel_evt = threading.Event()
    cancel_evt.set()
    def fake_spawn_cancel(cmd, *args, **kwargs):
        idx = cmd.index("--print-to-file")
        pf = Path(cmd[idx + 2])
        path_file_paths.append(pf)
        return MockDownloadSubprocess(cmd, returncode=-1)

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn_cancel)
    rc = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
        cancel_event=cancel_evt,
    )
    assert rc == -1
    assert len(path_file_paths) == 3
    assert not path_file_paths[2].exists(), "Path file must be deleted on cancel"


def test_download_reads_non_ascii_path(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    chinese_out = tmp_path / "周杰倫 - 晴天.opus"
    chinese_out.write_bytes(b"chinese opus audio")

    received_payloads = []
    def fake_spawn(cmd, *args, **kwargs):
        return MockDownloadSubprocess(cmd, returncode=0, write_path_file=chinese_out)

    monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

    rc = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "%(title)s.%(ext)s"),
        "bestaudio/best",
        progress_callback=lambda p: received_payloads.append(p),
    )
    assert rc == 0
    completed = next((p for p in received_payloads if p.get("stage") == "completed"), None)
    assert completed is not None
    assert completed.get("filepath") == str(chinese_out)


def test_download_dest_re_fallback(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    for ext in ("mp3", "m4a", "opus"):
        fallback_file = tmp_path / f"fallback_target.{ext}"
        fallback_file.write_bytes(b"fallback audio")

        stdout_lines = f"[ExtractAudio] Destination: {fallback_file}\n"
        received = []

        def fake_spawn(cmd, *args, **kwargs):
            # Do NOT write path file, let it be empty so fallback activates
            return MockDownloadSubprocess(cmd, stdout_text=stdout_lines, returncode=0)

        monkeypatch.setattr(process_tracker_instance, "spawn", fake_spawn)

        rc = original_wrapper_functions.download(
            "https://www.youtube.com/watch?v=11111111111",
            str(tmp_path / "%(title)s.%(ext)s"),
            "bestaudio/best",
            progress_callback=lambda p: received.append(p),
        )
        assert rc == 0
        completed = next((p for p in received if p.get("stage") == "completed"), None)
        assert completed is not None
        assert completed.get("filepath") == str(fallback_file)


def test_download_stages_and_cover_flags(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    out_file = tmp_path / "song.mp3"
    out_file.write_bytes(b"audio")

    # 1. Embedding cover stage and cover_embedded=True
    stdout_text = (
        "[ThumbnailsConvertor] Converting thumbnail ...\n"
        "[EmbedThumbnail] ffmpeg: Adding thumbnail to song.mp3\n"
    )
    received = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stdout_text=stdout_text, returncode=0, write_path_file=out_file),
    )

    rc = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: received.append(p),
    )
    assert rc == 0
    assert any(p.get("stage") == "embedding_cover" for p in received)
    completed = next((p for p in received if p.get("stage") == "completed"), None)
    assert completed is not None
    assert completed.get("cover_embedded") is True

    # 2. Cover failed True (stderr mentions AtomicParsley)
    stderr_cover = "ERROR: AtomicParsley error while writing cover art\n"
    received_fail = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stderr_text=stderr_cover, returncode=1),
    )

    rc_fail = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: received_fail.append(p),
    )
    assert rc_fail != 0
    failed_payload = next((p for p in received_fail if p.get("stage") == "failed"), None)
    assert failed_payload is not None
    assert failed_payload.get("cover_failed") is True

    # 3. 403 error must have cover_failed=False
    stderr_403 = "ERROR: [youtube] 11111111111: HTTP Error 403: Forbidden\n"
    received_403 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stderr_text=stderr_403, returncode=1),
    )

    rc_403 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(tmp_path / "out.mp3"),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: received_403.append(p),
    )
    assert rc_403 != 0
    failed_403 = next((p for p in received_403 if p.get("stage") == "failed"), None)
    assert failed_403 is not None
    assert failed_403.get("cover_failed") is False


def test_download_cover_failure_rules(
    original_wrapper_functions,
    process_tracker_instance,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    out_file = tmp_path / "song.mp3"

    # 1. [ThumbnailsConvertor] -> [download] 10.0% -> stderr HTTP 403 Forbidden -> cover_failed=False
    stdout_1 = (
        "[ThumbnailsConvertor] Converting thumbnail ...\n"
        "[download]  10.0% of ~5.00MiB at 1.00MiB/s ETA 00:04\n"
    )
    stderr_1 = "ERROR: unable to download video data: HTTP Error 403: Forbidden\n"
    recv_1 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stdout_text=stdout_1, stderr_text=stderr_1, returncode=1),
    )
    rc_1 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_1.append(p),
    )
    assert rc_1 != 0
    fail_1 = next((p for p in recv_1 if p.get("stage") == "failed"), None)
    assert fail_1 is not None
    assert fail_1.get("cover_failed") is False

    # 2. stderr WARNING thumbnail + ERROR HTTP 403 -> cover_failed=False
    stderr_2 = (
        "WARNING: Failed to download thumbnail: HTTP Error 404: Not Found\n"
        "ERROR: unable to download video data: HTTP Error 403: Forbidden\n"
    )
    recv_2 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stderr_text=stderr_2, returncode=1),
    )
    rc_2 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_2.append(p),
    )
    assert rc_2 != 0
    fail_2 = next((p for p in recv_2 if p.get("stage") == "failed"), None)
    assert fail_2 is not None
    assert fail_2.get("cover_failed") is False

    # 3. stderr ERROR: Postprocessing: Conversion failed! and last postprocessor is [EmbedThumbnail] -> cover_failed=True
    stdout_3 = (
        "[download] 100% of 5.00MiB\n"
        "[ExtractAudio] Destination: song.mp3\n"
        "[EmbedThumbnail] ffmpeg: Adding thumbnail to song.mp3\n"
    )
    stderr_3 = "ERROR: Postprocessing: Conversion failed!\n"
    recv_3 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stdout_text=stdout_3, stderr_text=stderr_3, returncode=1),
    )
    rc_3 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_3.append(p),
    )
    assert rc_3 != 0
    fail_3 = next((p for p in recv_3 if p.get("stage") == "failed"), None)
    assert fail_3 is not None
    assert fail_3.get("cover_failed") is True

    # 4. stderr ERROR: Unable to download video thumbnail: HTTP Error 404 -> cover_failed=True
    stderr_4 = "ERROR: Unable to download video thumbnail: HTTP Error 404: Not Found\n"
    recv_4 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stderr_text=stderr_4, returncode=1),
    )
    rc_4 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_4.append(p),
    )
    assert rc_4 != 0
    fail_4 = next((p for p in recv_4 if p.get("stage") == "failed"), None)
    assert fail_4 is not None
    assert fail_4.get("cover_failed") is True

    # 5. Age restriction error -> cover_failed=False
    stderr_5 = "ERROR: [youtube] 11111111111: Sign in to confirm your age\n"
    recv_5 = []
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stderr_text=stderr_5, returncode=1),
    )
    rc_5 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_5.append(p),
    )
    assert rc_5 != 0
    fail_5 = next((p for p in recv_5 if p.get("stage") == "failed"), None)
    assert fail_5 is not None
    assert fail_5.get("cover_failed") is False

    # 6. [ThumbnailsConvertor] does NOT emit embedding_cover stage
    stdout_6 = "[ThumbnailsConvertor] Converting thumbnail ...\n"
    recv_6 = []
    out_file.write_bytes(b"data")
    monkeypatch.setattr(
        process_tracker_instance,
        "spawn",
        lambda cmd, *a, **k: MockDownloadSubprocess(cmd, stdout_text=stdout_6, returncode=0, write_path_file=out_file),
    )
    rc_6 = original_wrapper_functions.download(
        "https://www.youtube.com/watch?v=11111111111",
        str(out_file),
        "bestaudio/best",
        extra_args=["--embed-thumbnail"],
        progress_callback=lambda p: recv_6.append(p),
    )
    assert rc_6 == 0
    stages = [p.get("stage") for p in recv_6 if "stage" in p]
    assert "embedding_cover" not in stages, f"ThumbnailsConvertor must not emit embedding_cover stage: {stages}"


def test_cover_degraded_browser_fallback_sets_status_note(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "browser_fallback_note"
    out_dir.mkdir(parents=True, exist_ok=True)

    sm = SettingsManager()
    dm = DownloadManager(sm)

    def fake_get_cookie_options(url, browser=None):
        if browser == "firefox":
            return {"cookiesfrombrowser": ("firefox", None, None, None)}
        return {}

    monkeypatch.setattr(dm.cookie_manager, "get_cookie_options", fake_get_cookie_options)

    attempts = []

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        has_cover = extra_args and any("--embed-thumbnail" in str(a) for a in extra_args)
        has_firefox = extra_args and any("firefox" in str(a) for a in extra_args)
        attempts.append((has_firefox, has_cover))

        if not has_firefox and has_cover:
            # Attempt 1: Strategy browser=None with cover -> fails with cover_failed=True
            if progress_callback:
                progress_callback({"stage": "failed", "cover_failed": True})
            ytdlp_wrapper._set_last_error("ERROR: [EmbedThumbnail] mutagen: thumbnail conversion failed")
            return 1
        elif not has_firefox and not has_cover:
            # Attempt 2: Strategy browser=None retry without cover -> fails with 403
            if progress_callback:
                progress_callback({"stage": "failed", "cover_failed": False})
            ytdlp_wrapper._set_last_error("HTTP Error 403: Forbidden")
            return 1
        else:
            # Attempt 3: Strategy browser=firefox without cover -> succeeds!
            td = None
            for idx, a in enumerate(extra_args or []):
                if a == "--paths" and idx + 1 < len(extra_args):
                    val = extra_args[idx + 1]
                    if val.startswith("home:"):
                        td = Path(val[5:])
                        break
            assert td is not None
            out_f = td / "fallback_song.mp3"
            out_f.write_bytes(b"audio data")
            if progress_callback:
                progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_f)})
            return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    item_id = dm.add_download(
        "https://www.youtube.com/watch?v=12345678901",
        output_path=str(out_dir),
        video_title="Fallback Note Test",
        audio_format="mp3_320",
        embed_thumbnail=True,
    )

    deadline = time.time() + 5.0
    while time.time() < deadline:
        item = dm.get_download_item(item_id)
        if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            break
        time.sleep(0.05)

    assert item is not None
    assert item.status == DownloadStatus.COMPLETED
    assert item.status_note == "封面未嵌入", f"Expected '封面未嵌入', got: {item.status_note!r}"
    assert len(attempts) >= 3
    assert attempts == [(False, True), (False, False), (True, False)]


def test_empty_output_dir_fails_gracefully_and_frees_slot(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    app_root: Path,
):
    out_dir = tmp_path / "valid_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    sm = SettingsManager()
    sm.set("max_concurrent_downloads", 1)
    queue_file = sm.settings_dir / "download_queue.json"
    queue_file.parent.mkdir(parents=True, exist_ok=True)

    item1 = {
        "id": "aaaa1111bbbb2222",
        "url": "https://www.youtube.com/watch?v=11111111111",
        "title": "Empty Output Track",
        "output_path": "",
        "status": "pending",
        "created_at": time.time(),
        "audio_format": "mp3_320",
    }
    item2 = {
        "id": "cccc3333dddd4444",
        "url": "https://www.youtube.com/watch?v=22222222222",
        "title": "Valid Output Track",
        "output_path": str(out_dir),
        "status": "pending",
        "created_at": time.time(),
        "audio_format": "mp3_320",
    }
    queue_file.write_text(json.dumps([item1, item2]), encoding="utf-8")

    def mock_download(url, output_path, format_spec, extra_args=None, progress_callback=None, cancel_event=None):
        td = None
        for idx, a in enumerate(extra_args or []):
            if a == "--paths" and idx + 1 < len(extra_args):
                val = extra_args[idx + 1]
                if val.startswith("home:"):
                    td = Path(val[5:])
                    break
        assert td is not None
        out_f = td / "track.mp3"
        out_f.write_bytes(b"audio data")
        if progress_callback:
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(out_f)})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", mock_download)

    dm = DownloadManager(sm)
    dm.start()

    deadline = time.time() + 5.0
    while time.time() < deadline:
        it1 = dm.get_download_item("aaaa1111bbbb2222")
        it2 = dm.get_download_item("cccc3333dddd4444")
        if (
            it1
            and it1.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED)
            and it2
            and it2.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED)
            and len(dm.active_downloads) == 0
        ):
            break
        time.sleep(0.05)

    item1_res = dm.get_download_item("aaaa1111bbbb2222")
    item2_res = dm.get_download_item("cccc3333dddd4444")

    assert item1_res is not None
    assert item1_res.status == DownloadStatus.FAILED
    assert item1_res.error_message != ""
    assert item1_res.error_code != ""
    assert item1_res.error_title != ""

    assert item2_res is not None
    assert item2_res.status == DownloadStatus.COMPLETED
    assert len(dm.active_downloads) == 0

    ezdl_in_cwd = list(Path(".").glob(".ezdl-*"))
    assert not ezdl_in_cwd, f"Found unexpected .ezdl-* directories in current working directory: {ezdl_in_cwd}"
    ezdl_in_real_cwd = list(Path.cwd().glob(".ezdl-*"))
    assert not ezdl_in_real_cwd, f"Found unexpected .ezdl-* directories in cwd: {ezdl_in_real_cwd}"
