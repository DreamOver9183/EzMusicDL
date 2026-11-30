# -*- coding: utf-8 -*-
"""Engines: failures, interruptions and races found in the review of update 2. No network, no real engine."""

import os
import sys
import threading
import time
from pathlib import Path

import pytest

from ytdlp_gui.core import binary_manager, engine_service, process_tracker, ytdlp_folder, ytdlp_wrapper
from ytdlp_gui.core.binary_manager import ENGINE_FILES, EngineCancelled
from ytdlp_gui.core.cookie_manager import CookieManager
from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
from ytdlp_gui.core.engine_service import CHECKING, READY, UNAVAILABLE, EngineService
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.utils import paths

URL = "https://www.youtube.com/watch?v=abcdefghijk"
BIG = b"x" * 1_000_000


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class Engines:
    """Files in bin/ are real; running and downloading them is not."""

    def __init__(self, monkeypatch):
        self.bin = paths.get_bin_dir()
        self.runs, self.fails = [], set()
        self.latest = None
        self.on_run = None
        self.stage = None
        monkeypatch.setattr(binary_manager, "_run_version_cmd", self.run)
        monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: self.ask())
        monkeypatch.setattr(binary_manager, "_resolve_latest_tag", lambda *a, **k: None)
        monkeypatch.setattr(binary_manager, "_fetch_text", lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        monkeypatch.setattr(ytdlp_folder, "stage", lambda *a, **k: self.do_stage(*a, **k))
        self.asked = 0
        self.on_ask = None

    def ask(self):
        self.asked += 1
        if self.on_ask:
            self.on_ask()
        return self.latest

    def do_stage(self, base_url, cancel=None, progress=None):
        if self.stage is None:
            raise OSError("offline")
        return self.stage(cancel)

    def put(self, *names):
        for name in names or ENGINE_FILES:
            (self.bin / name).write_bytes(f"1.0|{name}|".encode() + BIG)

    def folder(self, version="1.0", name="yt-dlp"):
        folder = self.bin / name
        folder.mkdir()
        (folder / "yt-dlp.exe").write_bytes(f"{version}|".encode() + b"e" * 20_000)
        (folder / "lib.dll").write_bytes(b"lib")
        if name == "yt-dlp-new":
            (folder / ".complete").write_text(version)
        return folder

    def run(self, path, flag="-version", cancel=None):
        self.runs.append(path)
        if self.on_run:
            self.on_run(path, cancel)
        if (cancel is not None and cancel.is_set()) or process_tracker.tracker.shutting_down:
            return None
        if str(path) in self.fails or path.name in self.fails:
            return None
        try:
            return path.read_bytes()[:20].split(b"|")[0].decode()
        except OSError:
            return None


@pytest.fixture
def engines(monkeypatch):
    monkeypatch.setattr(engine_service, "APPLY_RETRY_S", 0.02)
    return Engines(monkeypatch)


@pytest.fixture
def make():
    created = []

    def build(**kwargs):
        service = EngineService(**kwargs)
        created.append(service)
        return service

    yield build
    for service in created:
        service.shutdown()
        assert wait_for(lambda: not service._running), "the engine thread did not stop"


def run(service):
    service.start()
    assert wait_for(lambda: not service._running), service.snapshot()
    return service.snapshot()


# ---- a failed check must not cost the user the engine ---------------------------------------------------


@pytest.mark.parametrize("again", ["start", "retry", "report_broken"])
def test_only_yt_dlp_is_kept_when_it_does_not_answer(engines, make, again):
    engines.put("ffmpeg.exe", "ffprobe.exe", "deno.exe")
    folder = engines.folder()
    service = make()
    if again == "report_broken":
        assert run(service).phase == READY
    engines.fails.add(str(folder / "yt-dlp.exe"))  # a timeout, or a virus scan in the way
    if again == "report_broken":
        service.report_broken("[WinError 5]")
        assert wait_for(lambda: not service._running)
    else:
        run(service)
    assert service.snapshot().phase == UNAVAILABLE
    assert (folder / "yt-dlp.exe").exists()
    engines.fails.clear()
    service.retry()
    assert wait_for(lambda: not service._running)
    assert service.snapshot().phase == READY


def test_folder_build_is_kept_when_the_single_file_does_not_run_either(engines, make):
    engines.put()
    folder = engines.folder()
    engines.fails.add("yt-dlp.exe")
    run(make())
    assert (folder / "yt-dlp.exe").exists()


def test_folder_build_is_taken_out_of_use_only_while_nothing_runs(engines):
    engines.put()
    folder = engines.folder()
    busy = process_tracker.tracker.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="download")
    try:
        assert not ytdlp_folder.discard_current() and folder.exists()
    finally:
        process_tracker.kill_process_tree(busy)
        process_tracker.tracker.release(busy)
    assert ytdlp_folder.discard_current() and not folder.exists()


