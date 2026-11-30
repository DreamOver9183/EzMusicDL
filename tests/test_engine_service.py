# -*- coding: utf-8 -*-
"""Background engine check, installation and update (M17). No network, no real engine."""

import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from ytdlp_gui.core import binary_manager, engine_service, process_tracker, ytdlp_folder
from ytdlp_gui.core.binary_manager import ENGINE_FILES, BootstrapReport, ChecksumError, EngineCancelled
from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
from ytdlp_gui.core.engine_service import (
    CHECKING,
    DOWNLOADING,
    PARTIAL,
    READY,
    UNAVAILABLE,
    EngineService,
)
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.gui.components.engine_banner import describe_banner
from ytdlp_gui.gui.workbench_controller import WorkbenchController
from ytdlp_gui.utils import paths

BIG = 1_000_000


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class FakeEngines:
    """Stands in for running and downloading the engines; the files in bin/ are real."""

    def __init__(self, monkeypatch):
        self.bin = paths.get_bin_dir()
        self.runs = []
        self.broken = set()
        self.latest = None
        self.latest_calls = 0
        self.downloads = []
        self.fail_downloads = set()
        self.gate = None  # an Event: downloads wait for it (or for cancellation)
        self.check_gate = None
        self.on_run = None
        monkeypatch.setattr(binary_manager, "_run_version_cmd", self.run)
        monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", self.fetch_latest)
        monkeypatch.setattr(binary_manager, "_resolve_latest_tag", lambda repo, **k: None)
        # These tests are about the single file; the folder build has its own file of tests
        monkeypatch.setattr(ytdlp_folder, "stage", self.no_folder_build)
        monkeypatch.setattr(binary_manager, "_download_ytdlp_to", self.download_ytdlp)
        monkeypatch.setattr(binary_manager, "_download_and_extract_ffmpeg", self.download_ffmpeg)
        monkeypatch.setattr(binary_manager, "_download_and_extract_deno", self.download_deno)

    def no_folder_build(self, base_url, cancel=None, progress=None):
        raise ChecksumError("not published")

    def put(self, *names, version="2026.01.01"):
        for name in names or ENGINE_FILES:
            (self.bin / name).write_bytes(f"{name}|{version}|".encode() + b"x" * BIG)

    def run(self, path, version_flag="-version", cancel=None):
        self.runs.append(path.name)
        if self.on_run is not None:
            self.on_run(path)
        if self.check_gate is not None:
            while not self.check_gate.wait(0.01):
                if cancel is not None and cancel.is_set():
                    return None
        if not path.exists() or path.name in self.broken:
            return None
        version = path.read_bytes()[:80].split(b"|")[1].decode()
        if path.name.startswith("ff"):
            return f"{path.stem} version {version} Copyright"
        return f"deno {version}" if path.name == "deno.exe" else version

    def fetch_latest(self, timeout=6):
        self.latest_calls += 1
        return self.latest

    def _pause(self, cancel):
        while self.gate is not None and not self.gate.wait(0.01):
            if cancel is not None and cancel.is_set():
                raise EngineCancelled()
        if cancel is not None and cancel.is_set():
            raise EngineCancelled()

    def download_ytdlp(self, base_url, target, cancel=None, progress=None):
        self.downloads.append(target.name)
        self._pause(cancel)
        if "yt-dlp.exe" in self.fail_downloads:
            raise ChecksumError("mismatch")
        version = self.latest or "2026.02.02"
        target.write_bytes(f"yt-dlp.exe|{version}|".encode() + b"y" * BIG)
        self.broken.discard("yt-dlp.exe")
        return version

    def download_ffmpeg(self, bin_dir, report, cancel=None):
        self.downloads.append("ffmpeg")
        self._pause(cancel)
        if "ffmpeg" in self.fail_downloads:
            return False
        self.put("ffmpeg.exe", "ffprobe.exe", version="7.0")
        return True

    def download_deno(self, bin_dir, report, cancel=None):
        self.downloads.append("deno")
        self._pause(cancel)
        if "deno" in self.fail_downloads:
            return False
        self.put("deno.exe", version="2.0")
        return True


@pytest.fixture
def fake(monkeypatch):
    return FakeEngines(monkeypatch)


@pytest.fixture
def make_service(monkeypatch):
    monkeypatch.setattr(engine_service, "APPLY_RETRY_S", 0.02)
    services = []

    def make(**kwargs):
        service = EngineService(**kwargs)
        services.append(service)
        return service

    yield make
    for service in services:
        service.shutdown()
        assert wait_for(lambda: not service._running), "the engine thread did not stop"


def finish(service):
    assert wait_for(lambda: not service._running), service.snapshot()
    return service.snapshot()


def run(service):
    service.start()
    return finish(service)


# ---- check -----------------------------------------------------------------------------------


def test_first_check_runs_every_engine_once(fake, make_service):
    fake.put()
    snap = run(make_service())
    assert snap.phase == READY and snap.can_parse and snap.can_download and not snap.busy
    assert sorted(fake.runs) == sorted(ENGINE_FILES)
    assert snap.report.ytdlp_version == "2026.01.01" and snap.report.ffmpeg_version == "2026.01.01"
    assert fake.downloads == []


