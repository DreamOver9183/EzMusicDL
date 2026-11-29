# -*- coding: utf-8 -*-
"""
Real network and media download tests using live engines in bin/ and YouTube network calls.
Marked with @pytest.mark.network and requires EZDL_ALLOW_DOWNLOAD=1.
"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

pytestmark = pytest.mark.network

if os.environ.get("EZDL_ALLOW_DOWNLOAD") != "1":
    pytest.skip("EZDL_ALLOW_DOWNLOAD=1 not set", allow_module_level=True)


def _load_samples() -> dict:
    samples_path = Path(__file__).parent / "network_samples.json"
    if not samples_path.exists():
        pytest.skip("network_samples.json not found")
    return json.loads(samples_path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def setup_network_environment(real_bin_dir: Path, monkeypatch: pytest.MonkeyPatch):
    ytdlp_exe = real_bin_dir / "yt-dlp.exe"
    ffmpeg_exe = real_bin_dir / "ffmpeg.exe"
    ffprobe_exe = real_bin_dir / "ffprobe.exe"
    for exe in (ytdlp_exe, ffmpeg_exe, ffprobe_exe):
        if not exe.exists():
            pytest.skip(f"Required binary engine missing: {exe}")

    from ytdlp_gui.core import binary_manager
    monkeypatch.setattr(binary_manager, "get_bin_dir", lambda: real_bin_dir)
    monkeypatch.setattr(binary_manager, "get_ffmpeg_location", lambda: str(real_bin_dir))

    # NEVER use browser cookies
    from ytdlp_gui.core.cookie_manager import CookieManager
    monkeypatch.setattr(CookieManager, "get_cookie_options", lambda *a, **k: None)


def _run_ffprobe_json(ffprobe_exe: Path, media_file: Path) -> dict:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [
        str(ffprobe_exe),
        "-v", "quiet",
        "-of", "json",
        "-show_streams",
        "-show_format",
        str(media_file),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", creationflags=flags)
    assert proc.returncode == 0, f"ffprobe failed: {proc.stderr}"
    return json.loads(proc.stdout)


def _audio_stream_md5(ffmpeg_exe: Path, media_file: Path) -> str:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = [
        str(ffmpeg_exe),
        "-v", "quiet",
        "-i", str(media_file),
        "-map", "0:a",
        "-c", "copy",
        "-f", "md5",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", creationflags=flags)
    assert proc.returncode == 0, f"ffmpeg audio md5 failed: {proc.stderr}"
    out = proc.stdout.strip()
    if "=" in out:
        return out.split("=")[-1].strip()
    return out


def test_network_parse_ok_video(original_wrapper_functions):
    samples = _load_samples()
    url = samples["parse_ok_video"]
    info = original_wrapper_functions.extract_info(url, timeout=30)
    assert info is not None
    assert info.get("title")


def test_network_age_restricted_video(original_wrapper_functions):
    from ytdlp_gui.utils.error_translations import analyze_error
    samples = _load_samples()
    url = samples["age_restricted_video"]
    info = original_wrapper_functions.extract_info(url, timeout=30)
    assert info is None
    err = original_wrapper_functions.extract_info.__globals__["get_last_error"]()
    diag = analyze_error(err)
    assert diag.code == "YT_AGE_RESTRICTED"


def test_network_long_playlist_truncated(original_wrapper_functions):
    samples = _load_samples()
    url = samples["long_playlist"]
    t0 = time.time()
    res = original_wrapper_functions.extract_playlist_entries(url, max_entries=50, timeout=30)
    elapsed = time.time() - t0
    assert elapsed < 30.0
    assert res.error == ""
    assert len(res.entries) == 50
    assert res.truncated is True


def test_network_six_download_combinations_and_ffprobe(
    real_bin_dir: Path,
    original_wrapper_functions,
    tmp_path: Path,
    app_root: Path,
):
    from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
    from ytdlp_gui.core.settings_manager import SettingsManager

    samples = _load_samples()
    video_url = samples["download_video"]
    ffprobe_exe = real_bin_dir / "ffprobe.exe"

    combinations = [
        ("mp3_320", True, "mp3"),
        ("mp3_320", False, "mp3"),
        ("m4a", True, "aac"),
        ("m4a", False, "aac"),
        ("opus", True, "opus"),
        ("opus", False, "opus"),
    ]

    sm = SettingsManager()

    for fmt_key, embed_cover, expected_codec in combinations:
        dm = DownloadManager(sm)
        sub_dir = tmp_path / f"dl_{fmt_key}_{embed_cover}"
        sub_dir.mkdir(parents=True, exist_ok=True)

        item_id = dm.add_download(
            video_url,
            output_path=str(sub_dir),
            audio_format=fmt_key,
            embed_thumbnail=embed_cover,
        )

        deadline = time.time() + 180.0
        item = None
        while time.time() < deadline:
            item = dm.get_download_item(item_id)
            if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
                break
            time.sleep(0.5)

        if not item or item.status != DownloadStatus.COMPLETED:
            dm.stop_all_downloads()
            assert False, f"Download failed or timed out for {fmt_key} (embed={embed_cover}): {getattr(item, 'error_message', '')}"

        assert item.status == DownloadStatus.COMPLETED
        assert item.status_note == ""

        saved_path = Path(item.saved_filepath)
        assert saved_path.exists()
        assert saved_path.parent == sub_dir.resolve()

        # Temporary task dir must be deleted
        ezdl_dirs = list(sub_dir.glob(".ezdl-*"))
        assert len(ezdl_dirs) == 0, f"Temporary task dir not deleted: {ezdl_dirs}"

        # Only 1 audio file in download directory (no lingering jpg/webp/part)
        all_files = [f for f in sub_dir.iterdir() if f.is_file()]
        assert len(all_files) == 1, f"Expected 1 audio file, found: {all_files}"

        # ffprobe stream inspection
        probe_data = _run_ffprobe_json(ffprobe_exe, saved_path)
        streams = probe_data.get("streams", [])
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
        assert audio_stream is not None, "No audio stream found"
        assert audio_stream.get("codec_name") == expected_codec

        # Cover image check
        has_pic_stream = any(
            s.get("disposition", {}).get("attached_pic") == 1 for s in streams
        )
        format_tags = probe_data.get("format", {}).get("tags", {})
        has_metadata_pic = "METADATA_BLOCK_PICTURE" in format_tags or any(
            "METADATA_BLOCK_PICTURE" in s.get("tags", {}) for s in streams
        )
        has_cover = has_pic_stream or has_metadata_pic

        if embed_cover:
            assert has_cover, f"Expected embedded cover for {fmt_key}"
        else:
            assert not has_cover, f"Expected NO embedded cover for {fmt_key}"


def test_network_m4a_and_opus_no_reencoding_hash(
    real_bin_dir: Path,
    original_wrapper_functions,
    tmp_path: Path,
    app_root: Path,
):
    from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
    from ytdlp_gui.core.settings_manager import SettingsManager

    samples = _load_samples()
    video_url = samples["download_video"]
    ffmpeg_exe = real_bin_dir / "ffmpeg.exe"
    ytdlp_exe = real_bin_dir / "yt-dlp.exe"

    sm = SettingsManager()

    for fmt_key, format_spec, expected_ext in [
        ("m4a", "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best", "m4a"),
        ("opus", "bestaudio[acodec=opus]/bestaudio/best", "opus"),
    ]:
        # Download reference raw stream without --extract-audio and without cover
        ref_dir = tmp_path / f"ref_{fmt_key}"
        ref_dir.mkdir(parents=True, exist_ok=True)
        ref_out_tmpl = str(ref_dir / f"ref.%(ext)s")

        ref_cmd = [
            str(ytdlp_exe),
            "--ignore-config",
            "--ffmpeg-location",
            str(real_bin_dir),
            "-f", format_spec,
            "--no-playlist",
            "-o", ref_out_tmpl,
            video_url,
        ]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p_ref = subprocess.run(ref_cmd, capture_output=True, creationflags=flags)
        assert p_ref.returncode == 0, f"Raw stream download failed: {p_ref.stderr}"
        ref_files = list(ref_dir.glob(f"ref.*"))
        assert len(ref_files) == 1
        ref_file = ref_files[0]
        ref_md5 = _audio_stream_md5(ffmpeg_exe, ref_file)

        # Compare with DownloadManager outputs (with and without cover)
        for embed in (True, False):
            dm = DownloadManager(sm)
            test_dir = tmp_path / f"hash_{fmt_key}_{embed}"
            test_dir.mkdir(parents=True, exist_ok=True)

            item_id = dm.add_download(
                video_url,
                output_path=str(test_dir),
                audio_format=fmt_key,
                embed_thumbnail=embed,
            )

            deadline = time.time() + 180.0
            item = None
            while time.time() < deadline:
                item = dm.get_download_item(item_id)
                if item and item.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
                    break
                time.sleep(0.5)

            assert item and item.status == DownloadStatus.COMPLETED
            produced_file = Path(item.saved_filepath)
            produced_md5 = _audio_stream_md5(ffmpeg_exe, produced_file)

            assert produced_md5 == ref_md5, f"Audio stream MD5 mismatch for {fmt_key} (embed={embed}): produced={produced_md5}, ref={ref_md5}"


def test_network_same_name_protection(
    original_wrapper_functions,
    tmp_path: Path,
    app_root: Path,
):
    from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
    from ytdlp_gui.core.settings_manager import SettingsManager

    samples = _load_samples()
    video_url = samples["download_video"]

    sm = SettingsManager()
    dm = DownloadManager(sm)
    out_dir = tmp_path / "same_name_network_dl"
    out_dir.mkdir(parents=True, exist_ok=True)

    # First download
    id1 = dm.add_download(
        video_url,
        output_path=str(out_dir),
        audio_format="mp3_320",
        embed_thumbnail=False,
    )

    deadline = time.time() + 180.0
    while time.time() < deadline:
        it1 = dm.get_download_item(id1)
        if it1 and it1.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            break
        time.sleep(0.5)

    assert it1 and it1.status == DownloadStatus.COMPLETED
    file1 = Path(it1.saved_filepath)
    assert file1.exists()
    hash1 = hashlib.md5(file1.read_bytes()).hexdigest()

    # Second download of same video into same folder
    id2 = dm.add_download(
        video_url,
        output_path=str(out_dir),
        audio_format="mp3_320",
        embed_thumbnail=False,
    )

    deadline = time.time() + 180.0
    while time.time() < deadline:
        it2 = dm.get_download_item(id2)
        if it2 and it2.status in (DownloadStatus.COMPLETED, DownloadStatus.FAILED):
            break
        time.sleep(0.5)

    assert it2 and it2.status == DownloadStatus.COMPLETED
    file2 = Path(it2.saved_filepath)

    assert file1.exists()
    assert hashlib.md5(file1.read_bytes()).hexdigest() == hash1, "Original file content was modified!"
    assert file2.exists()
    assert "(2)" in file2.name
    assert file1 != file2
