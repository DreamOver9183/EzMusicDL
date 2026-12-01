# -*- coding: utf-8 -*-
"""State machine of the volume normalization page (M13). No Tk, no FFmpeg, no real audio."""

from dataclasses import replace
from pathlib import Path
import threading
import time
import types

import pytest

from ytdlp_gui.core import mp3_gain, process_tracker, volume_normalizer as vn
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.loudness import MSG_NO_FFMPEG
from ytdlp_gui.core.process_tracker import ProcessCancelled
from ytdlp_gui.gui import normalize_controller as nc
from ytdlp_gui.gui.library_model import ScanResult, Track


class Settings(dict):
    saved = 0

    def set(self, key, value):
        self[key] = value

    def save_settings(self):
        self.saved += 1


def _track(name, size=100, mtime=1.0):
    path = Path("M:/music") / name
    return Track(path, path.stem, path.suffix.lower(), path.suffix[1:].upper(), size, mtime)


def _analysis(path, volume=98.0, undo=0):
    if path.suffix.lower() == ".m4a":
        return vn.Analysis(path, vn.FileStamp(100, 1), volume, -1.0, note=vn.MSG_M4A)
    return vn.Analysis(path, vn.FileStamp(100, 1), volume, -1.0, mp3_gain.STEP_DB, -100, 100, undo)


class Fake:
    """Fake core functions; `volumes` and `errors` are keyed by file name."""

    def __init__(self, names):
        self.tracks = [_track(n) for n in names]
        self.volumes, self.undos, self.errors = {}, {}, {}
        self.analyzed, self.applied, self.undone = [], [], []
        self.scan_error = ""
        self.folders = []

    def scan(self, folder):
        self.folders.append(folder)
        return ScanResult(tracks=list(self.tracks), error=self.scan_error)

    def _raise(self, kind, path):
        error = self.errors.get((kind, path.name))
        if error is not None:
            raise error

    def analyze(self, path, cancel):
        self.analyzed.append(path.name)
        self._raise("analyze", path)
        return _analysis(path, self.volumes.get(path.name, 98.0), self.undos.get(path.name, 0))

    def apply(self, analysis, units, cancel):
        self.applied.append((analysis.path.name, units))
        self._raise("apply", analysis.path)
        return replace(
            analysis,
            stamp=vn.FileStamp(analysis.stamp.size + 5, 1),
            volume_db=analysis.volume_db + units * analysis.unit_db,
            undo_units=analysis.undo_units - units,
        )

    def undo(self, analysis, cancel):
        self.undone.append(analysis.path.name)
        self._raise("undo", analysis.path)
        return replace(
            analysis,
            volume_db=analysis.volume_db + analysis.undo_units * analysis.unit_db,
            undo_units=0,
        )


def _controller(fake, settings=None, **kwargs):
    options = dict(scan=fake.scan, analyze=fake.analyze, apply_gain=fake.apply, undo_gain=fake.undo)
    options.update(kwargs)
    return nc.NormalizeController(
        Settings() if settings is None else settings, lambda: "M:/music", **options
    )