def test_unchanged_engines_are_not_run_again(fake, make_service):
    fake.put()
    run(make_service())
    fake.runs.clear()
    snap = run(make_service())
    assert fake.runs == []
    assert snap.phase == READY and snap.report.ytdlp_version == "2026.01.01"
    assert snap.report.deno_version == "deno 2026.01.01"


def _touch(fake):
    os.utime(fake.bin / "ffmpeg.exe", ns=(1, 1))


def _same_time_other_size(fake):
    path = fake.bin / "deno.exe"
    stamp = path.stat().st_mtime_ns
    path.write_bytes(path.read_bytes() + b"x")
    os.utime(path, ns=(stamp, stamp))


@pytest.mark.parametrize(
    "change",
    [
        lambda fake: (fake.bin / "yt-dlp.exe").write_bytes(b"yt-dlp.exe|9|" + b"z" * (BIG + 5)),
        _touch,
        _same_time_other_size,
        lambda fake: (paths.get_data_dir() / "engine_state.json").write_text("{broken", encoding="utf-8"),
        lambda fake: (paths.get_data_dir() / "engine_state.json").write_text("[1]", encoding="utf-8"),
        lambda fake: (paths.get_data_dir() / "engine_state.json").write_text(
            '{"version": 1, "engines": {"yt-dlp.exe": 5}}', encoding="utf-8"
        ),
        lambda fake: (paths.get_data_dir() / "engine_state.json").unlink(),
    ],
    ids=["both", "mtime", "size", "broken-json", "wrong-type", "wrong-entry", "missing"],
)
def test_any_change_causes_a_full_check(fake, make_service, change):
    fake.put()
    run(make_service())
    change(fake)
    fake.runs.clear()
    assert run(make_service()).phase == READY
    assert sorted(fake.runs) == sorted(ENGINE_FILES)


def test_an_engine_that_failed_is_never_trusted(fake, make_service):
    fake.put()
    fake.broken.add("yt-dlp.exe")
    fake.fail_downloads.add("yt-dlp.exe")
    assert run(make_service()).phase == UNAVAILABLE
    fake.runs.clear()
    run(make_service())
    assert "yt-dlp.exe" in fake.runs


def test_unwritable_state_file_only_costs_the_next_check(fake, make_service, monkeypatch):
    fake.put()
    monkeypatch.setattr(
        engine_service, "replace_file", lambda *a: (_ for _ in ()).throw(PermissionError("in use"))
    )
    assert run(make_service()).phase == READY
    assert [p.name for p in paths.get_data_dir().iterdir() if "engine_state" in p.name] == []


def test_versions_are_checked_at_the_same_time(fake, make_service):
    fake.put()
    barrier = threading.Barrier(4, timeout=5)
    fake.on_run = lambda path: barrier.wait()
    assert run(make_service()).phase == READY


# ---- installation ------------------------------------------------------------------------------


def test_everything_missing_is_installed(fake, make_service):
    service = make_service()
    seen = []
    service.add_listener(lambda: seen.append(service.snapshot()))
    snap = run(service)
    assert fake.downloads == ["yt-dlp.exe", "ffmpeg", "deno"]
    assert snap.phase == READY and snap.error == "" and not snap.busy
    # Search opens as soon as yt-dlp works, while FFmpeg is still being fetched
    assert any(s.can_parse and not s.can_download and s.phase == DOWNLOADING for s in seen)
    fake.runs.clear()
    run(make_service())
    assert fake.runs == []


def test_only_the_missing_engine_is_downloaded(fake, make_service):
    fake.put("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe")
    service = make_service()
    phases = []
    service.add_listener(lambda: phases.append(service.snapshot()))
    assert run(service).phase == READY
    assert fake.downloads == ["deno"]
    # Deno is optional: nothing the user can do is taken away while it is fetched
    assert all(s.can_download and s.phase == READY for s in phases)


def test_ytdlp_download_failure_keeps_the_program_usable(fake, make_service):
    fake.fail_downloads.add("yt-dlp.exe")
    snap = run(make_service())
    assert snap.phase == UNAVAILABLE and not snap.can_parse and not snap.can_download
    assert snap.error == engine_service.ERR_YTDLP
    assert fake.downloads[:2] == ["yt-dlp.exe", "yt-dlp.exe"]  # stable, then nightly


def test_ffmpeg_failure_still_allows_searching(fake, make_service):
    fake.fail_downloads.add("ffmpeg")
    snap = run(make_service())
    assert snap.phase == PARTIAL and snap.can_parse and not snap.can_download
    assert snap.error == engine_service.ERR_FFMPEG


def test_retry_after_a_failure(fake, make_service):
    fake.fail_downloads.add("ffmpeg")
    service = make_service()
    run(service)
    fake.fail_downloads.clear()
    service.retry()
    assert service.snapshot().error == ""
    assert finish(service).phase == READY


def test_cancelling_the_first_download(fake, make_service):
    fake.gate = threading.Event()
    service = make_service()
    service.start()
    assert wait_for(lambda: fake.downloads)
    service.cancel_download()
    snap = finish(service)
    assert snap.phase == UNAVAILABLE and snap.error == engine_service.ERR_CANCELLED
    fake.gate.set()
    service.retry()
    assert finish(service).phase == READY