def test_repair_button_takes_a_broken_folder_build_out_of_use(engines, make, tmp_path):
    engines.put()
    folder = engines.folder()
    engines.fails.add(str(folder / "yt-dlp.exe"))
    report = make().repair(downloads_dir=tmp_path)
    assert report.ok and not folder.exists()


# ---- what is trusted is what was checked --------------------------------------------------------------------


@pytest.mark.parametrize("name", ["ffmpeg.exe", "ffprobe.exe", "deno.exe", "yt-dlp.exe"])
def test_file_that_changes_after_its_check_is_not_trusted(engines, make, name):
    engines.put()
    engines.on_ask = lambda: (engines.bin / name).write_bytes(b"damaged")
    run(make())
    engines.on_ask = None
    engines.runs.clear()
    run(make())
    assert engines.runs, "trusted without being checked"


def test_file_that_changes_during_its_check_is_not_trusted(engines, make):
    engines.put()

    def change(path, cancel):
        if path.name == "ffmpeg.exe":
            path.write_bytes(b"1.0|changed while it was running" + BIG)

    engines.on_run = change
    run(make())
    engines.on_run = None
    engines.runs.clear()
    run(make())
    assert engines.runs


# ---- state machine ----------------------------------------------------------------------------------------------


def gate_stage(engines):
    started, go_on = threading.Event(), threading.Event()

    def stage(cancel):
        started.set()
        while not go_on.wait(0.01):
            if cancel.is_set():
                raise EngineCancelled()
        raise OSError("failed")

    engines.stage, engines.latest = stage, "2.0"
    return started, go_on


def test_broken_engine_is_checked_at_once_although_an_update_is_being_downloaded(engines, make):
    engines.put()
    started, _ = gate_stage(engines)
    service = make()
    service.start()
    assert started.wait(5)
    seen = []
    service.add_listener(lambda: seen.append(service.snapshot()))
    engines.stage = None
    engines.runs.clear()
    service.report_broken("[WinError 193]")
    assert not seen[0].can_parse and seen[0].phase == CHECKING, "nothing may start until it was checked"
    assert wait_for(lambda: len(engines.runs) >= 4 and not service._running, 5)
    assert service.snapshot().phase == READY
    assert engine_service.ERR_CANCELLED not in [s.error for s in seen]


