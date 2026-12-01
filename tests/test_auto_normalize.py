# -*- coding: utf-8 -*-
"""Automatic normalization of downloads (M24). No real engine; the song stays in its task folder."""

import json
import threading
import time
from pathlib import Path

import pytest

from ytdlp_gui.core import auto_normalize, process_tracker, volume_normalizer, ytdlp_wrapper
from ytdlp_gui.core.auto_normalize import NOTE_INTERRUPTED, NOTE_PREFIX, normalize_download, target_from
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.process_tracker import ProcessCancelled
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.gui.queue_view_model import build_card_model

URL = "https://www.youtube.com/watch?v=abcdefghijk"


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class FakeCore:
    """Stands in for measuring and rewriting."""

    def __init__(self, monkeypatch):
        self.analyzed, self.applied = [], []
        self.volume, self.peak, self.note = 80.0, -20.0, ""
        self.error = None
        self.gate = None
        self.at_once = self.most_at_once = 0
        monkeypatch.setattr(volume_normalizer, "analyze_file", self.analyze)
        monkeypatch.setattr(volume_normalizer, "apply_gain", self.apply)

    def analyze(self, path, cancel_event=None):
        self.at_once += 1
        self.most_at_once = max(self.most_at_once, self.at_once)
        try:
            self.analyzed.append(Path(path))
            while self.gate is not None and not self.gate.wait(0.01):
                if cancel_event is not None and cancel_event.is_set():
                    raise ProcessCancelled("x")
            if self.error:
                raise self.error
            stamp = volume_normalizer.FileStamp(1, 1)
            if self.note:
                return volume_normalizer.Analysis(path, stamp, self.volume, self.peak, note=self.note)
            return volume_normalizer.Analysis(path, stamp, self.volume, self.peak, 1.5, -50, 50, 0)
        finally:
            self.at_once -= 1

    def apply(self, analysis, units, cancel_event=None):
        self.applied.append((analysis.path, units))
        analysis.path.write_bytes(b"adjusted")


@pytest.fixture
def core(monkeypatch):
    monkeypatch.setattr(auto_normalize, "AVAILABLE", True)
    return FakeCore(monkeypatch)


@pytest.fixture
def settings():
    s = SettingsManager()
    s.set("auto_normalize", True)
    return s


@pytest.fixture
def song(tmp_path):
    path = tmp_path / "song.mp3"
    path.write_bytes(b"original")
    return path


# ---- one file -------------------------------------------------------------------------------------------


def test_adjusts_to_the_target_of_the_volume_page(core, settings, song):
    settings.set("normalize_target_db", 92)
    assert normalize_download(song, settings) == ""
    assert core.applied == [(song, 8)]  # 12 dB in steps of 1.5


def test_clipping_prevention_follows_the_volume_page(core, settings, song):
    core.peak = -4.0
    normalize_download(song, settings)
    settings.set("normalize_prevent_clipping", False)
    normalize_download(song, settings)
    assert core.applied[0][1] < core.applied[1][1] == 6


@pytest.mark.parametrize("value", [None, "x", float("nan"), 0, 79, 101, float("inf"), [1]])
def test_unusable_target_is_the_default(settings, value):
    settings.set("normalize_target_db", value)
    assert target_from(settings) == 89.0


@pytest.mark.parametrize(
    "error, note",
    [
        (GainError("檔案結構異常，無法安全調整"), f"{NOTE_PREFIX}：檔案結構異常，無法安全調整"),
        (OSError("C:\\secret path"), NOTE_PREFIX),
        (MemoryError(), NOTE_PREFIX),
    ],
)
def test_failure_becomes_a_note_and_leaves_the_song(core, settings, song, error, note):
    core.error = error
    assert normalize_download(song, settings) == note
    assert song.read_bytes() == b"original"


def test_m4a_is_only_noted(core, settings, song):
    core.note = volume_normalizer.MSG_M4A
    assert normalize_download(song, settings) == f"{NOTE_PREFIX}：{volume_normalizer.MSG_M4A}"
    assert core.applied == []


