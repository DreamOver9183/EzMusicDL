# -*- coding: utf-8 -*-
"""Analysis, gain planning and safe file replacement of the volume normalizer (M13)."""

import errno
import os
from pathlib import Path
import stat
import subprocess
import threading

import pytest

from gain_samples import mp3_audio, opus_file
from ytdlp_gui.core import loudness, mp3_gain, process_tracker, volume_normalizer as vn
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.loudness import Loudness
from ytdlp_gui.core.process_tracker import ProcessCancelled

MTIME_NS = 1_600_000_000_123_456_700


def _song(tmp_path: Path, name: str, data: bytes) -> Path:
    folder = tmp_path / "音樂 資料夾"
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    os.utime(path, ns=(MTIME_NS, MTIME_NS))
    return path


def _measure(volume: float = 98.0, peak: float = -1.0):
    return lambda path, cancel: Loudness(volume, peak)


def _analysis(**kwargs) -> vn.Analysis:
    base = dict(
        path=Path("x.mp3"),
        stamp=vn.FileStamp(1, 1),
        volume_db=89.0,
        peak_db=-1.0,
        unit_db=mp3_gain.STEP_DB,
        min_units=-100,
        max_units=100,
    )
    base.update(kwargs)
    return vn.Analysis(**base)


def _siblings(path: Path):
    return sorted(p.name for p in path.parent.iterdir())


@pytest.fixture(params=["mp3", "opus"])
def song(request, tmp_path):
    data = mp3_audio() if request.param == "mp3" else opus_file(gain=10)
    return _song(tmp_path, f"歌曲.{request.param}", data), data


# -- planning -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "volume,peak,target,prevent,units,limited",
    [
        (98.0, -0.5, 89.0, True, -6, False),
        (89.7, -0.5, 89.0, True, 0, False),
        (89.8, -0.5, 89.0, True, -1, False),
        (80.0, -20.0, 89.0, True, 6, False),
        (80.0, -3.1, 89.0, True, 2, True),
        (80.0, -3.0, 89.0, True, 1, True),  # 3.01 dB would not fit under a 3.0 dB headroom
        (80.0, -1.0, 89.0, True, 0, True),
        (80.0, 0.7, 89.0, True, 0, True),
        (80.0, -3.0, 89.0, False, 6, False),
        (91.0, 1.5, 89.0, True, -1, False),  # clipping already: the reduction stays as planned
    ],
)
def test_plan_mp3(volume, peak, target, prevent, units, limited):
    plan = vn.plan_gain(_analysis(volume_db=volume, peak_db=peak), target, prevent)
    assert (plan.units, plan.limit) == (units, "clipping" if limited else "")
    assert plan.gain_db == pytest.approx(units * mp3_gain.STEP_DB)


def test_plan_respects_the_reversible_range():
    assert vn.plan_gain(_analysis(volume_db=60.0, peak_db=-60.0, max_units=3), 89.0, True) == vn.Plan(
        3, 3 * mp3_gain.STEP_DB, "range"
    )
    plan = vn.plan_gain(_analysis(volume_db=110.0, min_units=-2), 89.0, True)
    assert (plan.units, plan.limit) == (-2, "range")
    # A range that allows no change at all must not turn a boost into a cut
    assert vn.plan_gain(_analysis(volume_db=60.0, peak_db=-60.0, max_units=-1), 89.0, True).units == 0
    assert vn.plan_gain(_analysis(volume_db=110.0, min_units=1), 89.0, True).units == 0


def test_plan_opus_is_fine_grained_and_ignores_tiny_differences():
    fine = dict(unit_db=1 / 256, min_units=-30000, max_units=30000)
    assert vn.plan_gain(_analysis(volume_db=90.3, **fine), 89.0, True).gain_db == pytest.approx(-1.3, abs=0.01)
    assert vn.plan_gain(_analysis(volume_db=89.05, **fine), 89.0, True).units == 0
    plan = vn.plan_gain(_analysis(volume_db=80.0, peak_db=-2.0, **fine), 89.0, True)
    assert plan.limit == "clipping" and plan.gain_db == pytest.approx(1.95, abs=0.01)