def test_unexpected_error_does_not_end_the_service(fake, make_service, monkeypatch):
    service = make_service()
    real = service._run_job
    monkeypatch.setattr(service, "_run_job", lambda *a: 1 / 0)
    snap = run(service)
    assert snap.phase == UNAVAILABLE and snap.error == engine_service.ERR_UNEXPECTED
    monkeypatch.setattr(service, "_run_job", real)
    service.retry()
    assert finish(service).phase == READY


# ---- update ------------------------------------------------------------------------------------


def test_new_version_is_downloaded_in_the_background_and_swapped_in(fake, make_service):
    fake.put()
    fake.latest = "2026.05.05"
    service = make_service()
    phases = []
    service.add_listener(lambda: phases.append(service.snapshot()))
    snap = run(service)
    assert fake.downloads == [binary_manager.YTDLP_PENDING_NAME]
    assert snap.report.ytdlp_version == "2026.05.05"
    assert not binary_manager.pending_update_path().exists()
    assert all(s.can_download for s in phases), "an update must not interrupt the user"


def test_update_waits_until_no_engine_is_running(fake, make_service):
    fake.put()
    fake.latest = "2026.05.05"
    busy = process_tracker.tracker.spawn(
        [sys.executable, "-c", "import time; time.sleep(60)"], group="download"
    )
    try:
        service = make_service()
        service.start()
        assert wait_for(lambda: binary_manager.pending_update_path().exists())
        time.sleep(0.3)
        assert fake.run(fake.bin / "yt-dlp.exe") == "2026.01.01"
        assert service.snapshot().can_download
    finally:
        process_tracker.kill_process_tree(busy)
        process_tracker.tracker.release(busy)
    assert finish(service).report.ytdlp_version == "2026.05.05"


def test_pending_update_is_applied_before_anything_else_at_the_next_start(fake, make_service):
    fake.put()
    run(make_service())
    binary_manager.pending_update_path().write_bytes(b"yt-dlp.exe|2026.06.06|" + b"p" * BIG)
    service = make_service()
    seen = []
    service.add_listener(lambda: seen.append(service.snapshot()))
    run(service)
    usable = [s.report.ytdlp_version for s in seen if s.can_parse]
    assert usable and set(usable) == {"2026.06.06"}


def test_update_file_stays_while_an_engine_is_running(fake):
    fake.put()
    pending = binary_manager.pending_update_path()
    pending.write_bytes(b"yt-dlp.exe|2026.06.06|" + b"p" * BIG)
    busy = process_tracker.tracker.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="download")
    try:
        assert not binary_manager.apply_pending_update()
        assert pending.exists() and fake.run(fake.bin / "yt-dlp.exe") == "2026.01.01"
    finally:
        process_tracker.kill_process_tree(busy)
        process_tracker.tracker.release(busy)
    assert binary_manager.apply_pending_update() and not pending.exists()


def test_invalid_pending_update_is_discarded(fake, make_service):
    fake.put()
    binary_manager.pending_update_path().write_bytes(b"truncated")
    snap = run(make_service())
    assert snap.report.ytdlp_version == "2026.01.01" and not binary_manager.pending_update_path().exists()


def test_failed_update_download_keeps_the_working_engine(fake, make_service):
    fake.put()
    fake.latest = "2026.05.05"
    fake.fail_downloads.add("yt-dlp.exe")
    snap = run(make_service())
    assert snap.phase == READY and snap.report.ytdlp_version == "2026.01.01" and snap.error == ""


@pytest.mark.parametrize(
    "hours, expected", [(11.9, 1), (12.1, 2), (-5, 2)], ids=["within", "after", "clock-set-back"]
)
def test_update_check_interval(fake, make_service, hours, expected):
    fake.put()
    fake.latest = "2026.01.01"
    now = [1_800_000_000.0]
    run(make_service(clock=lambda: now[0]))
    now[0] += hours * 3600
    run(make_service(clock=lambda: now[0]))
    assert fake.latest_calls == expected


def test_offline_check_is_tried_again_at_the_next_start(fake, make_service):
    fake.put()
    run(make_service())
    run(make_service())
    assert fake.latest_calls == 2


# ---- repair, broken engine, shutdown -------------------------------------------------------------


def test_repair_cancels_the_background_job_and_replaces_its_result(fake, make_service, tmp_path):
    fake.gate = threading.Event()
    service = make_service()
    service.start()
    assert wait_for(lambda: fake.downloads)
    # The gate stays closed: only cancelling lets the background job end
    fake.put()
    report = service.repair(downloads_dir=tmp_path)
    assert report.ok and service.snapshot().report is report and service.snapshot().phase == READY
    assert finish(service).phase == READY