def test_one_song_at_a_time(core, settings, tmp_path):
    paths = [tmp_path / f"{i}.mp3" for i in range(4)]
    for p in paths:
        p.write_bytes(b"x")
    core.gate = threading.Event()
    threads = [threading.Thread(target=normalize_download, args=(p, settings)) for p in paths]
    for t in threads:
        t.start()
    time.sleep(0.2)
    core.gate.set()
    for t in threads:
        t.join(5)
    assert len(core.applied) == 4 and core.most_at_once == 1


def test_waiting_for_its_turn_can_be_cancelled_and_the_slot_is_returned(core, settings, song):
    core.gate = threading.Event()
    first = threading.Thread(target=normalize_download, args=(song, settings))
    first.start()
    assert wait_for(lambda: core.analyzed)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProcessCancelled):
        normalize_download(song, settings, cancel)
    core.gate.set()
    first.join(5)
    core.error = RuntimeError("x")
    normalize_download(song, settings)
    core.error = None
    assert normalize_download(song, settings) == "", "the slot was not returned after a failure"


# ---- in the download ---------------------------------------------------------------------------------------


@pytest.fixture
def manager(settings, monkeypatch):
    m = DownloadManager(settings)
    monkeypatch.setattr(m.info_fetcher, "submit", lambda i: None)

    def download(url, output, spec, extra_args=None, progress_callback=None, **kwargs):
        home = Path(next(a for a in extra_args if a.startswith("home:"))[5:])
        (home / "Song.mp3").write_bytes(b"original")
        progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(home / "Song.mp3"), "cover_embedded": False})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", download)
    yield m
    m.stop_all_downloads()


def add(manager, cover=False):
    [item_id] = manager.add_batch_downloads([URL], audio_format="mp3_320", embed_thumbnail=cover)
    return manager.get_download_item(item_id)


def finished(manager, item):
    assert wait_for(lambda: item.id not in manager.active_downloads)
    return item


def saved(manager):
    for _ in range(50):
        try:
            return json.loads(manager.queue_file.read_text(encoding="utf-8"))
        except PermissionError:
            time.sleep(0.02)  # being replaced right now


@pytest.mark.parametrize("value", [False, None, "true", 1, "yes"])
def test_off_unless_turned_on(manager, core, settings, value):
    settings.set("auto_normalize", value)
    item = finished(manager, add(manager))
    assert item.status == DownloadStatus.COMPLETED and core.analyzed == [] and item.status_note == ""


def test_not_offered_means_off_even_when_the_setting_is_on(manager, core, settings, monkeypatch):
    monkeypatch.setattr(auto_normalize, "AVAILABLE", False)
    item = finished(manager, add(manager))
    assert item.status == DownloadStatus.COMPLETED and core.analyzed == []


def test_it_is_not_offered():
    """Switching it on is the decision of the user (see the M24 specification)."""
    source = Path(auto_normalize.__file__).read_text(encoding="utf-8")
    assert "\nAVAILABLE = False\n" in source and source.count("AVAILABLE =") == 1


def test_nothing_is_adjusted_when_the_mark_cannot_be_saved(manager, core, settings, monkeypatch):
    real = manager._write_json_with_timeout

    def write(path, data, *rest):
        if any(d.get("normalizing") for d in data):
            return type(real(path, data, *rest))("error", OSError("disk full"))
        return real(path, data, *rest)

    monkeypatch.setattr(manager, "_write_json_with_timeout", write)
    item = finished(manager, add(manager))
    assert item.status == DownloadStatus.COMPLETED and core.analyzed == []
    assert item.status_note == auto_normalize.NOTE_PREFIX


def test_off_by_default():
    assert SettingsManager().get("auto_normalize", False) is False


def test_adjusted_in_the_task_folder_before_it_is_moved(manager, core, settings):
    downloads = Path(settings.get_output_directory())
    existing = downloads / "Song.mp3"
    existing.write_bytes(b"mine")
    item = finished(manager, add(manager))
    assert item.status == DownloadStatus.COMPLETED and item.status_note == ""
    [path] = core.analyzed
    assert path.parent.name.startswith(".ezdl-") and path.parent.parent == downloads
    assert existing.read_bytes() == b"mine" and Path(item.saved_filepath).read_bytes() == b"adjusted"
    assert Path(item.saved_filepath).name == "Song (2).mp3"
    assert not item.normalizing and wait_for(lambda: saved(manager)[0]["status"] == "completed")
    assert saved(manager)[0]["normalizing"] is False