def test_plan_leaves_m4a_alone():
    assert vn.plan_gain(_analysis(unit_db=0.0, volume_db=100.0), 89.0, False) == vn.Plan(0, 0.0)


# -- analysis -----------------------------------------------------------------------------


def test_analyze_reads_range_and_undo(song):
    path, _ = song
    first = vn.analyze_file(path, measure=_measure())
    assert first.adjustable and first.undo_units == 0 and first.volume_db == 98.0
    vn.apply_gain(first, -4)
    again = vn.analyze_file(path, measure=_measure())
    assert again.undo_units == 4
    assert again.applied_db == pytest.approx(-4 * first.unit_db)


def test_analyze_m4a_only_measures(tmp_path):
    path = _song(tmp_path, "a.M4A", b"not parsed")
    result = vn.analyze_file(path, measure=_measure(92.0))
    assert not result.adjustable and result.note == vn.MSG_M4A and result.volume_db == 92.0
    for call in (lambda: vn.apply_gain(result, 1), lambda: vn.undo_gain(result)):
        with pytest.raises(GainError, match=vn.MSG_M4A):
            call()
    assert path.read_bytes() == b"not parsed"


def test_analyze_rejects_bad_structure_before_measuring(tmp_path):
    path = _song(tmp_path, "a.mp3", b"DUMMY")

    def forbidden(*_):
        raise AssertionError("must not measure")

    with pytest.raises(GainError, match=mp3_gain.MSG_NO_FRAMES):
        vn.analyze_file(path, measure=forbidden)


def test_analyze_detects_change_during_measurement(song):
    path, data = song

    def measure(p, cancel):
        p.write_bytes(data + b"more")
        return Loudness(90.0, -1.0)

    with pytest.raises(GainError, match=vn.MSG_CHANGED):
        vn.analyze_file(path, measure=measure)


def test_analyze_missing_folder_and_size_limit(tmp_path, monkeypatch):
    with pytest.raises(GainError, match=vn.MSG_NOT_FOUND):
        vn.analyze_file(tmp_path / "none.mp3", measure=_measure())
    folder = tmp_path / "folder.mp3"
    folder.mkdir()
    with pytest.raises(GainError, match=vn.MSG_READ):
        vn.analyze_file(folder, measure=_measure())
    path = _song(tmp_path, "a.mp3", mp3_audio())
    monkeypatch.setattr(vn, "MAX_FILE_SIZE", 100)
    with pytest.raises(GainError, match=vn.MSG_TOO_LARGE):
        vn.analyze_file(path, measure=_measure())


# -- writing ------------------------------------------------------------------------------


def test_apply_then_undo_restores_the_file(song):
    path, data = song
    before = vn.analyze_file(path, measure=_measure(98.0, -1.0))
    after = vn.apply_gain(before, -4)
    assert path.read_bytes() != data
    assert after.volume_db == pytest.approx(98.0 - 4 * before.unit_db)
    assert after.peak_db == pytest.approx(-1.0 - 4 * before.unit_db)
    assert os.stat(path).st_mtime_ns == MTIME_NS
    assert after.stamp == vn.read_stamp(path)
    assert (after.min_units, after.max_units) == (before.min_units + 4, before.max_units + 4)

    restored = vn.undo_gain(after)
    assert path.read_bytes() == data
    assert restored.undo_units == 0 and restored.volume_db == pytest.approx(98.0)
    assert os.stat(path).st_mtime_ns == MTIME_NS
    assert _siblings(path) == [path.name]


def test_zero_change_does_not_touch_the_file(song, monkeypatch):
    path, _ = song
    analysis = vn.analyze_file(path, measure=_measure())
    monkeypatch.setattr(vn, "_replace_content", lambda *a: pytest.fail("must not write"))
    assert vn.apply_gain(analysis, 0) is analysis