def test_failed_repair_does_not_leave_the_service_stuck(engines, make, monkeypatch):
    engines.put()
    started, _ = gate_stage(engines)
    service = make()
    service.start()
    assert started.wait(5)
    engines.stage = None
    monkeypatch.setattr(binary_manager, "run_environment_bootstrap", lambda **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        service.repair()
    assert wait_for(lambda: not service._running)
    snap = service.snapshot()
    assert snap.phase == READY and not snap.busy and service._external == 0


def test_first_download_interrupted_by_a_failing_repair_is_not_stuck(engines, make, monkeypatch):
    started, _ = gate_stage(engines)
    service = make()
    service.start()
    assert started.wait(5)
    engines.stage = None
    monkeypatch.setattr(binary_manager, "run_environment_bootstrap", lambda **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        service.repair()
    assert wait_for(lambda: not service._running)
    assert service.snapshot().phase == UNAVAILABLE and not service.snapshot().busy


def test_background_job_stays_away_during_a_repair(engines, make, monkeypatch):
    engines.put()
    service = make()
    inside, go_on, jobs = threading.Event(), threading.Event(), []

    def bootstrap(**kwargs):
        inside.set()
        go_on.wait(5)
        report = binary_manager.BootstrapReport()
        binary_manager.fill_report(report, binary_manager.check_versions())
        return report

    monkeypatch.setattr(binary_manager, "run_environment_bootstrap", bootstrap)
    monkeypatch.setattr(service, "_run_job", lambda *a: jobs.append(1))
    thread = threading.Thread(target=service.repair)
    thread.start()
    assert inside.wait(5)
    assert service._external == 1
    service.report_broken("x")
    assert service.snapshot().phase == CHECKING and not service._repaired_once
    time.sleep(0.2)
    go_on.set()
    thread.join(5)
    assert wait_for(lambda: not service._running)
    assert jobs == [] and service.snapshot().phase == READY


def test_maintenance_that_ends_the_job_shows_no_cancelled_message(engines, make):
    """The repair button pauses everything before it asks the service."""
    started, _ = gate_stage(engines)
    service = make()
    service.start()
    assert started.wait(5)
    process_tracker.tracker.begin_maintenance()
    service._cancel.set()
    assert wait_for(lambda: not service._running)
    assert service.snapshot().error == ""
    process_tracker.tracker.end_maintenance()


def test_error_while_everything_works_is_not_left_busy(engines, make, monkeypatch):
    engines.put()
    service = make()
    monkeypatch.setattr(service, "_look_for_update", lambda *a: 1 / 0)
    snap = run(service)
    assert snap.phase == READY and not snap.busy and snap.error == ""


def test_error_while_applying_does_not_end_the_service(engines, make, monkeypatch):
    engines.put()
    service = make()
    with monkeypatch.context() as m:
        m.setattr(service, "_apply_pending_until_done", lambda: 1 / 0)
        run(service)
    service.retry()
    assert wait_for(lambda: not service._running)


def test_user_cancel_ends_the_running_process(engines, make, process_tracker_instance, monkeypatch):
    procs = []

    def slow(path, flag="-version", cancel=None):
        try:
            proc = process_tracker_instance.spawn(
                [sys.executable, "-c", "import time; time.sleep(60)"], group="engine", cancel_event=cancel
            )
        except process_tracker.ProcessCancelled:
            return None
        procs.append(proc)
        proc.wait()
        process_tracker_instance.release(proc)
        return None

    for how in ("cancel_download", "shutdown"):
        engines.put()
        del procs[:]
        service = make()
        monkeypatch.setattr(binary_manager, "_run_version_cmd", slow)
        service.start()
        assert wait_for(lambda: len(procs) == 4)
        getattr(service, how)()
        assert wait_for(lambda: all(p.poll() is not None for p in procs), 5), how
        assert wait_for(lambda: not service._running)


# ---- pending updates ------------------------------------------------------------------------------------------------


def hold_busy():
    return process_tracker.tracker.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="download")


def let_go(proc):
    process_tracker.kill_process_tree(proc)
    process_tracker.tracker.release(proc)


def test_update_is_still_applied_after_a_cancelled_job(engines, make):
    engines.put()
    service = make()
    busy = hold_busy()
    try:
        engines.folder("2.0", "yt-dlp-new")
        service.start()
        assert wait_for(lambda: service.snapshot().phase == READY)
        service.cancel_download()
        time.sleep(0.1)
    finally:
        let_go(busy)
    assert wait_for(lambda: not service._running)
    assert service.snapshot().report.ytdlp_version == "2.0"


def test_failing_replacement_is_tried_less_and_less_often(engines, make, monkeypatch):
    engines.put()
    engines.folder("2.0", "yt-dlp-new")
    monkeypatch.setattr(ytdlp_folder, "_swap", lambda: (_ for _ in ()).throw(PermissionError("held")))
    service = make()
    service.start()
    assert wait_for(lambda: service.snapshot().phase == READY)
    engines.runs.clear()
    time.sleep(1.0)
    attempts = len([p for p in engines.runs if p.parent.name == "yt-dlp-new"])
    assert 1 <= attempts <= 7, attempts


def test_retry_and_shutdown_wake_the_waiting_thread_at_once(engines, make, monkeypatch):
    engines.put()
    monkeypatch.setattr(engine_service, "APPLY_RETRY_S", 60.0)
    busy = hold_busy()
    try:
        engines.folder("2.0", "yt-dlp-new")
        service = make()
        service.start()
        assert wait_for(lambda: service.snapshot().phase == READY and not service.snapshot().busy)
        time.sleep(0.1)
        engines.runs.clear()
        service.retry()
        assert wait_for(lambda: len(engines.runs) >= 4, 3), "retry has to wait for the next attempt"
        time.sleep(0.2)
        service.shutdown()
        assert wait_for(lambda: not service._running, 3)
    finally:
        let_go(busy)


def test_check_interrupted_after_the_swap_does_not_report_missing_engines(engines, make):
    engines.put()
    service = make()
    busy = hold_busy()
    engines.folder("2.0", "yt-dlp-new")
    service.start()
    assert wait_for(lambda: service.snapshot().phase == READY)
    seen = []
    service.add_listener(lambda: seen.append(service.snapshot()))

    def cancel_once(path, cancel):
        if path.parent.name == "yt-dlp" and cancel is not None:
            engines.on_run = None
            cancel.set()

    engines.on_run = cancel_once
    let_go(busy)
    assert wait_for(lambda: not service._running)
    assert service.snapshot().phase == READY and service.snapshot().report.ytdlp_version == "2.0"
    assert all(s.can_download for s in seen)


@pytest.mark.parametrize("kind", ["folder", "file"])
@pytest.mark.parametrize("why", ["cancelled", "closing"])
def test_valid_update_is_not_thrown_away_because_the_check_was_interrupted(engines, kind, why):
    engines.put()
    if kind == "folder":
        engines.folder("2.0", "yt-dlp-new")
    else:
        binary_manager.pending_update_path().write_bytes(b"2.0|" + BIG)
    cancel = threading.Event()
    cancel.set() if why == "cancelled" else process_tracker.tracker.shutdown()
    assert not binary_manager.apply_pending_update(cancel)
    assert binary_manager.has_pending_update()


def test_two_failed_renames_do_not_cost_the_verified_version(engines, monkeypatch):
    folder = engines.folder("1.0")
    os.rename(folder, engines.bin / "yt-dlp-old")
    engines.folder("2.0", "yt-dlp-new")
    real = os.rename

    def rename(src, dst):
        if Path(src).name == "yt-dlp-new":
            raise PermissionError("held")
        real(src, dst)

    monkeypatch.setattr(ytdlp_folder.os, "rename", rename)
    assert not ytdlp_folder.apply_pending()
    assert (engines.bin / "yt-dlp" / "yt-dlp.exe").read_bytes().startswith(b"1.0")


def test_leftovers_are_cleaned_up_at_the_start(engines, make):
    engines.put()
    (engines.bin / "ffmpeg.zip").write_bytes(b"half")
    os.rename(engines.folder("1.0"), engines.bin / "yt-dlp-old")
    run(make())
    assert not (engines.bin / "ffmpeg.zip").exists() and (engines.bin / "yt-dlp").exists()
    assert not (engines.bin / "yt-dlp-old").exists()


def test_everything_is_checked_after_an_update_was_applied(engines, make):
    engines.put()
    run(make())
    engines.folder("2.0", "yt-dlp-new")
    engines.runs.clear()
    assert run(make()).report.ytdlp_version == "2.0"
    assert {p.name for p in engines.runs} >= set(ENGINE_FILES)


def test_failed_query_is_not_remembered_as_done(engines, make):
    engines.put("ffmpeg.exe", "ffprobe.exe", "deno.exe")
    engines.folder("1.0")
    run(make())
    run(make())
    assert engines.asked == 2
    engines.latest = "1.0"
    run(make())
    run(make())
    assert engines.asked == 3


def test_engine_files_are_never_replaced_while_an_engine_runs(engines, monkeypatch):
    target = engines.bin / "yt-dlp.exe"
    target.write_bytes(b"old")
    staged = engines.bin / "yt-dlp.exe.tmp"
    staged.write_bytes(b"new")
    busy = hold_busy()
    try:
        with pytest.raises(PermissionError):
            binary_manager._install_file(staged, target)
        assert target.read_bytes() == b"old"
        done = []
        threading.Timer(0.4, lambda: let_go(busy)).start()
        assert binary_manager._wait_idle(lambda: done.append(1), None) and done == [1]
    finally:
        let_go(busy)
    busy = hold_busy()
    try:
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(EngineCancelled):
            binary_manager._wait_idle(lambda: pytest.fail("replaced"), cancel)
        monkeypatch.setattr(binary_manager, "_IDLE_WAIT_S", 0.1)
        assert not binary_manager._wait_idle(lambda: pytest.fail("replaced"), None)
    finally:
        let_go(busy)


def test_path_of_the_engine_is_never_asked_between_two_renames(engines, monkeypatch):
    engines.folder("1.0")
    engines.folder("2.0", "yt-dlp-new")
    real, between, asked = os.rename, threading.Event(), []

    def rename(src, dst):
        real(src, dst)
        if Path(dst).name == "yt-dlp-old":
            between.set()
            time.sleep(0.3)

    monkeypatch.setattr(ytdlp_folder.os, "rename", rename)
    thread = threading.Thread(target=ytdlp_folder.apply_pending)
    thread.start()
    assert between.wait(5)
    asked.append(Path(ytdlp_wrapper.find_ytdlp()))
    thread.join(5)
    assert asked[0].parent.name == "yt-dlp" and asked[0].exists()


def test_marker_is_written_after_the_validation(monkeypatch):
    """A crash during the validation must not leave a version that counts as complete."""
    import hashlib
    import io
    import zipfile

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("yt-dlp.exe", b"2.0|" + b"e" * 20_000)
    digest = hashlib.sha256(data.getvalue()).hexdigest()
    monkeypatch.setattr(binary_manager, "_fetch_text", lambda *a, **k: f"{digest}  {ytdlp_folder.ASSET}")
    monkeypatch.setattr(
        binary_manager, "_download_file", lambda u, dest, **k: (dest.write_bytes(data.getvalue()), digest)[1]
    )
    seen = []
    monkeypatch.setattr(
        binary_manager, "_validate_ytdlp", lambda p, c=None: (seen.append(ytdlp_folder.has_pending()), "2.0")[1]
    )
    assert ytdlp_folder.stage("base") == "2.0"
    assert seen == [False] and ytdlp_folder.has_pending()


@pytest.mark.parametrize("flag", ["shutting_down", "in_maintenance"])
def test_flags_are_read_without_waiting_for_a_process_that_is_being_started(process_tracker_instance, flag):
    with process_tracker_instance._lock:
        result = []
        thread = threading.Thread(target=lambda: result.append(getattr(process_tracker_instance, flag)), daemon=True)
        thread.start()
        thread.join(1)
        assert result == [False], "the window would wait for the antivirus"


# ---- titles of failed downloads ------------------------------------------------------------------------------------------


FAKE = r"""
import json, sys
args = sys.argv[2:]
if "--dump-json" in args:
    print(json.dumps({"title": "Looked up", "uploader": "U"})); sys.exit(0)
target = next(args[i + 1] for i, a in enumerate(args) if a.startswith("before_dl:")).replace("%%", "%")
if sys.argv[1] == "late":
    open(target, "w", encoding="utf-8").write(json.dumps({"title": "From download"}) + "\n")
    sys.stderr.write("ERROR: unable to download video data: HTTP Error 404: Not Found\n")
elif sys.argv[1] == "early":
    sys.stderr.write("ERROR: [youtube] abc: Requested format is not available\n")
else:
    sys.stderr.write("ERROR: [youtube] abc: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>\n")
sys.exit(1)
"""


@pytest.mark.parametrize(
    "mode, title", [("late", "From download"), ("early", "Looked up"), ("offline", URL)]
)
def test_failed_batch_item_has_its_title(tmp_path, monkeypatch, original_wrapper_functions, mode, title):
    script = tmp_path / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    real, calls = process_tracker.tracker.spawn, []

    def spawn(cmd, **kwargs):
        calls.append(cmd)
        return real([sys.executable, "-I", str(script), mode, *cmd[1:]], **kwargs)

    monkeypatch.setattr(process_tracker.tracker, "spawn", spawn)
    monkeypatch.setattr(ytdlp_wrapper, "download", original_wrapper_functions.download)
    monkeypatch.setattr(ytdlp_wrapper, "extract_info", original_wrapper_functions.extract_info)
    monkeypatch.setattr(CookieManager, "get_cookie_options", lambda self, url=None, browser=None: {})
    manager = DownloadManager(SettingsManager())
    try:
        [item_id] = manager.add_batch_downloads([URL])
        item = manager.get_download_item(item_id)
        assert wait_for(lambda: item.status == DownloadStatus.FAILED and item_id not in manager.active_downloads)
        wait_for(lambda: item.title == title, 5)
        time.sleep(0.3)
        assert item.title == title and item.status == DownloadStatus.FAILED
        lookups = [c for c in calls if "--dump-json" in c]
        assert len(lookups) == (1 if mode == "early" else 0)
    finally:
        manager.stop_all_downloads()


@pytest.mark.parametrize("how", ["all", "one"])
def test_retry_forgets_unusable_browsers(monkeypatch, how):
    manager = DownloadManager(SettingsManager())
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)
    manager.engine_gate = lambda: False
    [item_id] = manager.add_batch_downloads([URL])
    manager.get_download_item(item_id).status = DownloadStatus.FAILED
    manager._unusable_browsers.add("chrome")
    manager.retry_all_failed() if how == "all" else manager.retry_download(item_id)
    assert not manager.is_browser_unusable("chrome")
    manager.stop_all_downloads()