def test_failure_never_fails_the_download(manager, core):
    core.error = GainError("不支援")
    item = finished(manager, add(manager))
    assert item.status == DownloadStatus.COMPLETED and Path(item.saved_filepath).read_bytes() == b"original"
    assert item.status_note == f"{NOTE_PREFIX}：不支援"


def test_both_notes_are_shown(manager, core):
    core.error = GainError("不支援")
    item = finished(manager, add(manager, cover=True))
    assert item.status_note == f"封面未嵌入；{NOTE_PREFIX}：不支援"


def test_state_is_on_disk_before_the_file_is_touched(manager, core):
    core.gate = threading.Event()
    item = add(manager)
    assert wait_for(lambda: core.analyzed)
    [entry] = saved(manager)
    assert entry["normalizing"] is True and entry["status"] == "downloading"
    assert build_card_model(item).status_text == "調整音量"
    core.gate.set()
    finished(manager, item)


def test_song_interrupted_while_it_was_adjusted_is_not_adjusted_again(manager, core, settings, tmp_path, monkeypatch):
    """What is left after the program was killed in the middle: download it, but leave the volume alone."""
    core.gate = threading.Event()
    item = add(manager)
    assert wait_for(lambda: core.analyzed)
    on_disk = manager.queue_file.read_text(encoding="utf-8")
    core.gate.set()
    finished(manager, item)
    manager.stop_all_downloads()
    manager.queue_file.write_text(on_disk, encoding="utf-8")
    process_tracker.tracker = process_tracker.ProcessTracker()
    core.analyzed.clear()

    again = DownloadManager(settings)
    monkeypatch.setattr(again.info_fetcher, "submit", lambda i: None)
    [restored] = again.get_queue()
    assert restored.status == DownloadStatus.PENDING and restored.skip_normalize and not restored.normalizing
    again.start()
    finished(again, restored)
    assert restored.status == DownloadStatus.COMPLETED and core.analyzed == []
    assert restored.status_note == NOTE_INTERRUPTED
    # Other songs are adjusted as usual
    [other_id] = again.add_batch_downloads(["https://www.youtube.com/watch?v=bbbbbbbbbbb"], audio_format="mp3_320")
    finished(again, again.get_download_item(other_id))
    assert len(core.analyzed) == 1
    again.stop_all_downloads()


@pytest.mark.parametrize("how", ["stop", "pause", "remove"])
def test_orderly_interruption_leaves_no_marker_and_no_file(manager, core, settings, how):
    core.gate = threading.Event()
    item = add(manager)
    assert wait_for(lambda: core.analyzed)
    started = time.monotonic()
    if how == "remove":
        manager.remove_download(item.id)
    elif how == "stop":
        manager.stop_all_downloads()
    else:
        manager.pause_for_maintenance()
    assert time.monotonic() - started < 3
    finished(manager, item)
    assert not item.normalizing and core.applied == []
    wait_for(lambda: not any(e["normalizing"] for e in saved(manager)), 3)
    entries = [e for e in saved(manager) if e["id"] == item.id]
    assert all(not e["normalizing"] and not e["skip_normalize"] for e in entries)
    assert [p.name for p in Path(settings.get_output_directory()).iterdir() if p.suffix == ".mp3"] == []
    if how == "pause":
        core.gate.set()
        manager.resume_after_maintenance()
        assert wait_for(lambda: item.status == DownloadStatus.COMPLETED)
        assert core.applied and item.status_note == ""


def test_old_queue_file_without_the_new_fields_can_be_loaded(settings):
    path = settings.settings_dir / "download_queue.json"
    path.write_text(json.dumps([{"id": "a", "url": URL, "title": "t", "status": "pending"}]), encoding="utf-8")
    m = DownloadManager(settings)
    [item] = m.get_queue()
    assert not item.normalizing and not item.skip_normalize
    m.stop_all_downloads()


@pytest.mark.parametrize("stage, text", [("normalizing", "調整音量"), ("converting", "轉檔中")])
def test_card_text(stage, text):
    item = DownloadItem(url=URL, status=DownloadStatus.DOWNLOADING, stage=stage)
    assert build_card_model(item).status_text == text
    assert auto_normalize.NOTE_PREFIX in NOTE_INTERRUPTED