def test_file_changed_after_analysis_is_refused(song):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    path.write_bytes(data + bytes(10))
    with pytest.raises(GainError, match=vn.MSG_CHANGED):
        vn.apply_gain(analysis, -4)
    assert path.read_bytes() == data + bytes(10)
    assert _siblings(path) == [path.name]


def test_file_changed_while_the_temporary_file_is_written(song, monkeypatch):
    path, _ = song
    analysis = vn.analyze_file(path, measure=_measure())
    real_fsync, seen = os.fsync, []

    def fsync(fd):
        real_fsync(fd)
        seen.append(1)
        path.write_bytes(b"user content")

    monkeypatch.setattr(vn.os, "fsync", fsync)
    with pytest.raises(GainError, match=vn.MSG_CHANGED):
        vn.apply_gain(analysis, -4)
    assert seen and path.read_bytes() == b"user content"
    assert _siblings(path) == [path.name]


@pytest.mark.parametrize("name", ["fsync", "utime", "replace"])
@pytest.mark.parametrize(
    "error,message",
    [
        (PermissionError(13, "denied"), vn.MSG_LOCKED),
        (OSError(errno.ENOSPC, "full"), vn.MSG_DISK_FULL),
        (OSError(errno.EIO, "io"), vn.MSG_WRITE),
    ],
)
def test_write_failure_keeps_the_original_and_removes_the_temporary_file(song, monkeypatch, name, error, message):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    seen = []

    def broken(*args, **kwargs):
        seen.append(_siblings(path))
        raise error

    with monkeypatch.context() as m:
        m.setattr(vn.os, name, broken)
        with pytest.raises(GainError, match=message):
            vn.apply_gain(analysis, -4)
    assert len(seen) == 1 and len(seen[0]) == 2  # the temporary file did exist at that point
    assert path.read_bytes() == data
    assert _siblings(path) == [path.name]


def test_existing_temporary_name_is_never_overwritten_or_deleted(song, monkeypatch):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())

    class FixedUuid:
        hex = "0" * 32

    monkeypatch.setattr(vn.uuid, "uuid4", lambda: FixedUuid)
    other = path.parent / (".ezdl-gain-" + "0" * 8 + ".tmp")
    other.write_bytes(b"somebody else's file")
    with pytest.raises(GainError, match=vn.MSG_WRITE):
        vn.apply_gain(analysis, -4)
    assert other.read_bytes() == b"somebody else's file"
    assert path.read_bytes() == data


def test_cancel_before_and_while_writing(song, monkeypatch):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProcessCancelled):
        vn.apply_gain(analysis, -4, cancel)

    cancel.clear()
    real_fsync = os.fsync

    def fsync(fd):
        real_fsync(fd)
        cancel.set()

    monkeypatch.setattr(vn.os, "fsync", fsync)
    with pytest.raises(ProcessCancelled):
        vn.apply_gain(analysis, -4, cancel)
    assert cancel.is_set()
    assert path.read_bytes() == data and _siblings(path) == [path.name]


@pytest.mark.parametrize("operation", ["analyze", "apply"])
def test_cancel_while_waiting_for_another_file(song, monkeypatch, operation):
    """Parsing is serialized; a stopped file must not be read and parsed once it gets its turn."""
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    cancel, reading, result = threading.Event(), [], []
    real_read = vn._read
    monkeypatch.setattr(vn, "_read", lambda *a: (reading.append(1), real_read(*a))[1])

    def run():
        try:
            if operation == "analyze":
                vn.analyze_file(path, cancel, _measure())
            else:
                vn.apply_gain(analysis, -4, cancel)
        except BaseException as exc:
            result.append(exc)

    with vn._parse_lock:
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(0.3)
        assert thread.is_alive()  # premise: waiting for the lock
        cancel.set()
    thread.join(5)
    assert not thread.is_alive() and isinstance(result[0], ProcessCancelled) and not reading
    assert path.read_bytes() == data