def test_only_one_job_touches_the_engines_at_a_time(fake, make_service, tmp_path, monkeypatch):
    fake.put()
    inside, overlaps = [], []
    real = binary_manager.check_versions

    def check(cancel=None):
        inside.append(1)
        if len(inside) > 1:
            overlaps.append(1)
        time.sleep(0.05)
        result = real(cancel)
        inside.pop()
        return result

    monkeypatch.setattr(binary_manager, "check_versions", check)
    service = make_service()
    service.start()
    threads = [threading.Thread(target=service.repair, kwargs={"downloads_dir": tmp_path}) for _ in range(2)]
    for t in threads:
        t.start()
    for _ in range(3):
        service.retry()
    for t in threads:
        t.join(20)
    finish(service)
    assert overlaps == []


def test_retry_during_a_running_check_runs_again(fake, make_service):
    fake.put()
    fake.check_gate = threading.Event()
    service = make_service()
    service.start()
    assert wait_for(lambda: len(fake.runs) == 4)
    service.retry()
    fake.check_gate.set()
    finish(service)
    assert len(fake.runs) == 8


def test_nothing_is_reported_after_shutdown(make_service):
    service = make_service()
    calls = []
    service.add_listener(lambda: calls.append(1))
    service.set_folder_problem("before")
    assert calls == [1]
    service.shutdown()
    service.set_folder_problem("after")
    assert calls == [1] and service.snapshot().folder_problem == "before"


def test_broken_engine_is_repaired_once_per_session(fake, make_service):
    fake.put()
    service = make_service()
    run(service)
    fake.broken.add("yt-dlp.exe")
    service.report_broken("[WinError 193]")
    snap = finish(service)
    assert fake.downloads == ["yt-dlp.exe"] and snap.phase == READY
    fake.runs.clear()
    service.report_broken("[WinError 193]")
    assert finish(service).phase == READY and fake.runs == []


@pytest.mark.parametrize(
    "text, expected",
    [
        ("[WinError 193] %1 不是正確的 Win32 應用程式。", True),
        ("[WinError 2] 系統找不到指定的檔案。", True),
        ("[WinError 225] virus", True),
        ("[PYI-1234:ERROR] Failed to extract entry", True),
        ("Could not load PyInstaller's embedded PKG archive", True),
        ("ERROR: unable to open for writing: [WinError 5] Access is denied", False),
        ("ERROR: [youtube] Video unavailable", False),
        ("[WinError 10060] timed out", False),
        ("", False),
    ],
)
def test_broken_engine_detection(text, expected, monkeypatch):
    from ytdlp_gui.core import ytdlp_wrapper

    calls = []
    monkeypatch.setattr(binary_manager, "on_engine_failure", calls.append)
    ytdlp_wrapper._report_broken_engine(text)
    assert bool(calls) == expected


def test_missing_engine_is_reported_and_nothing_on_path_is_used(original_wrapper_functions, monkeypatch, tmp_path):
    from ytdlp_gui.core import ytdlp_wrapper

    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "yt-dlp.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PATH", str(other))
    assert Path(ytdlp_wrapper.find_ytdlp()) == paths.get_bin_dir() / "yt-dlp.exe"
    calls = []
    monkeypatch.setattr(binary_manager, "on_engine_failure", calls.append)
    assert original_wrapper_functions.search_youtube("song") == []
    assert len(calls) == 1 and "[WinError 2]" in calls[0]


@pytest.mark.parametrize("where", ["check", "download"])
def test_shutdown_during_work_is_immediate_and_silent(fake, make_service, where):
    gate = threading.Event()
    if where == "check":
        fake.put()
        fake.check_gate = gate
    else:
        fake.gate = gate
    service = make_service()
    changes = []
    service.add_listener(lambda: changes.append(1))
    service.start()
    assert wait_for(lambda: fake.runs if where == "check" else fake.downloads)
    started = time.monotonic()
    service.shutdown()
    assert time.monotonic() - started < 0.2
    del changes[:]
    assert wait_for(lambda: not service._running, 2)
    assert changes == []
    service.start()
    service.retry()
    assert not service._running


def test_shutdown_ends_a_running_version_command(app_root, process_tracker_instance):
    script = paths.get_bin_dir() / "slow.py"
    script.write_text("import time; time.sleep(60)", encoding="utf-8")
    cancel = threading.Event()
    result = []

    def check():
        result.append(binary_manager._run_version_cmd(Path(sys.executable), str(script), cancel))

    thread = threading.Thread(target=check, daemon=True)
    thread.start()
    assert wait_for(lambda: process_tracker_instance._active)
    [proc] = list(process_tracker_instance._active)
    process_tracker_instance.cancel(cancel)
    thread.join(5)
    assert not thread.is_alive() and result == [None] and proc.poll() is not None


def test_version_command_works_during_maintenance(process_tracker_instance):
    process_tracker_instance.begin_maintenance()
    assert binary_manager._run_version_cmd(Path(sys.executable), "--version").startswith("Python")
    with pytest.raises(process_tracker.ProcessCancelled):
        process_tracker_instance.spawn([sys.executable, "--version"], group="download")
    assert not process_tracker_instance._active


# ---- process tracker -----------------------------------------------------------------------------