def test_lookup_skips_and_remembers_unusable_browsers(monkeypatch):
    manager = DownloadManager(SettingsManager())
    manager.engine_gate = lambda: False
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)
    monkeypatch.setattr(
        CookieManager, "get_cookie_options", lambda self, url=None, browser=None: {"cookiesfrombrowser": (browser,)}
    )
    asked = []

    def extract(url, extra_args=None, **k):
        browser = extra_args[extra_args.index("--cookies-from-browser") + 1] if "--cookies-from-browser" in extra_args else None
        asked.append(browser)
        ytdlp_wrapper._set_last_error("ERROR: Failed to decrypt with DPAPI" if browser == "edge" else "ERROR: Sign in")
        return None

    monkeypatch.setattr(ytdlp_wrapper, "extract_info", extract)
    [item_id] = manager.add_batch_downloads([URL])
    manager.info_fetcher._fetch_item_info(item_id)
    assert asked == [None, "firefox", "edge", "chrome"]
    del asked[:]
    manager.info_fetcher._fetch_item_info(item_id)
    assert asked == [None, "firefox", "chrome"]
    manager.stop_all_downloads()


# ---- saving ----------------------------------------------------------------------------------------------------------------------


def test_replacement_that_hangs_does_not_block_closing(tmp_path, monkeypatch):
    from ytdlp_gui.core import settings_manager as sm

    go_on = threading.Event()
    name = "replace_file" if hasattr(sm, "replace_file") else None
    if name:
        monkeypatch.setattr(sm, name, lambda a, b: go_on.wait(10))
    else:
        monkeypatch.setattr(sm.os, "replace", lambda a, b: go_on.wait(10))
    started = time.monotonic()
    assert sm._write_json_with_timeout(tmp_path / "s.json", {}, timeout=0.2) is False
    assert time.monotonic() - started < 2
    go_on.set()


def test_settings_are_saved_one_after_the_other_with_the_newest_state(monkeypatch):
    from ytdlp_gui.core import settings_manager as sm

    s = SettingsManager()
    active, overlaps, states = [], [], []

    def write(path, data, *rest):
        active.append(1)
        if len(active) > 1:
            overlaps.append(1)
        time.sleep(0.05)
        states.append(data["n"])
        active.pop()
        return True

    monkeypatch.setattr(sm, "_write_json_with_timeout", write)

    def change(n):
        s.set("n", n)
        s._save_settings_now()

    threads = [threading.Thread(target=change, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == [] and states[-1] == s.get("n")


def test_closing_closes_the_queue_writer():
    manager = DownloadManager(SettingsManager())
    manager.enable_background_saving()
    writer = manager._writer
    manager.stop_all_downloads()
    assert writer._closed and writer.request() is False