def test_read_only_file_is_refused(song):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    os.chmod(path, stat.S_IREAD)
    try:
        with pytest.raises(GainError, match=vn.MSG_LOCKED):
            vn.apply_gain(analysis, -4)
        assert _siblings(path) == [path.name]
    finally:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    assert path.read_bytes() == data


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing rules")
def test_file_open_in_another_program_is_refused(song):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    with open(path, "rb"):  # CPython opens without FILE_SHARE_DELETE, like most players
        with pytest.raises(GainError, match=vn.MSG_LOCKED):
            vn.apply_gain(analysis, -4)
    assert path.read_bytes() == data and _siblings(path) == [path.name]


def test_stale_plan_is_not_applied_twice(song):
    """Two analyses of the same file (two windows): size and time stay equal after a write."""
    path, data = song
    vn.apply_gain(vn.analyze_file(path, measure=_measure()), -5)
    first = vn.analyze_file(path, measure=_measure(80.0, -20.0))
    second = vn.analyze_file(path, measure=_measure(80.0, -20.0))
    vn.apply_gain(first, 3)
    content = path.read_bytes()
    assert vn.read_stamp(path) == second.stamp  # the stamp alone cannot tell
    for call in (lambda: vn.apply_gain(second, 3), lambda: vn.undo_gain(second)):
        with pytest.raises(GainError, match=vn.MSG_CHANGED):
            call()
    assert path.read_bytes() == content
    assert vn.undo_gain(vn.analyze_file(path, measure=_measure())).undo_units == 0
    assert path.read_bytes() == data


def test_symbolic_link_is_refused(monkeypatch):
    """Creating a real symlink needs a privilege, so only the stat result is faked."""
    seen = []

    class Link:
        st_mode, st_size, st_mtime_ns = stat.S_IFLNK | 0o777, 10, 1

    def fake_stat(path, *, follow_symlinks=True):
        seen.append(follow_symlinks)
        return Link

    with monkeypatch.context() as m:
        m.setattr(vn.os, "stat", fake_stat)
        with pytest.raises(GainError, match=vn.MSG_READ):
            vn.read_stamp(Path("link.mp3"))
    assert seen == [False]


def test_hard_linked_file_is_refused(song):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    os.link(path, path.with_name("other name.bin"))
    with pytest.raises(GainError, match=vn.MSG_LINKED):
        vn.apply_gain(analysis, -4)
    with pytest.raises(GainError, match=vn.MSG_LINKED):
        vn.analyze_file(path, measure=_measure())
    assert path.read_bytes() == data


def test_too_long_path_has_its_own_message(song, monkeypatch):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())
    # Windows answers "not found" for the temporary name although the song exists
    monkeypatch.setattr(vn, "_TEMP_PREFIX", "x" * 300)
    # (with long paths enabled in Windows, as on the CI machines, it is an invalid argument)
    with pytest.raises(OSError):
        open(path.with_name("x" * 300), "xb")
    with pytest.raises(GainError, match=vn.MSG_PATH_TOO_LONG):
        vn.apply_gain(analysis, -4)
    assert path.read_bytes() == data


@pytest.mark.parametrize("error", [FileNotFoundError(2, "x"), OSError(22, "x")])
def test_both_windows_answers_to_a_too_long_name(song, monkeypatch, error):
    path, data = song
    analysis = vn.analyze_file(path, measure=_measure())

    def fake_open(target, mode="r", *args, **kwargs):
        if mode == "xb":
            raise error
        return open(target, mode, *args, **kwargs)

    monkeypatch.setattr(vn, "open", fake_open, raising=False)
    with pytest.raises(GainError, match=vn.MSG_PATH_TOO_LONG):
        vn.apply_gain(analysis, -4)
    assert path.read_bytes() == data