def test_nothing_can_start_while_the_engine_is_replaced(process_tracker_instance):
    order = []
    inside = threading.Event()

    def replace_engine():
        inside.set()
        time.sleep(0.3)
        order.append("replaced")

    def start():
        inside.wait(5)
        proc = process_tracker_instance.spawn([sys.executable, "-c", ""], group="download")
        order.append("started")
        proc.wait()
        process_tracker_instance.release(proc)

    thread = threading.Thread(target=start)
    thread.start()
    assert process_tracker_instance.run_when_idle(replace_engine)
    thread.join(10)
    assert order == ["replaced", "started"]


def test_run_when_idle_for_groups_refuses_while_closing(process_tracker_instance):
    process_tracker_instance.shutdown()
    assert not process_tracker_instance.run_when_idle(lambda: pytest.fail("must not run"), groups=())


def test_run_when_idle_refuses_while_busy_or_closing(process_tracker_instance):
    proc = process_tracker_instance.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="x")
    assert not process_tracker_instance.run_when_idle(lambda: pytest.fail("must not run"))
    process_tracker_instance.shutdown()
    assert proc.poll() is not None
    assert not process_tracker_instance.run_when_idle(lambda: pytest.fail("must not run"))


def test_shutdown_is_visible_while_a_slow_program_is_being_started(process_tracker_instance, monkeypatch):
    starting, go_on = threading.Event(), threading.Event()
    real = subprocess.Popen

    def slow_popen(*args, **kwargs):
        starting.set()
        go_on.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(process_tracker.subprocess, "Popen", slow_popen)
    spawned = []
    thread = threading.Thread(
        target=lambda: spawned.append(
            process_tracker_instance.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="x")
        )
    )
    thread.start()
    assert starting.wait(5)
    closer = threading.Thread(target=process_tracker_instance.shutdown)
    closer.start()
    assert wait_for(lambda: process_tracker_instance.shutting_down, 1), "the window would wait for the antivirus"
    go_on.set()
    closer.join(10)
    thread.join(10)
    assert spawned and spawned[0].poll() is not None, "a process that was being started must be ended too"


# ---- waiting work ----------------------------------------------------------------------------------


def _queue_item(manager):
    [item_id] = manager.add_batch_downloads(["https://www.youtube.com/watch?v=abcdefghijk"])
    return item_id


def test_downloads_wait_for_the_engine_and_start_by_themselves(monkeypatch):
    manager = DownloadManager(SettingsManager())
    started = threading.Event()
    monkeypatch.setattr(manager, "_download_worker", lambda item, event=None: started.set())
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda item_id: None)
    ready = [False]
    manager.engine_gate = lambda: ready[0]
    events = []
    manager.add_listener(lambda event, item_id: events.append(event))
    item_id = _queue_item(manager)
    manager.start()
    assert not started.wait(0.2)
    assert manager.get_download_item(item_id).status == DownloadStatus.PENDING
    manager.on_engine_changed()
    assert not started.wait(0.2) and "engine" in events
    ready[0] = True
    manager.on_engine_changed()
    assert started.wait(5)
    manager.stop_all_downloads()


def test_engine_change_after_closing_does_nothing(monkeypatch):
    manager = DownloadManager(SettingsManager())
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda item_id: None)
    manager.engine_gate = lambda: False
    _queue_item(manager)
    manager.stop_all_downloads()
    events = []
    manager.add_listener(lambda event, item_id: events.append(event))
    manager.engine_gate = lambda: True
    monkeypatch.setattr(manager, "_download_worker", lambda *a: pytest.fail("started after closing"))
    manager.on_engine_changed()
    assert events == [] and not manager.active_downloads


def test_info_fetching_waits_for_yt_dlp(monkeypatch):
    from ytdlp_gui.core import ytdlp_wrapper

    asked = threading.Event()
    monkeypatch.setattr(ytdlp_wrapper, "extract_info", lambda *a, **k: asked.set() or {"title": "song"})
    manager = DownloadManager(SettingsManager())
    manager.engine_gate = lambda: False
    ready = [False]
    manager.parse_gate = lambda: ready[0]
    _queue_item(manager)
    assert not asked.wait(0.4)
    ready[0] = True
    assert asked.wait(5)
    manager.stop_all_downloads()


class Parsers:
    def __init__(self):
        self.calls = []

    def search(self, query):
        self.calls.append(query)
        return [{"title": query, "url": "https://www.youtube.com/watch?v=abcdefghijk"}], ""

    def playlist(self, url):
        raise AssertionError(url)


def _workbench():
    parsers = Parsers()
    controller = WorkbenchController(
        download_manager=None,
        settings_manager=None,
        parsers=parsers,
        run_in_thread=lambda fn: fn(),
        terminate_parse=lambda: None,
    )
    state = {"ready": False, "text": "準備中"}
    controller.engine_ready = lambda: state["ready"]
    controller.engine_wait_text = lambda: state["text"]
    return controller, parsers, state


def test_search_made_before_the_engine_is_ready_runs_by_itself():
    controller, parsers, state = _workbench()
    assert controller.submit("first") == "keyword"
    assert controller.phase == "loading" and controller.notice == "準備中" and controller.waiting_for_engine
    assert not controller.poll() and parsers.calls == []
    state["ready"] = True
    assert controller.poll()
    assert parsers.calls == ["first"] and controller.phase == "results" and controller.notice == ""
    controller.poll()
    assert parsers.calls == ["first"]