def _wait(controller, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        controller.poll()
        if not controller.operation:
            return
        time.sleep(0.005)
    pytest.fail("operation did not finish")


def _loaded(fake, **kwargs):
    controller = _controller(fake, **kwargs)
    controller.refresh()
    _wait(controller)
    return controller


def _status(controller):
    return {
        r.path.name: nc.describe_row(r, controller.target_db, controller.prevent_clipping).status
        for r in controller.rows
    }


def test_scan_analyze_apply_undo():
    fake = Fake(["a.mp3", "b.opus", "c.m4a", "d.mp3"])
    fake.volumes["d.mp3"] = 89.0
    c = _loaded(fake)
    assert [r.name for r in c.rows] == ["a", "b", "c", "d"]
    assert set(_status(c).values()) == {"尚未分析"}

    assert c.analyze()
    _wait(c)
    assert sorted(fake.analyzed) == ["a.mp3", "b.opus", "c.m4a", "d.mp3"]
    assert c.summary() == nc.Summary(4, 4, 2, 0, 0)
    assert c.message == "已分析 4 首"
    assert _status(c) == {"a.mp3": "待調整", "b.opus": "待調整", "c.m4a": vn.MSG_M4A, "d.mp3": "已符合目標"}

    assert c.apply()
    _wait(c)
    assert fake.applied == [("a.mp3", -6), ("b.opus", -6)]
    assert len(fake.analyzed) == 4  # results are reused
    assert c.message == "已標準化 2 首"
    assert c.summary().can_undo == 2 and c.summary().to_adjust == 0
    assert _status(c)["a.mp3"] == "已標準化"

    # The new size comes from our own write, so a rescan keeps the result
    fake.tracks[0] = _track("a.mp3", size=105)
    fake.tracks[1] = _track("b.opus", size=105)
    c.refresh()
    _wait(c)
    assert c.summary().analyzed == 4

    assert c.undo()
    _wait(c)
    assert fake.undone == ["a.mp3", "b.opus"]
    assert c.message == "已還原 2 首"
    assert _status(c)["a.mp3"] == "已還原" and c.summary().can_undo == 0


def test_apply_analyzes_first_but_skips_m4a():
    fake = Fake(["a.mp3", "c.m4a"])
    c = _loaded(fake)
    c.apply()
    _wait(c)
    assert fake.analyzed == ["a.mp3"]
    assert fake.applied == [("a.mp3", -6)]


def test_second_analysis_measures_everything_again():
    fake = Fake(["a.mp3", "b.mp3"])
    c = _loaded(fake)
    c.analyze()
    _wait(c)
    fake.volumes["a.mp3"] = 89.0
    c.analyze()
    _wait(c)
    assert sorted(fake.analyzed) == ["a.mp3", "a.mp3", "b.mp3", "b.mp3"]
    assert _status(c) == {"a.mp3": "已符合目標", "b.mp3": "待調整"}


def test_one_bad_file_does_not_stop_the_others():
    fake = Fake(["a.mp3", "b.mp3", "c.mp3", "d.mp3"])
    fake.errors = {
        ("analyze", "a.mp3"): GainError("結構異常"),
        ("analyze", "b.mp3"): RuntimeError("secret C:/path"),
        ("apply", "c.mp3"): GainError(vn.MSG_LOCKED),
    }
    c = _loaded(fake)
    c.apply()
    _wait(c)
    assert fake.applied == [("c.mp3", -6), ("d.mp3", -6)]
    assert _status(c) == {
        "a.mp3": "結構異常",
        "b.mp3": nc.MSG_UNEXPECTED,
        "c.mp3": vn.MSG_LOCKED,
        "d.mp3": "已標準化",
    }
    assert c.message == "已標準化 1 首，3 首失敗"

    # Failed files are tried again, finished ones are not
    fake.errors = {}
    c.apply()
    _wait(c)
    assert fake.applied[2:] == [("a.mp3", -6), ("b.mp3", -6), ("c.mp3", -6)]
    assert sorted(fake.analyzed) == ["a.mp3", "a.mp3", "b.mp3", "b.mp3", "c.mp3", "c.mp3", "d.mp3"]
    assert c.message == "已標準化 3 首"


def test_nothing_to_do_messages():
    fake = Fake(["a.mp3"])
    fake.volumes["a.mp3"] = 89.0
    c = _loaded(fake)
    c.apply()
    _wait(c)
    assert c.message == "沒有調整任何歌曲"
    c.undo()
    _wait(c)
    assert c.message == "沒有還原任何歌曲"
    assert not fake.applied and not fake.undone


def test_missing_ffmpeg_message_is_shown():
    fake = Fake(["a.mp3"])
    fake.errors[("analyze", "a.mp3")] = GainError(MSG_NO_FFMPEG)
    c = _loaded(fake)
    c.analyze()
    _wait(c)
    assert c.message == MSG_NO_FFMPEG


def test_empty_folder_and_scan_error():
    fake = Fake([])
    c = _loaded(fake)
    assert not c.analyze() and not c.apply() and not c.undo()
    fake.tracks = [_track("a.mp3")]
    c.refresh()
    _wait(c)
    assert len(c.rows) == 1
    fake.scan_error = "沒有權限讀取存檔資料夾"
    c.refresh()
    _wait(c)
    assert c.error == "沒有權限讀取存檔資料夾" and c.rows == []


def test_rescan_forgets_changed_files_only():
    fake = Fake(["a.mp3", "b.mp3", "c.mp3"])
    c = _loaded(fake)
    c.analyze()
    _wait(c)
    fake.tracks = [_track("a.mp3"), _track("b.mp3", mtime=2.0), _track("c.mp3", size=7)]
    c.refresh()
    _wait(c)
    assert [r.analysis is not None for r in c.rows] == [True, False, False]


def test_outdated_scan_is_discarded():
    fake = Fake(["a.mp3"])
    gate, entered = threading.Event(), threading.Event()

    def scan(folder):
        if folder == "M:/slow":
            entered.set()
            gate.wait(5)
            return ScanResult(tracks=[_track("slow.mp3")])
        return fake.scan(folder)

    c = _controller(fake, scan=scan)
    assert c.choose_folder("M:/slow")
    assert entered.wait(5)
    slow = c._thread
    assert c.choose_folder("")
    _wait(c)
    assert [r.name for r in c.rows] == ["a"]
    gate.set()
    slow.join(5)
    assert not slow.is_alive()
    c.poll()
    assert [r.name for r in c.rows] == ["a"] and c.folder == "M:/music"


def test_changing_folder_clears_old_rows_immediately():
    fake = Fake(["a.mp3"])
    c = _loaded(fake)
    c.choose_folder("M:/other")
    assert c.rows == []
    assert fake.folders[-1] in ("M:/music", "M:/other")
    _wait(c)
    assert fake.folders[-1] == "M:/other"


def _blocking(fake, kind):
    """Replace one fake function with a version that waits for cancellation."""
    entered = threading.Event()

    def blocked(target, *args):
        cancel = args[-1]
        entered.set()
        if not cancel.wait(5):
            raise AssertionError("never cancelled")
        raise ProcessCancelled("x")

    return {kind: blocked}, entered


@pytest.mark.parametrize("kind", ["analyze", "apply_gain"])
def test_cancel(kind):
    fake = Fake(["a.mp3", "b.mp3", "c.mp3"])
    override, entered = _blocking(fake, kind)
    c = _loaded(fake, workers=1, **override)
    c.apply()
    assert entered.wait(5)
    assert c.busy and c.is_writing and not c.choose_folder("M:/x")
    running, scans = c._thread, len(fake.folders)
    c.refresh()
    assert c._thread is running and c.operation == nc.OP_APPLY and len(fake.folders) == scans
    assert not c.analyze() and not c.apply() and not c.undo()
    c.poll()
    assert [r.state for r in c.rows].count(nc.WORKING) == 1
    c.cancel()
    assert c.stopping
    _wait(c)
    assert c.message.startswith("已停止")
    assert nc.WORKING not in [r.state for r in c.rows]
    assert not fake.applied
    expected = nc.PENDING if kind == "analyze" else nc.ANALYZED
    assert {r.state for r in c.rows} == {expected}
    assert c.folder == "M:/music"


@pytest.mark.parametrize("kind", ["analyze", "apply"])
def test_cancel_between_files(kind):
    """The current file may finish normally; no further file is started."""
    fake = Fake(["a.mp3", "b.mp3", "c.mp3"])
    real = getattr(fake, kind)
    calls = []

    def once(*args):
        calls.append(1)
        args[-1].set()
        return real(*args)

    c = _loaded(fake, workers=1, **{"analyze" if kind == "analyze" else "apply_gain": once})
    c.apply()
    _wait(c)
    assert calls == [1]
    assert len(fake.applied) == (0 if kind == "analyze" else 1)
    assert c.message.startswith("已停止")


def test_nothing_starts_after_shutdown():
    fake = Fake(["a.mp3"])
    c = _loaded(fake)
    scans = len(fake.folders)
    c.shutdown()
    assert not c.analyze() and not c.apply() and not c.undo()
    c.refresh()
    time.sleep(0.05)
    assert len(fake.folders) == scans and not fake.analyzed


def test_cancel_does_not_block_the_caller(monkeypatch):
    fake = Fake(["a.mp3"])
    override, entered = _blocking(fake, "analyze")
    c = _loaded(fake, **override)
    c.analyze()
    assert entered.wait(5)
    done = threading.Event()

    def slow_cancel(event):
        time.sleep(0.5)
        done.set()

    monkeypatch.setattr(process_tracker.tracker, "cancel", slow_cancel)
    started = time.monotonic()
    c.cancel()
    assert time.monotonic() - started < 0.3 and c.stopping
    assert done.wait(5)
    _wait(c)


def test_cancel_still_kills_processes_when_out_of_threads(monkeypatch):
    fake = Fake(["a.mp3"])
    override, entered = _blocking(fake, "analyze")
    c = _loaded(fake, **override)
    c.analyze()
    assert entered.wait(5)
    cancelled = []
    real = threading.Thread.start

    def broken(self):
        if self.name == "normalize-cancel":
            raise RuntimeError("can't start new thread")
        real(self)

    monkeypatch.setattr(threading.Thread, "start", broken)
    monkeypatch.setattr(process_tracker.tracker, "cancel", cancelled.append)
    event = c._cancel
    c.cancel()
    assert cancelled == [event]
    _wait(c)


def test_operations_are_refused_during_engine_repair():
    fake = Fake(["a.mp3"])
    c = _loaded(fake)
    process_tracker.tracker.begin_maintenance()
    assert not c.analyze() and not c.apply() and c.message == nc.MSG_MAINTENANCE
    process_tracker.tracker.end_maintenance()
    assert c.analyze()
    _wait(c)
    assert fake.analyzed == ["a.mp3"]


def test_out_of_threads_does_not_stay_busy(monkeypatch):
    fake = Fake(["a.mp3", "b.mp3"])
    c = _loaded(fake)
    real = threading.Thread.start

    def broken(self):
        if self.name.startswith(blocked[0]):
            raise RuntimeError("can't start new thread")
        real(self)

    blocked = ["normalize"]
    monkeypatch.setattr(threading.Thread, "start", broken)
    assert c.analyze() is False
    assert c.operation == "" and c.message == nc.MSG_UNEXPECTED
    blocked[0] = "normalize-analyze"
    c.analyze()
    _wait(c)
    assert sorted(fake.analyzed) == ["a.mp3", "b.mp3"]


def test_stale_temporary_files_are_removed_only_before_writing(monkeypatch):
    fake = Fake(["a.mp3"])
    cleaned = []
    monkeypatch.setattr(vn, "remove_stale_temp_files", cleaned.append)
    c = _loaded(fake)
    c.analyze()
    _wait(c)
    assert cleaned == []
    c.apply()
    _wait(c)
    assert cleaned == [Path("M:/music")]


class _Recorder:
    """Stands in for any object; records the dotted calls made on it."""

    def __init__(self, log, name=""):
        self.__dict__.update(_log=log, _name=name)

    def __getattr__(self, name):
        return _Recorder(self._log, f"{self._name}.{name}".lstrip("."))

    def __call__(self, *args, **kwargs):
        self._log.append(self._name)
        return []


def _app(log, writing):
    from ytdlp_gui.gui import main_window

    app = main_window.YTDLPGUIApp.__new__(main_window.YTDLPGUIApp)
    for name in (
        "logger", "bridge", "settings_view", "settings_controller", "notification_manager", "workbench_controller",
        "thumbnail_loader", "parse_view", "queue_view", "library_view", "normalize_view", "download_manager",
        "settings_manager", "root",
    ):
        setattr(app, name, _Recorder(log, name))
    app.normalize_controller = _Recorder(log, "normalize_controller")
    app.normalize_controller.__dict__["is_writing"] = writing
    app.workbench_controller.__dict__["unanswered_count"] = 0
    return app


@pytest.mark.parametrize("writing,answer,closes", [(True, False, False), (True, True, True), (False, False, True)])
def test_closing_asks_while_songs_are_being_written(monkeypatch, writing, answer, closes):
    from ytdlp_gui.gui import main_window

    log, asked = [], []
    monkeypatch.setattr(main_window.messagebox, "askyesno", lambda *a, **k: (asked.append(a), answer)[1])
    _app(log, writing).on_closing()
    assert len(asked) == (1 if writing else 0)
    assert ("root.destroy" in log) is closes
    if closes:
        assert log.index("normalize_controller.shutdown") < log.index("download_manager.stop_all_downloads")


@pytest.mark.parametrize("answer", [False, True])
def test_closing_asks_while_songs_are_waiting_for_an_answer(monkeypatch, answer):
    from ytdlp_gui.gui import main_window

    log, asked = [], []
    monkeypatch.setattr(main_window.messagebox, "askyesno", lambda *a, **k: (asked.append(a), answer)[1])
    app = _app(log, False)
    app.workbench_controller.__dict__["unanswered_count"] = 1
    app.on_closing()
    assert len(asked) == 1 and ("root.destroy" in log) is answer


def test_update_exit_stops_normalization_first(monkeypatch):
    log = []
    with pytest.raises(SystemExit):
        _app(log, True)._exit_for_update()
    assert log.index("normalize_view.shutdown") < log.index("download_manager.stop_all_downloads")
    assert log.index("normalize_controller.shutdown") < log.index("download_manager.stop_all_downloads")


def test_engine_repair_stops_the_operation():
    """begin_maintenance() refuses new processes without setting our cancel event."""
    fake = Fake(["a.mp3", "b.mp3"])
    fake.errors = {("analyze", n): ProcessCancelled("maintenance") for n in ("a.mp3", "b.mp3")}
    c = _loaded(fake)
    c.apply()
    _wait(c)
    assert c.message.startswith("已停止") and not fake.applied
    assert {r.state for r in c.rows} == {nc.PENDING}


def test_settings_cannot_change_while_writing():
    fake = Fake(["a.mp3"])
    override, entered = _blocking(fake, "apply_gain")
    c = _loaded(fake, **override)
    c.apply()
    assert entered.wait(5)
    c.set_target(95)
    c.set_prevent_clipping(False)
    assert c.target_db == 89.0 and c.prevent_clipping
    c.cancel()
    _wait(c)


def test_shutdown_stops_the_thread_and_silences_events():
    fake = Fake(["a.mp3"])
    override, entered = _blocking(fake, "analyze")
    c = _loaded(fake, **override)
    c.analyze()
    assert entered.wait(5)
    started = time.monotonic()
    c.shutdown()
    assert time.monotonic() - started < 3
    assert not c._thread.is_alive()
    assert c.poll() is False
    c.refresh()
    assert not c.analyze()


def test_rows_are_only_changed_by_poll():
    fake = Fake(["a.mp3"])
    c = _loaded(fake)
    c.analyze()
    c._thread.join(5)
    assert c.rows[0].analysis is None and c.operation == nc.OP_ANALYZE
    assert c.poll()
    assert c.rows[0].analysis is not None and c.operation == ""


def test_parallel_analysis_uses_several_workers():
    fake = Fake([f"{i}.mp3" for i in range(4)])
    barrier = threading.Barrier(4, timeout=5)

    def analyze(path, cancel):
        barrier.wait()
        return _analysis(path)

    c = _loaded(fake, analyze=analyze, workers=4)
    c.analyze()
    _wait(c)
    assert c.summary().analyzed == 4


def test_settings_are_loaded_saved_and_clamped():
    settings = Settings(normalize_target_db=92, normalize_prevent_clipping=False)
    c = _controller(Fake([]), settings=settings)
    assert c.target_db == 92 and c.prevent_clipping is False
    c.set_target(1000)
    c.set_prevent_clipping(True)
    assert settings["normalize_target_db"] == vn.TARGET_MAX_DB
    assert settings["normalize_prevent_clipping"] is True and settings.saved == 2


@pytest.mark.parametrize("value", [None, "abc", "", [], float("nan"), float("inf"), -5, 0, 500])
def test_invalid_stored_target_falls_back(value):
    assert _controller(Fake([]), settings=Settings(normalize_target_db=value)).target_db == 89.0


def test_default_folder_follows_the_setting():
    folders = ["M:/one"]
    c = nc.NormalizeController(Settings(), lambda: folders[0], scan=lambda f: ScanResult(tracks=[]))
    assert c.current_folder() == "M:/one" and c.uses_default_folder
    folders[0] = "M:/two"
    assert c.current_folder() == "M:/two"
    c.choose_folder("M:/mine")
    assert c.current_folder() == "M:/mine" and not c.uses_default_folder
    _wait(c)


def test_row_texts():
    row = nc.Row(Path("a.mp3"), "a", "MP3", 1, 1.0, nc.ANALYZED, _analysis(Path("a.mp3"), 80.0, undo=2))
    text = nc.describe_row(row, 89.0, True)
    assert (text.volume, text.gain, text.applied) == ("80.0 dB", "0.0 dB", "-3.0 dB")
    assert (text.status, text.tone) == ("再調大會破音，維持原狀", "warning")
    text = nc.describe_row(row, 89.0, False)
    assert (text.gain, text.status, text.tone) == ("+9.0 dB", "待調整", "normal")
    row.analysis = replace(row.analysis, peak_db=-2.0)
    text = nc.describe_row(row, 89.0, True)
    assert (text.gain, text.status, text.tone) == ("+1.5 dB", "待調整（避免破音）", "warning")
    row.analysis = replace(row.analysis, volume_db=110.0, min_units=-3)
    assert nc.describe_row(row, 89.0, False).status == "待調整（已達可調範圍）"
    row.analysis, row.state = replace(row.analysis, min_units=0), nc.DONE
    assert nc.describe_row(row, 89.0, False).status == "已達可調範圍"
    row.state, row.message, row.analysis = nc.ERROR, "失敗原因", None
    assert nc.describe_row(row, 89.0, True) == nc.RowText("a", "MP3", "", "", "", "失敗原因", "danger")


def test_format_gain_has_no_negative_zero():
    assert nc.format_gain(-0.01) == "0.0 dB"


def test_core_does_not_import_gui_or_tk():
    root = Path(nc.__file__).resolve().parents[1]
    names = ["core/mp3_gain.py", "core/opus_gain.py", "core/loudness.py", "core/volume_normalizer.py"]
    for name in names:
        source = (root / name).read_text(encoding="utf-8")
        assert "ytdlp_gui.gui" not in source and "tkinter" not in source
    source = Path(nc.__file__).read_text(encoding="utf-8")
    assert "import tkinter" not in source and "import customtkinter" not in source


def test_tracker_is_looked_up_at_call_time(process_tracker_instance):
    assert process_tracker.tracker is process_tracker_instance


# ---- confirmation dialogs (no window: the methods only touch the attributes given here) ----


APPLY = ("_on_apply", "音量標準化", "不重新編碼", "改回調整前")
UNDO = ("_on_undo", "還原音量", "改回調整前", "不重新編碼")


def _press(method, count, pending, answer):
    from ytdlp_gui.gui.components.normalize_view import NormalizeView

    asked, done = [], []
    view = types.SimpleNamespace(
        controller=types.SimpleNamespace(
            summary=lambda: types.SimpleNamespace(to_adjust=count, can_undo=count),
            apply=lambda: done.append("_on_apply"),
            undo=lambda: done.append("_on_undo"),
        ),
        _pending_count=lambda: pending,
        _sync=lambda: None,
        ask_yes_no=lambda *args: (asked.append(args), answer)[1],
    )
    getattr(NormalizeView, method)(view)
    return asked, done, view._notice


@pytest.mark.parametrize("count, pending", [(3, 0), (3, 2), (0, 2)])
@pytest.mark.parametrize("answer", [False, True])
@pytest.mark.parametrize("method, title, own, other", [APPLY, UNDO])
def test_confirmation_warns_about_antivirus(method, title, own, other, answer, count, pending):
    [(shown_title, message)], done, notice = _press(method, count, pending, answer)
    assert shown_title == title and notice == ""
    assert "直接改寫" in message and own in message and other not in message
    assert ("3 首" in message) == (count == 3) and ("2 首" in message) == (pending == 2)
    for text in ("防毒軟體", "PC-cillin", "EasyMusicDL.exe", "加入信任的程式", "重新開啟", "不會損壞", "仍可還原"):
        assert text in message
    assert done == ([method] if answer else [])


@pytest.mark.parametrize("method, notice", [("_on_apply", "沒有需要調整的歌曲"), ("_on_undo", "沒有可還原的歌曲")])
def test_nothing_to_do_asks_nothing(method, notice):
    assert _press(method, 0, 0, True) == ([], [], notice)