def test_stale_temporary_files(tmp_path, monkeypatch):
    stale = tmp_path / ".ezdl-gain-0123abcd.tmp"
    keep = [".ezdl-gain-0123abcd.tmp.mp3", ".ezdl-gain-0123abc.tmp", "x.ezdl-gain-0123abcd.tmp", ".ezdl-gain-0123ABCG.tmp"]
    for name in keep + [stale.name]:
        (tmp_path / name).write_bytes(b"x")
        os.utime(tmp_path / name, (1, 1))  # the copied song time must not make it look old
    folder = tmp_path / ".ezdl-gain-ffffffff.tmp"
    folder.mkdir()
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / stale.name).write_bytes(b"x")
    assert vn.remove_stale_temp_files(tmp_path) == 0 and stale.exists()
    now = vn.time.time()
    monkeypatch.setattr(vn.time, "time", lambda: now + 3700)
    assert vn.remove_stale_temp_files(tmp_path) == 1
    assert not stale.exists() and folder.is_dir() and (sub / stale.name).exists()
    assert all((tmp_path / name).exists() for name in keep)
    assert vn.remove_stale_temp_files(tmp_path / "none") == 0


@pytest.mark.parametrize("field,value", [("st_mode", stat.S_IFLNK | 0o777), ("st_file_attributes", 0x420)])
def test_links_named_like_temporary_files_are_never_deleted(monkeypatch, field, value):
    class Stat:
        st_mode, st_file_attributes, st_ctime, st_birthtime = stat.S_IFREG, 0x20, 0, 0

    class Entry:
        name, path = ".ezdl-gain-0123abcd.tmp", "X"

        def stat(self, *, follow_symlinks):
            assert follow_symlinks is False
            return Stat

    class Scan(list):
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None

    deleted = []
    monkeypatch.setattr(vn.os, "scandir", lambda folder: Scan([Entry()]))
    monkeypatch.setattr(vn.os, "unlink", deleted.append)
    assert vn.remove_stale_temp_files("x") == 1 and deleted == ["X"]  # premise: it would be deleted
    setattr(Stat, field, value)
    assert vn.remove_stale_temp_files("x") == 0 and deleted == ["X"]


def test_undo_refuses_a_record_that_changed_since_the_analysis(song):
    path, _ = song
    analysis = vn.apply_gain(vn.analyze_file(path, measure=_measure()), -4)
    # Same size and time, different content: e.g. another program kept the timestamp
    stale = vn.Analysis(**{**analysis.__dict__, "undo_units": 5})
    content = path.read_bytes()
    with pytest.raises(GainError, match=vn.MSG_CHANGED):
        vn.undo_gain(stale)
    assert path.read_bytes() == content


# -- loudness -----------------------------------------------------------------------------

SUMMARY = """
[Parsed_ebur128_0 @ 0] Summary:

  Integrated loudness:
    I:         {lufs} LUFS
    Threshold: -18.6 LUFS

  Loudness range:
    LRA:         2.6 LU

  Sample peak:
    Peak:       {peak} dBFS
"""


def test_parse_summary_uses_the_last_summary():
    text = "title : I: -1.0 LUFS\n" + SUMMARY.format(lufs="-30.0", peak="-9.0") + SUMMARY.format(lufs="-9.1", peak="0.4")
    assert loudness.parse_summary(text) == Loudness(pytest.approx(97.9), pytest.approx(0.4))


def test_89_db_is_minus_18_lufs():
    assert loudness.parse_summary(SUMMARY.format(lufs="-18.0", peak="-1.0")).volume_db == 89.0


@pytest.mark.parametrize("lufs,peak", [("-70.0", "-inf"), ("-70.0", "-80.0"), ("-20.0", "-inf")])
def test_silence(lufs, peak):
    with pytest.raises(GainError, match=loudness.MSG_SILENT):
        loudness.parse_summary(SUMMARY.format(lufs=lufs, peak=peak))


@pytest.mark.parametrize("text", ["", "Summary:", SUMMARY.format(lufs="nan", peak="-1.0"), SUMMARY.split("Sample")[0]])
def test_unreadable_summary(text):
    with pytest.raises(GainError, match=loudness.MSG_FAILED):
        loudness.parse_summary(text)