def test_only_the_newest_waiting_search_runs():
    controller, parsers, state = _workbench()
    controller.submit("first")
    controller.submit("second")
    state["ready"] = True
    controller.poll()
    assert parsers.calls == ["second"]


def test_wait_text_follows_the_engine_state():
    controller, _, state = _workbench()
    controller.submit("first")
    state["text"] = "下載失敗"
    assert controller.poll() and controller.notice == "下載失敗"


@pytest.mark.parametrize("end", ["block", "shutdown"])
def test_waiting_search_is_dropped(end):
    controller, parsers, state = _workbench()
    controller.submit("first")
    if end == "block":
        controller.set_blocked("維護中")
        assert controller.phase == "idle"
        controller.set_blocked(None)
    else:
        controller.shutdown()
    state["ready"] = True
    controller.poll()
    assert parsers.calls == []


# ---- banner --------------------------------------------------------------------------------------


def _snap(**kwargs):
    return engine_service.EngineSnapshot(**kwargs)


@pytest.mark.parametrize(
    "snap, visible, action",
    [
        (_snap(), False, ""),
        (_snap(phase=READY, can_parse=True, can_download=True), False, ""),
        (_snap(phase=READY, can_parse=True, can_download=True, busy=True, message="x"), False, ""),
        (_snap(phase=DOWNLOADING, message="正在下載 yt-dlp", progress=0.2, busy=True), True, "cancel"),
        (_snap(phase=UNAVAILABLE, error="缺少"), True, "retry"),
        (_snap(phase=PARTIAL, can_parse=True, error="缺少 FFmpeg"), True, "retry"),
        (_snap(phase=READY, can_parse=True, can_download=True, folder_problem="無法寫入"), True, "settings"),
        (_snap(phase=UNAVAILABLE, error="缺少", folder_problem="無法寫入"), True, "retry"),
    ],
)
def test_banner_state(snap, visible, action):
    state = describe_banner(snap)
    assert bool(state.text) == visible and state.action == action
    assert state.is_problem == bool(visible and action in ("retry", "settings"))


def test_unwritable_download_folder_is_reported_but_blocks_nothing(fake, make_service, monkeypatch, tmp_path):
    fake.put()
    folder = tmp_path / "music"
    folder.mkdir()
    monkeypatch.setattr(engine_service, "is_dir_writable", lambda p: Path(p) != folder)
    service = make_service(downloads_dir=lambda: str(folder))
    snap = run(service)
    assert snap.phase == READY and str(folder) in snap.folder_problem
    service.set_folder_problem("")
    assert service.snapshot().folder_problem == ""


def test_missing_download_folder_is_not_created(fake, make_service, tmp_path):
    fake.put()
    folder = tmp_path / "not yet"
    assert run(make_service(downloads_dir=lambda: str(folder))).folder_problem == ""
    assert not folder.exists()


def test_status_for_the_settings_page_never_runs_an_engine(fake, make_service):
    service = make_service()
    assert service.status_dict()["ytdlp"] == "檢查中..."
    fake.put(version="7.1")
    run(service)
    fake.runs.clear()
    status = service.status_dict()
    assert fake.runs == []
    assert status["ytdlp"] == "7.1" and status["ffmpeg"] == "7.1 (正常)" and status["deno"] == "7.1"


# ---- downloads: checksum, atomic replacement ---------------------------------------------------------


class Response(io.BytesIO):
    status = 200

    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}


@pytest.fixture
def web(monkeypatch):
    pages = {}
    asked = []

    def urlopen(request, timeout=None):
        url = request.full_url
        asked.append(url)
        if url not in pages:
            raise OSError("404")
        value = pages[url]
        return value() if callable(value) else Response(value)

    monkeypatch.setattr(binary_manager.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(binary_manager, "_resolve_latest_tag", lambda *a, **k: None)
    monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda *a, **k: "1.0")
    pages["asked"] = asked
    return pages


def sha(data):
    return hashlib.sha256(data).hexdigest()


BASE = "https://github.com/yt-dlp/yt-dlp/releases/download/1.0"
ENGINE = b"engine" * 200_000


def _publish_ytdlp(web, data=ENGINE, checksum=None):
    web[f"{BASE}/yt-dlp.exe"] = data
    other = sha(b"other")
    web[f"{BASE}/SHA2-256SUMS"] = (
        f"{other}  yt-dlp\n{checksum or sha(data)}  yt-dlp.exe\n{other}  yt-dlp_x86.exe\n".encode()
    )


def test_verified_ytdlp_is_installed(web):
    _publish_ytdlp(web)
    target = paths.get_bin_dir() / "yt-dlp.exe"
    assert binary_manager._download_ytdlp_to(BASE, target) == "1.0"
    assert target.read_bytes() == ENGINE
    assert [p.name for p in paths.get_bin_dir().iterdir()] == ["yt-dlp.exe"]


