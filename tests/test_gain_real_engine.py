# -*- coding: utf-8 -*-
"""
Volume normalization against the real FFmpeg in bin/ (M13). Uses no network, but needs the
engine, so it carries the `network` marker like every test that needs real tools.
"""

import array
from pathlib import Path
import subprocess

import pytest

from ytdlp_gui.core import loudness, mp3_gain, volume_normalizer as vn

pytestmark = pytest.mark.network

SOURCE = "aevalsrc='0.3*sin(2*PI*(300+200*sin(t))*t)+0.1*random(0)':d=12:s=48000"
MP3_CASES = {
    "cbr320.mp3": ["-ac", "2", "-ar", "44100", "-b:a", "320k"],
    "vbr.mp3": ["-ac", "2", "-ar", "48000", "-q:a", "4"],
    "joint.mp3": ["-ac", "2", "-ar", "44100", "-b:a", "128k", "-joint_stereo", "1"],
    "mono.mp3": ["-ac", "1", "-ar", "44100", "-b:a", "96k"],
    "mpeg2.mp3": ["-ac", "2", "-ar", "22050", "-b:a", "64k"],
    "mpeg25.mp3": ["-ac", "1", "-ar", "11025", "-b:a", "32k"],
}


@pytest.fixture
def ffmpeg(real_bin_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    source = real_bin_dir / "ffmpeg.exe"
    if not source.exists():
        pytest.skip("bin/ffmpeg.exe not found")
    monkeypatch.setattr(loudness, "get_bin_dir", lambda: real_bin_dir)
    return source


def _run(ffmpeg: Path, *args: str) -> bytes:
    result = subprocess.run(
        [str(ffmpeg), "-hide_banner", "-nostdin", "-v", "error", "-y", *args], capture_output=True, timeout=120
    )
    assert result.returncode == 0 and not result.stderr, result.stderr.decode("utf-8", "replace")
    return result.stdout


def _pcm(ffmpeg: Path, path: Path) -> array.array:
    strict = ["-err_detect", "crccheck+bitstream"] if path.suffix == ".mp3" else []
    return array.array("f", _run(ffmpeg, *strict, "-i", str(path), "-f", "f32le", "-"))


@pytest.mark.parametrize("name", sorted(MP3_CASES))
def test_mp3_is_scaled_exactly_and_restored_exactly(ffmpeg, tmp_path, name):
    path = tmp_path / f"歌 {name}"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-c:a", "libmp3lame", *MP3_CASES[name],
         "-metadata", "title=標題", "-write_id3v1", "1", str(path))
    original, pcm = path.read_bytes(), _pcm(ffmpeg, path)

    before = vn.analyze_file(path)
    after = vn.apply_gain(before, -5)
    scaled, factor = _pcm(ffmpeg, path), 2 ** (-5 / 4)
    assert len(scaled) == len(pcm)
    assert max(abs(a * factor - b) for a, b in zip(pcm, scaled)) < 1e-5
    assert "標題".encode("utf-16-le") in path.read_bytes() or "標題".encode("utf-8") in path.read_bytes()

    measured = loudness.measure(path)
    assert measured.volume_db == pytest.approx(after.volume_db, abs=0.15)
    assert measured.peak_db == pytest.approx(after.peak_db, abs=0.15)
    vn.undo_gain(after)
    assert path.read_bytes() == original


@pytest.mark.parametrize("bitrate", ["128k", "320k"])
def test_cut_files_are_refused_or_stay_exact(ffmpeg, tmp_path, bitrate):
    """No tail may gain audio, lose audio or keep its old volume, whatever is left of the last frame."""
    path = tmp_path / "cut.mp3"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "2", "-ar", "48000", "-c:a", "libmp3lame", "-b:a", bitrate,
         "-t", "2", "-write_xing", "0", "-id3v2_version", "0", str(path))
    size = 144000 * int(bitrate[:-1]) // 48000
    data = path.read_bytes()
    assert len(data) % size == 0

    def pcm(content):
        path.write_bytes(content)
        result = subprocess.run([str(ffmpeg), "-v", "quiet", "-nostdin", "-i", str(path), "-f", "f32le", "-"],
                                capture_output=True, timeout=60)
        return array.array("f", result.stdout)

    factor, accepted = 2 ** (-10 / 4), []
    for left in (0, 1, 2, 3, 4, 10, 36, 40, 100, size // 2, size - 1, size):
        content = data[: len(data) - size + left]
        try:
            changed = mp3_gain.adjust(content, -10)
        except vn.GainError:
            continue
        accepted.append(left)
        before, after = pcm(content), pcm(changed)
        assert len(before) == len(after) > 48000
        assert max(abs(a * factor - b) for a, b in zip(before, after)) < 1e-5
        assert mp3_gain.undo(changed)[0] == content
    assert accepted == [0, 1, size]


def test_every_accepted_tail_decodes_exactly(ffmpeg, tmp_path):
    """Sync fragments of any layer must not turn into audible frames together with the new tag."""
    path = tmp_path / "tail.mp3"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k", "-t", "1",
         "-write_xing", "0", "-id3v2_version", "0", str(path))
    audio = path.read_bytes()

    def pcm(content):
        path.write_bytes(content)
        result = subprocess.run([str(ffmpeg), "-v", "quiet", "-nostdin", "-i", str(path), "-f", "f32le", "-"],
                                capture_output=True, timeout=60)
        return array.array("f", result.stdout)

    factor, accepted = 2 ** (-4 / 4), 0
    for tail in (b"", b"\r\n", b"\xff", b"\xff\xdf", b"\xff\xff", b"\xff\xfd", b"\xff\xfb", b"\xff\xe2\r\n", bytes(64)):
        try:
            changed = mp3_gain.adjust(audio + tail, -4)
        except vn.GainError:
            continue
        accepted += 1
        before, after = pcm(audio + tail), pcm(changed)
        assert len(before) == len(after), tail
        assert max(abs(a * factor - b) for a, b in zip(before, after)) < 1e-5, tail
    assert accepted == 5