def test_missing_ffmpeg(tmp_path):
    with pytest.raises(GainError, match=loudness.MSG_NO_FFMPEG):
        loudness.measure(tmp_path / "a.mp3")


class _FakeProc:
    def __init__(self, stderr=b"", returncode=0):
        self._stderr, self.returncode = stderr, returncode
        self.stderr = None

    def communicate(self, timeout=None):
        return None, self._stderr

    def poll(self):
        return self.returncode


@pytest.fixture
def fake_ffmpeg(app_root):
    (app_root / "bin").mkdir(exist_ok=True)
    (app_root / "bin" / "ffmpeg.exe").write_bytes(b"x")


def test_measure_goes_through_the_current_tracker(fake_ffmpeg, monkeypatch, tmp_path):
    seen = {}

    def spawn(cmd, *, group, cancel_event, **kwargs):
        seen.update(cmd=cmd, group=group, cancel=cancel_event, kwargs=kwargs)
        return _FakeProc(SUMMARY.format(lufs="-10.0", peak="-0.5").encode())

    released = []
    tracker = process_tracker.tracker
    monkeypatch.setattr(tracker, "spawn", spawn)
    monkeypatch.setattr(tracker, "release", released.append)
    event = threading.Event()
    path = tmp_path / "-weird name.mp3"
    assert loudness.measure(path, event) == Loudness(97.0, -0.5)
    assert seen["cancel"] is event and seen["group"] == "loudness"
    assert str(path) in seen["cmd"] and not seen["kwargs"].get("shell")
    assert seen["kwargs"]["stdin"] == subprocess.DEVNULL
    assert len(released) == 1


def test_measure_failure_and_cancellation(fake_ffmpeg, monkeypatch, tmp_path):
    tracker = process_tracker.tracker
    summary = SUMMARY.format(lufs="-10.0", peak="-0.5").encode()
    monkeypatch.setattr(tracker, "spawn", lambda *a, **k: _FakeProc(summary, returncode=1))
    with pytest.raises(GainError, match=loudness.MSG_FAILED):
        loudness.measure(tmp_path / "a.mp3")

    event = threading.Event()

    def spawn(*a, **k):
        event.set()  # cancelled while FFmpeg was running
        return _FakeProc(SUMMARY.format(lufs="-10.0", peak="-0.5").encode())

    monkeypatch.setattr(tracker, "spawn", spawn)
    with pytest.raises(ProcessCancelled):
        loudness.measure(tmp_path / "a.mp3", event)


def test_measure_timeout_kills_the_process(fake_ffmpeg, monkeypatch, tmp_path):
    killed, released = [], []

    class Hanging(_FakeProc):
        def communicate(self, timeout=None):
            raise subprocess.TimeoutExpired("ffmpeg", timeout)

        def poll(self):
            return None

    tracker = process_tracker.tracker
    monkeypatch.setattr(tracker, "spawn", lambda *a, **k: Hanging())
    monkeypatch.setattr(tracker, "release", released.append)
    monkeypatch.setattr(loudness, "kill_process_tree", killed.append)
    with pytest.raises(GainError, match=loudness.MSG_TIMEOUT):
        loudness.measure(tmp_path / "a.mp3")
    assert len(killed) == 1 and released == killed


def test_command_measures_the_first_audio_stream_as_dual_mono(tmp_path):
    cmd = loudness.build_command(Path("ffmpeg.exe"), tmp_path / "a.mp3")
    assert cmd[cmd.index("-map") + 1] == "0:a:0"
    assert "dualmono=true" in cmd[cmd.index("-af") + 1]


def test_measure_during_engine_repair_is_cancelled(fake_ffmpeg, tmp_path):
    process_tracker.tracker.begin_maintenance()
    with pytest.raises(ProcessCancelled):
        loudness.measure(tmp_path / "a.mp3", threading.Event())