@pytest.mark.parametrize("problem", ["mismatch", "no-checksum", "not-listed", "truncated", "cannot-run"])
def test_unverified_ytdlp_never_replaces_the_working_one(web, problem, monkeypatch):
    target = paths.get_bin_dir() / "yt-dlp.exe"
    target.write_bytes(b"old")
    _publish_ytdlp(web, checksum=sha(b"something else") if problem == "mismatch" else None)
    if problem == "no-checksum":
        del web[f"{BASE}/SHA2-256SUMS"]
    elif problem == "not-listed":
        web[f"{BASE}/SHA2-256SUMS"] = f"{sha(ENGINE)}  yt-dlp_x86.exe\n".encode() * 2
    elif problem == "truncated":
        web[f"{BASE}/yt-dlp.exe"] = lambda: Response(ENGINE, length=len(ENGINE) + 1)
    elif problem == "cannot-run":
        monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda *a, **k: None)
    with pytest.raises(Exception):
        binary_manager._download_ytdlp_to(BASE, target)
    assert target.read_bytes() == b"old"
    assert [p.name for p in paths.get_bin_dir().iterdir()] == ["yt-dlp.exe"]


def test_engine_is_not_executed_before_its_checksum_is_verified(web, monkeypatch):
    _publish_ytdlp(web, checksum=sha(b"tampered"))
    monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda *a, **k: pytest.fail("executed"))
    with pytest.raises(ChecksumError):
        binary_manager._download_ytdlp_to(BASE, paths.get_bin_dir() / "yt-dlp.exe")


def test_cancelled_download_leaves_nothing(web):
    cancel = threading.Event()

    reads = []

    class Slow(Response):
        def read(self, size=-1):
            reads.append(1)
            cancel.set()
            return super().read(1000)

    _publish_ytdlp(web)
    web[f"{BASE}/yt-dlp.exe"] = lambda: Slow(ENGINE)
    with pytest.raises(EngineCancelled):
        binary_manager._download_ytdlp_to(BASE, paths.get_bin_dir() / "yt-dlp.exe", cancel=cancel)
    assert list(paths.get_bin_dir().iterdir()) == [] and len(reads) == 1


def _zip(**members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in members.items():
            archive.writestr(f"build/bin/{name}.exe", content)
    return data.getvalue()


def _publish_btbn(web, data, checksum=None):
    folder, name = binary_manager.FFMPEG_ZIP_BACKUP_URL.rsplit("/", 1)
    web[binary_manager.FFMPEG_ZIP_BACKUP_URL] = data
    web[f"{folder}/checksums.sha256"] = f"{checksum or sha(data)}  {name}\n{sha(b'o')}  other.zip\n".encode()


def _publish_gyan(web, data, checksum=None):
    web[binary_manager.FFMPEG_ZIP_URL] = data
    web[f"{binary_manager.FFMPEG_ZIP_URL}.sha256"] = (checksum or sha(data)).encode()


FF_OLD = {"ffmpeg.exe": b"old ffmpeg", "ffprobe.exe": b"old ffprobe"}


def _put_old_ffmpeg():
    for name, data in FF_OLD.items():
        (paths.get_bin_dir() / name).write_bytes(data)


def _bin():
    return {p.name: p.read_bytes() for p in paths.get_bin_dir().iterdir()}


def test_verified_ffmpeg_is_installed(web):
    data = _zip(ffmpeg=b"f" * BIG, ffprobe=b"p" * BIG, ffplay=b"q")
    _publish_btbn(web, data)
    _put_old_ffmpeg()
    assert binary_manager._download_and_extract_ffmpeg(paths.get_bin_dir(), lambda m, p: None)
    assert _bin() == {"ffmpeg.exe": b"f" * BIG, "ffprobe.exe": b"p" * BIG}


def test_ffmpeg_mismatch_is_tried_again_then_the_other_source_is_used(web):
    _publish_btbn(web, _zip(ffmpeg=b"x" * BIG, ffprobe=b"x" * BIG), checksum=sha(b"wrong"))
    _publish_gyan(web, _zip(ffmpeg=b"g" * BIG, ffprobe=b"h" * BIG))
    assert binary_manager._download_and_extract_ffmpeg(paths.get_bin_dir(), lambda m, p: None)
    assert web["asked"].count(binary_manager.FFMPEG_ZIP_BACKUP_URL) == 2
    assert _bin() == {"ffmpeg.exe": b"g" * BIG, "ffprobe.exe": b"h" * BIG}


@pytest.mark.parametrize("problem", ["mismatch", "no-checksum", "one-missing", "too-small", "not-a-zip", "cannot-run"])
def test_unusable_ffmpeg_never_replaces_the_working_one(web, problem, monkeypatch):
    _put_old_ffmpeg()
    data = _zip(ffmpeg=b"f" * BIG, ffprobe=b"p" * BIG)
    if problem == "one-missing":
        data = _zip(ffmpeg=b"f" * BIG)
    elif problem == "too-small":
        data = _zip(ffmpeg=b"f" * BIG, ffprobe=b"p")
    elif problem == "not-a-zip":
        data = b"not a zip"
    checksum = sha(b"wrong") if problem == "mismatch" else None
    _publish_btbn(web, data, checksum)
    _publish_gyan(web, data, checksum)
    if problem == "no-checksum":
        for url in [u for u in web if "sha256" in u]:
            del web[url]
    if problem == "cannot-run":
        monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda path, *a, **k: None if "probe" in path.name else "x")
    assert not binary_manager._download_and_extract_ffmpeg(paths.get_bin_dir(), lambda m, p: None)
    assert _bin() == FF_OLD