def test_mono_and_stereo_of_the_same_sound_measure_the_same(ffmpeg, tmp_path):
    wav, results = tmp_path / "source.wav", {}
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "1", str(wav))
    for ext, codec in (("mp3", "libmp3lame"), ("opus", "libopus")):
        for channels, layout in (("1", "pan=mono|c0=c0"), ("2", "pan=stereo|c0=c0|c1=c0")):
            path = tmp_path / f"{channels}.{ext}"
            _run(ffmpeg, "-i", str(wav), "-af", layout, "-c:a", codec, "-b:a", "128k", str(path))
            results[(ext, channels)] = loudness.measure(path).volume_db
        assert results[(ext, "1")] == pytest.approx(results[(ext, "2")], abs=0.3)


def test_opus_is_scaled_and_restored(ffmpeg, tmp_path):
    path = tmp_path / "歌.opus"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "2", "-c:a", "libopus", "-b:a", "128k",
         "-metadata", "title=標題", str(path))
    original = path.read_bytes()
    before = vn.analyze_file(path)
    after = vn.apply_gain(before, -1600)
    assert "標題".encode("utf-8") in path.read_bytes()
    measured = loudness.measure(path)
    assert measured.volume_db == pytest.approx(before.volume_db - 6.25, abs=0.15)
    vn.undo_gain(after)
    assert path.read_bytes() == original


def test_songs_of_different_loudness_meet_at_the_target(ffmpeg, tmp_path):
    volumes = []
    for i, gain in enumerate(("0dB", "-9dB", "-15dB")):
        for ext, codec in (("mp3", "libmp3lame"), ("opus", "libopus")):
            path = tmp_path / f"{i}.{ext}"
            _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-af", f"volume={gain}", "-ac", "2", "-c:a", codec,
                 "-b:a", "160k", str(path))
            analysis = vn.analyze_file(path)
            plan = vn.plan_gain(analysis, 85.0, True)
            vn.apply_gain(analysis, plan.units)
            volumes.append((loudness.measure(path).volume_db, analysis.unit_db))
    for volume, unit in volumes:
        assert volume == pytest.approx(85.0, abs=unit / 2 + 0.15)


def test_protected_frames_keep_a_valid_crc(ffmpeg, tmp_path):
    """LAME via FFmpeg never writes CRCs: move a reservoir-free file to a higher bitrate slot and add them."""
    plain = tmp_path / "plain.mp3"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "2", "-ar", "48000", "-c:a", "libmp3lame", "-b:a", "128k",
         "-reservoir", "0", "-id3v2_version", "0", "-write_xing", "0", str(plain))
    data, out = plain.read_bytes(), bytearray()
    size, new_size = 144000 * 128 // 48000, 144000 * 160 // 48000
    assert len(data) % size == 0
    for pos in range(0, len(data), size):
        frame = bytearray(data[pos : pos + size])
        assert frame[0] == 0xFF and frame[2] >> 4 == 9
        frame[1] &= 0xFE
        frame[2] = (10 << 4) | (frame[2] & 0x0F)
        from gain_samples import crc16

        crc = crc16(bytes(frame[2:4] + frame[4:36]))
        out += (frame[:4] + crc.to_bytes(2, "big") + frame[4:]).ljust(new_size, b"\0")
    path = tmp_path / "crc.mp3"
    path.write_bytes(out)
    pcm = _pcm(ffmpeg, path)
    assert len(pcm) > 48000

    changed = mp3_gain.adjust(bytes(out), 3)
    path.write_bytes(changed)
    scaled = _pcm(ffmpeg, path)  # crccheck makes FFmpeg report any wrong CRC
    factor = 2 ** (3 / 4)
    assert len(scaled) == len(pcm)
    assert max(abs(a * factor - b) for a, b in zip(pcm, scaled)) < 1e-5

    broken = bytearray(changed)
    broken[4] ^= 0xFF  # the check itself must be able to fail
    path.write_bytes(broken)
    result = subprocess.run(
        [str(ffmpeg), "-v", "error", "-nostdin", "-err_detect", "crccheck", "-i", str(path), "-f", "null", "-"],
        capture_output=True, timeout=60,
    )
    assert result.stderr


def test_m4a_is_measured_and_never_modified(ffmpeg, tmp_path):
    path = tmp_path / "歌.m4a"
    _run(ffmpeg, "-f", "lavfi", "-i", SOURCE, "-ac", "2", "-c:a", "aac", "-b:a", "128k", str(path))
    original = path.read_bytes()
    analysis = vn.analyze_file(path)
    assert 70 < analysis.volume_db < 110 and not analysis.adjustable
    assert path.read_bytes() == original


def test_silence_is_reported(ffmpeg, tmp_path):
    path = tmp_path / "silent.mp3"
    _run(ffmpeg, "-f", "lavfi", "-i", "anullsrc=d=5", "-c:a", "libmp3lame", str(path))
    with pytest.raises(vn.GainError, match=loudness.MSG_SILENT):
        vn.analyze_file(path)