def test_cancelled_ffmpeg_download_leaves_the_old_one(web):
    cancel = threading.Event()
    _put_old_ffmpeg()
    data = _zip(ffmpeg=b"f" * BIG, ffprobe=b"p" * BIG)
    _publish_btbn(web, data)

    def report(message, percent):
        if percent >= 65:
            cancel.set()

    with pytest.raises(EngineCancelled):
        binary_manager._download_and_extract_ffmpeg(paths.get_bin_dir(), report, cancel)
    assert _bin() == FF_OLD


@pytest.mark.parametrize("good", [True, False])
def test_deno_checksum(web, good):
    data = _zip(deno=b"d" * BIG)
    web[binary_manager.DENO_ZIP_URL] = data
    digest = sha(data if good else b"wrong").upper()
    web[f"{binary_manager.DENO_ZIP_URL}.sha256sum"] = (
        f"\r\nAlgorithm : SHA256\r\nHash      : {digest}\r\nPath      : C:\\a\\deno.zip\r\n".encode()
    )
    assert binary_manager._download_and_extract_deno(paths.get_bin_dir(), lambda m, p: None) is good
    assert _bin() == ({"deno.exe": b"d" * BIG} if good else {})


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not a hash",
        sha(b"a") + "  other.exe\n" + sha(b"b") + "  another.exe\n",
        sha(b"a") + "  yt-dlp.exe\n" + sha(b"b") + "  yt-dlp.exe\n",
        sha(b"a")[:-1] + "  yt-dlp.exe\n",
        sha(b"a") + "00  yt-dlp.exe\n",
        "<html>" + "x" * 2000 + sha(b"a") + "</html>",
    ],
)
def test_unclear_checksum_files_are_rejected(text):
    with pytest.raises(ChecksumError):
        binary_manager.parse_checksum(text, "yt-dlp.exe")


@pytest.mark.parametrize("line", ["{h}  yt-dlp.exe", "{h} *yt-dlp.exe", "{H}\tyt-dlp.exe"])
def test_checksum_line_formats(line):
    h = sha(b"a")
    text = f"{sha(b'x')}  yt-dlp\n" + line.format(h=h, H=h.upper()) + f"\n{sha(b'y')}  not-yt-dlp.exe\n"
    assert binary_manager.parse_checksum(text, "yt-dlp.exe") == h


def test_partial_downloads_are_removed_but_engines_and_updates_are_kept(app_root):
    for name in ("yt-dlp.exe.tmp", "ffmpeg.zip", "deno.exe.tmp", "yt-dlp.exe", "yt-dlp-pending.exe", "mine.tmp"):
        (paths.get_bin_dir() / name).write_bytes(b"x")
    binary_manager.remove_partial_downloads()
    assert sorted(_bin()) == ["mine.tmp", "yt-dlp-pending.exe", "yt-dlp.exe"]


@pytest.mark.parametrize(
    "final, expected",
    [
        ("https://github.com/denoland/deno/releases/tag/v2.9.8", "v2.9.8"),
        ("https://github.com/denoland/deno/releases", None),
        ("https://evil.example/denoland/deno/releases/tag/v1", None),
        ("https://github.com/other/repo/releases/tag/v1", None),
        ("https://github.com/denoland/deno/releases/tag/../../x", None),
    ],
)
def test_latest_tag_is_taken_only_from_the_expected_address(final, expected, monkeypatch):
    class Redirected(Response):
        def geturl(self):
            return final

    monkeypatch.setattr(binary_manager.urllib.request, "urlopen", lambda *a, **k: Redirected(b""))
    assert binary_manager._resolve_latest_tag("denoland/deno") == expected


def test_engine_and_checksum_come_from_the_same_release(monkeypatch):
    monkeypatch.setattr(binary_manager, "_resolve_latest_tag", lambda repo, **k: "2026.9.9")
    urls = [base for _, base in binary_manager.ytdlp_sources("2026.1.1")]
    assert urls == [
        "https://github.com/yt-dlp/yt-dlp/releases/download/2026.1.1",
        "https://github.com/yt-dlp/yt-dlp-nightly-builds/releases/download/2026.9.9",
    ]


def test_state_file_contains_no_paths(fake, make_service):
    fake.put()
    run(make_service())
    text = (paths.get_data_dir() / "engine_state.json").read_text(encoding="utf-8")
    assert set(json.loads(text)["engines"]) == set(ENGINE_FILES)
    assert ":\\" not in text and str(paths.get_app_root()) not in text


def test_adopted_report_is_not_checked(fake, make_service):
    service = make_service()
    service.adopt(BootstrapReport(ok=True, ytdlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True))
    snap = service.snapshot()
    assert snap.phase == READY and snap.can_download and fake.runs == []
    assert CHECKING != snap.phase
