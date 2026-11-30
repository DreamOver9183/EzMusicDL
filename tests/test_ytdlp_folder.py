# -*- coding: utf-8 -*-
"""Folder build of yt-dlp, information from the download itself, unusable browsers (M19). Offline."""

import hashlib
import io
import os
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest

from ytdlp_gui import __version__
from ytdlp_gui.core import binary_manager, engine_service, process_tracker, ytdlp_folder, ytdlp_wrapper
from ytdlp_gui.core.binary_manager import ChecksumError, EngineCancelled
from ytdlp_gui.core.cookie_manager import CookieManager
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.engine_service import READY, EngineService
from ytdlp_gui.core.info_fetcher import apply_info
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.utils import paths

BASE = "https://github.com/yt-dlp/yt-dlp/releases/download/1.0"
URL = "https://www.youtube.com/watch?v=abcdefghijk"


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_zip(version="2.0", extra=()):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("yt-dlp.exe", f"{version}|".encode() + b"e" * 20_000)
        archive.writestr("_internal/", "")
        archive.writestr("_internal/python.dll", b"d" * 5000)
        archive.writestr("_internal/sub/lib.pyd", version.encode() * 10)
        for name, content in extra:
            archive.writestr(name, content)
    return data.getvalue()


class Response(io.BytesIO):
    status = 200

    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


@pytest.fixture
def web(monkeypatch):
    pages = {}

    def urlopen(request, timeout=None):
        value = pages.get(request.full_url)
        if value is None:
            raise OSError("404")
        return value() if callable(value) else Response(value)

    runs = []

    def run(path, flag="-version", cancel=None):
        runs.append(path)
        if cancel is not None and cancel.is_set():
            return None
        try:
            text = path.read_bytes()[:40]
        except OSError:
            return None
        return None if text.startswith(b"broken") else text.split(b"|")[0].decode()

    monkeypatch.setattr(binary_manager.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(binary_manager, "_run_version_cmd", run)
    monkeypatch.setattr(binary_manager, "_resolve_latest_tag", lambda *a, **k: None)
    pages["runs"] = runs
    return pages


def publish(web, data, checksum=None, base=BASE):
    web[f"{base}/{ytdlp_folder.ASSET}"] = data
    web[f"{base}/SHA2-256SUMS"] = f"{checksum or sha(data)}  {ytdlp_folder.ASSET}\n{sha(b'x')}  yt-dlp.exe\n".encode()


def bin_names():
    return sorted(p.name for p in paths.get_bin_dir().iterdir())


def install(version="1.0"):
    folder = paths.get_bin_dir() / "yt-dlp"
    (folder / "_internal").mkdir(parents=True)
    (folder / "yt-dlp.exe").write_bytes(f"{version}|".encode() + b"e" * 20_000)
    (folder / "_internal" / "lib.dll").write_bytes(b"lib")
    return folder


def pending(version="2.0", marker=True):
    folder = paths.get_bin_dir() / "yt-dlp-new"
    (folder / "_internal").mkdir(parents=True)
    (folder / "yt-dlp.exe").write_bytes(f"{version}|".encode() + b"e" * 20_000)
    if marker:
        (folder / ".complete").write_text(version, encoding="utf-8")
    return folder


def current_version():
    return ytdlp_folder.exe_path().read_bytes().split(b"|")[0].decode()


# ---- stage ----------------------------------------------------------------------------------------


def test_stage_and_apply(web):
    publish(web, make_zip("2.0"))
    assert ytdlp_folder.stage(BASE) == "2.0"
    assert bin_names() == ["yt-dlp-new"] and not ytdlp_folder.is_installed()
    assert ytdlp_folder.apply_pending()
    assert bin_names() == ["yt-dlp"] and current_version() == "2.0"
    assert (paths.get_bin_dir() / "yt-dlp" / "_internal" / "sub" / "lib.pyd").read_bytes() == b"2.0" * 10
    assert Path(ytdlp_wrapper.find_ytdlp()) == ytdlp_folder.exe_path()


@pytest.mark.parametrize(
    "problem", ["mismatch", "no-checksum", "only-exe-listed", "not-a-zip", "no-exe", "cannot-run", "tiny-exe"]
)
def test_unverified_folder_is_never_staged_and_the_current_one_stays(web, problem):
    install("1.0")
    data = make_zip("2.0")
    if problem == "not-a-zip":
        data = b"nope"
    elif problem == "no-exe":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("_internal/a", b"x")
        data = buffer.getvalue()
    elif problem == "cannot-run":
        data = make_zip("broken")
    elif problem == "tiny-exe":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr("yt-dlp.exe", b"2.0|x")
        data = buffer.getvalue()
    publish(web, data, checksum=sha(b"other") if problem == "mismatch" else None)
    if problem == "no-checksum":
        del web[f"{BASE}/SHA2-256SUMS"]
    elif problem == "only-exe-listed":
        web[f"{BASE}/SHA2-256SUMS"] = f"{sha(b'x')}  yt-dlp.exe\n{sha(b'y')}  yt-dlp_x86.exe\n".encode()
    with pytest.raises(Exception):
        ytdlp_folder.stage(BASE)
    assert bin_names() == ["yt-dlp"] and current_version() == "1.0"
    if problem == "mismatch":
        assert web["runs"] == [], "executed before the checksum was verified"


@pytest.mark.parametrize(
    "name",
    ["../evil.txt", "_internal/../../evil.txt", "/evil.txt", "C:/evil.txt", "C:evil.txt", "a\\..\\..\\evil.txt", "x:stream"],
)
def test_unsafe_names_in_the_archive_are_refused(web, name, tmp_path):
    publish(web, make_zip("2.0", extra=[(name, b"evil")]))
    with pytest.raises(RuntimeError):
        ytdlp_folder.stage(BASE)
    assert bin_names() == []
    assert not list(paths.get_app_root().rglob("evil*")) and not Path("/evil.txt").exists()


@pytest.mark.parametrize("limit", ["files", "bytes"])
def test_unreasonable_archive_is_refused(web, limit, monkeypatch):
    monkeypatch.setattr(ytdlp_folder, "_MAX_FILES" if limit == "files" else "_MAX_BYTES", 3)
    publish(web, make_zip("2.0"))
    with pytest.raises(RuntimeError):
        ytdlp_folder.stage(BASE)
    assert bin_names() == []


def test_cancelled_stage_leaves_nothing(web):
    cancel = threading.Event()

    class Slow(Response):
        def read(self, size=-1):
            cancel.set()
            return super().read(100)

    data = make_zip("2.0")
    publish(web, data)
    web[f"{BASE}/{ytdlp_folder.ASSET}"] = lambda: Slow(data)
    install("1.0")
    with pytest.raises(EngineCancelled):
        ytdlp_folder.stage(BASE, cancel)
    assert bin_names() == ["yt-dlp"]


def test_stage_replaces_an_earlier_incomplete_one(web):
    leftover = pending("old", marker=False) / "leftover.txt"
    leftover.write_bytes(b"x")
    publish(web, make_zip("2.0"))
    ytdlp_folder.stage(BASE)
    assert not leftover.exists() and ytdlp_folder.has_pending()


# ---- swap -----------------------------------------------------------------------------------------


def test_apply_waits_while_an_engine_runs(web):
    install("1.0")
    pending("2.0")
    busy = process_tracker.tracker.spawn([sys.executable, "-c", "import time; time.sleep(60)"], group="download")
    try:
        assert not ytdlp_folder.apply_pending()
        assert current_version() == "1.0" and ytdlp_folder.has_pending()
    finally:
        process_tracker.kill_process_tree(busy)
        process_tracker.tracker.release(busy)
    assert ytdlp_folder.apply_pending()
    assert bin_names() == ["yt-dlp"] and current_version() == "2.0"


def test_failed_second_rename_restores_the_current_version(web, monkeypatch):
    install("1.0")
    pending("2.0")
    real = os.rename

    def rename(src, dst):
        if Path(src).name == "yt-dlp-new":
            raise PermissionError("locked")
        real(src, dst)

    monkeypatch.setattr(ytdlp_folder.os, "rename", rename)
    assert not ytdlp_folder.apply_pending()
    assert current_version() == "1.0" and ytdlp_folder.has_pending()


def test_locked_folder_is_tried_later(web):
    folder = install("1.0")
    pending("2.0")
    with open(folder / "_internal" / "lib.dll", "rb"):
        assert not ytdlp_folder.apply_pending()
        assert current_version() == "1.0"
    assert ytdlp_folder.apply_pending() and current_version() == "2.0"


@pytest.mark.parametrize("kind", ["no-marker", "broken"])
def test_unusable_pending_version_is_not_applied(web, kind):
    install("1.0")
    pending("broken" if kind == "broken" else "2.0", marker=kind == "broken")
    assert not ytdlp_folder.apply_pending()
    assert current_version() == "1.0"
    ytdlp_folder.recover()
    assert bin_names() == ["yt-dlp"]


def test_single_file_is_kept_as_a_fallback(web):
    single = paths.get_bin_dir() / "yt-dlp.exe"
    single.write_bytes(b"1.0|single")
    pending("2.0")
    assert ytdlp_folder.apply_pending()
    assert single.read_bytes() == b"1.0|single"


# ---- recovery after an interruption -----------------------------------------------------------------


def test_recover_after_a_crash_between_the_two_renames():
    folder = install("1.0")
    os.rename(folder, paths.get_bin_dir() / "yt-dlp-old")
    pending("2.0")
    ytdlp_folder.recover()
    assert current_version() == "1.0" and bin_names() == ["yt-dlp", "yt-dlp-new"]


def test_recover_after_a_crash_before_the_old_version_was_removed():
    os.rename(install("1.0"), paths.get_bin_dir() / "yt-dlp-old")
    install("2.0")
    ytdlp_folder.recover()
    assert bin_names() == ["yt-dlp"] and current_version() == "2.0"


def test_recover_with_a_damaged_current_folder():
    os.rename(install("1.0"), paths.get_bin_dir() / "yt-dlp-old")
    (paths.get_bin_dir() / "yt-dlp" / "_internal").mkdir(parents=True)
    ytdlp_folder.recover()
    assert bin_names() == ["yt-dlp"] and current_version() == "1.0"


def test_recover_does_nothing_without_leftovers():
    install("1.0")
    (paths.get_bin_dir() / "ffmpeg.exe").write_bytes(b"x")
    (paths.get_bin_dir() / "my folder").mkdir()
    ytdlp_folder.recover()
    assert bin_names() == ["ffmpeg.exe", "my folder", "yt-dlp"]


# ---- removal never leaves our own folders --------------------------------------------------------------


def _junction(link, target):
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    assert result.returncode == 0, "the test needs a junction"


@pytest.mark.parametrize("name", ["yt-dlp-old", "yt-dlp-new", "yt-dlp"])
def test_a_link_in_place_of_our_folder_is_not_followed(tmp_path, name):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"x")
    _junction(paths.get_bin_dir() / name, outside)
    with pytest.raises(OSError):
        ytdlp_folder._remove_tree(paths.get_bin_dir() / name)
    ytdlp_folder.recover()
    ytdlp_folder.apply_pending()
    assert (outside / "keep.txt").exists()


def test_a_link_inside_our_folder_is_unlinked_not_entered(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"x")
    folder = pending("2.0", marker=False)
    _junction(folder / "_internal" / "link", outside)
    ytdlp_folder.recover()
    assert bin_names() == [] and (outside / "keep.txt").exists()


@pytest.mark.parametrize("path", ["data", "bin", "bin/other", "bin/yt-dlp/_internal", "."])
def test_only_the_named_folders_can_be_removed(path):
    folder = paths.get_app_root() / path
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "keep.txt").write_bytes(b"x")
    with pytest.raises(ValueError):
        ytdlp_folder._remove_tree(folder)
    assert (folder / "keep.txt").exists()


# ---- engine service --------------------------------------------------------------------------------------


@pytest.fixture
def service(monkeypatch):
    monkeypatch.setattr(engine_service, "APPLY_RETRY_S", 0.02)
    created = []

    def make(**kwargs):
        s = EngineService(**kwargs)
        created.append(s)
        return s

    yield make
    for s in created:
        s.shutdown()
        assert wait_for(lambda: not s._running)


def put_others():
    for name in ("ffmpeg.exe", "ffprobe.exe", "deno.exe"):
        (paths.get_bin_dir() / name).write_bytes(b"7|" + b"x" * 1_000_000)


def run(s):
    s.start()
    assert wait_for(lambda: not s._running), s.snapshot()
    return s.snapshot()


STABLE = "https://github.com/yt-dlp/yt-dlp/releases/download/2.0"


def test_existing_installation_moves_to_the_folder_build_in_the_background(web, service, monkeypatch):
    put_others()
    single = paths.get_bin_dir() / "yt-dlp.exe"
    single.write_bytes(b"2.0|" + b"x" * 1_000_000)
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: "2.0")
    publish(web, make_zip("2.0"), base=STABLE)
    s = service()
    states = []
    s.add_listener(lambda: states.append(s.snapshot()))
    snap = run(s)
    assert snap.phase == READY and ytdlp_folder.is_installed() and single.exists()
    assert all(x.can_download for x in states)


def test_blocked_folder_build_is_tried_once_per_program_version(web, service, monkeypatch):
    put_others()
    (paths.get_bin_dir() / "yt-dlp.exe").write_bytes(b"2.0|" + b"x" * 1_000_000)
    asked = []
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: asked.append(1) or "2.0")
    for _ in range(3):
        snap = run(service())
        assert snap.phase == READY and snap.report.ytdlp_version == "2.0"
    assert len(asked) == 1
    monkeypatch.setattr(engine_service, "__version__", __version__ + ".9")
    run(service())
    assert len(asked) == 2


def test_update_of_the_folder_build(web, service, monkeypatch):
    put_others()
    install("1.0")
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: "2.0")
    publish(web, make_zip("2.0"), base=STABLE)
    assert run(service()).report.ytdlp_version == "2.0"
    assert "yt-dlp-old" not in bin_names()


def test_failed_update_keeps_the_folder_build(web, service, monkeypatch):
    put_others()
    install("1.0")
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: "2.0")
    snap = run(service())
    assert snap.phase == READY and snap.report.ytdlp_version == "1.0"
    assert not binary_manager.pending_update_path().exists()


def test_damaged_folder_build_falls_back_to_the_single_file(web, service, monkeypatch):
    put_others()
    install("broken")
    (paths.get_bin_dir() / "yt-dlp.exe").write_bytes(b"1.5|" + b"x" * 1_000_000)
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: None)
    snap = run(service())
    assert snap.phase == READY and snap.report.ytdlp_version == "1.5" and not ytdlp_folder.is_installed()


def test_first_installation_uses_the_folder_build(web):
    publish(web, make_zip("2.0"), base=STABLE)
    assert binary_manager.install_ytdlp(paths.get_bin_dir(), lambda m, p: None, "2.0") == "installed"
    assert current_version() == "2.0" and not (paths.get_bin_dir() / "yt-dlp.exe").exists()


def test_first_installation_falls_back_to_the_single_file(web):
    web[f"{STABLE}/yt-dlp.exe"] = b"2.0|" + b"x" * 1_000_000
    web[f"{STABLE}/SHA2-256SUMS"] = f"{sha(b'2.0|' + b'x' * 1_000_000)}  yt-dlp.exe\n".encode()
    assert binary_manager.install_ytdlp(paths.get_bin_dir(), lambda m, p: None, "2.0") == "installed"
    assert bin_names() == ["yt-dlp.exe"]


@pytest.mark.parametrize("change", ["library", "extra", "removed"])
def test_any_change_in_the_folder_causes_a_full_check(web, service, change, monkeypatch):
    put_others()
    folder = install("1.0")
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: None)
    run(service())
    web["runs"].clear()
    run(service())
    assert web["runs"] == []
    lib = folder / "_internal" / "lib.dll"
    if change == "library":
        lib.write_bytes(b"changed")
    elif change == "extra":
        (folder / "_internal" / "new.dll").write_bytes(b"x")
    else:
        lib.unlink()
    run(service())
    assert len(web["runs"]) == 4


# ---- information from the download ------------------------------------------------------------------------


FAKE = r"""
import json, sys, time
args = sys.argv[1:]
def target(prefix):
    for i, a in enumerate(args):
        if a.startswith(prefix):
            return args[i + 1].replace("%%", "%")
print("[youtube] abcdefghijk: Downloading webpage", flush=True)
open(target("before_dl:"), "w", encoding="utf-8").write(json.dumps({"title": "歌名 \u2014 x", "uploader": "U", "thumbnail": "https://i/x.jpg", "duration": 65}) + "\n")
print("[download] Destination: x.webm", flush=True)
print("[download]  50.0% of 1.00MiB at 1.00MiB/s ETA 00:01", flush=True)
"""


@pytest.fixture
def fake_engine(tmp_path, monkeypatch, original_wrapper_functions):
    script = tmp_path / "fake.py"
    script.write_text(FAKE, encoding="utf-8")
    real = process_tracker.tracker.spawn
    flags = []

    def spawn(cmd, **kwargs):
        flags.append(kwargs.get("creationflags"))
        return real([sys.executable, "-I", "-X", "utf8", str(script), *cmd[1:]], **kwargs)

    monkeypatch.setattr(process_tracker.tracker, "spawn", spawn)
    monkeypatch.setattr(ytdlp_wrapper, "download", original_wrapper_functions.download)
    return flags


def test_download_reports_its_information_once_before_the_progress(fake_engine):
    seen = []
    assert ytdlp_wrapper.download(URL, "o", "bestaudio", progress_callback=seen.append) == 0
    assert [list(p)[0] for p in seen if "info" in p] == ["info"] and "info" in seen[0]
    assert seen[0]["info"]["title"] == "歌名 — x"


def test_downloads_run_below_normal_priority(fake_engine):
    ytdlp_wrapper.download(URL, "o", "bestaudio")
    assert fake_engine[0] & subprocess.BELOW_NORMAL_PRIORITY_CLASS and fake_engine[0] & subprocess.CREATE_NO_WINDOW


def test_information_files_are_removed(fake_engine, tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    ytdlp_wrapper.download(URL, "o", "bestaudio")
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("ezdl_")] == []


@pytest.mark.parametrize("content", ["", "not json", "[1]", '{"title": '])
def test_unreadable_information_is_ignored(tmp_path, content):
    path = tmp_path / "x"
    path.write_text(content, encoding="utf-8")
    assert ytdlp_wrapper._read_info(str(path)) is None
    assert ytdlp_wrapper._read_info(str(tmp_path / "missing")) is None


def test_known_values_are_never_replaced():
    item = DownloadItem(url=URL, title="my title", uploader="me")
    info = {"title": "t", "uploader": "u", "thumbnail": "https://i/x.jpg", "duration": 65}
    assert apply_info(item, info)
    assert (item.title, item.uploader, item.thumbnail) == ("my title", "me", "https://i/x.jpg")
    assert item.duration_str.endswith("1:05")
    assert not apply_info(item, info)


@pytest.mark.parametrize("info", [{}, {"title": None, "uploader": 5, "thumbnail": "file:///x", "duration": "x"}, {"title": ""}])
def test_useless_information_changes_nothing(info):
    item = DownloadItem(url=URL, title=URL)
    apply_info(item, info)
    assert item.title == URL and item.uploader == "" and item.thumbnail == ""


@pytest.fixture
def manager(monkeypatch):
    m = DownloadManager(SettingsManager())
    yield m
    m.stop_all_downloads()


def test_only_waiting_items_are_looked_up_separately(manager, monkeypatch):
    submitted, go_on = [], threading.Event()
    monkeypatch.setattr(manager.info_fetcher, "submit", submitted.append)
    monkeypatch.setattr(manager, "_download_worker", lambda item, event=None: go_on.wait(5))
    ids = manager.add_batch_downloads([f"https://www.youtube.com/watch?v=abcdefghi{i:02d}" for i in range(5)])
    assert submitted == ids[2:]  # two run at the same time by default
    go_on.set()


def test_item_that_started_meanwhile_is_not_looked_up(manager, monkeypatch):
    monkeypatch.setattr(ytdlp_wrapper, "extract_info", lambda *a, **k: pytest.fail("asked YouTube twice"))
    manager.engine_gate = lambda: False
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)
    [item_id] = manager.add_batch_downloads([URL])
    manager.get_download_item(item_id).status = DownloadStatus.DOWNLOADING
    assert manager.info_fetcher._fetch_item_info(item_id) == "not-needed"
    manager.get_download_item(item_id).status = DownloadStatus.PENDING


def test_information_reaches_the_queue_and_listeners(manager, monkeypatch):
    manager.engine_gate = lambda: False
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)
    [item_id] = manager.add_batch_downloads([URL])
    item = manager.get_download_item(item_id)
    events = []
    manager.add_listener(lambda event, i: events.append((event, i)))
    manager._on_subprocess_progress({"info": {"title": "t"}}, item_id)
    assert item.title == URL and events == [], "only while it is downloading"
    item.status = DownloadStatus.DOWNLOADING
    manager._on_subprocess_progress({"info": {"title": "t"}}, item_id)
    assert item.title == "t" and item.progress == 0.0 and events == [("updated", item_id)]


# ---- unusable browsers ---------------------------------------------------------------------------------------


def test_browser_whose_cookies_cannot_be_read_is_skipped_next_time(manager, monkeypatch):
    asked = []
    monkeypatch.setattr(
        CookieManager, "get_cookie_options", lambda self, url=None, browser=None: {"cookiesfrombrowser": (browser,)}
    )

    def download(url, output, spec, extra_args=None, **kwargs):
        browser = extra_args[extra_args.index("--cookies-from-browser") + 1] if "--cookies-from-browser" in extra_args else None
        asked.append(browser)
        error = "ERROR: Sign in to confirm you're not a bot"
        if browser == "chrome" or browser == "edge":
            error = "ERROR: Failed to decrypt with DPAPI"
        ytdlp_wrapper._set_last_error(error)
        return 1

    monkeypatch.setattr(ytdlp_wrapper, "download", download)
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)

    def one(video):
        del asked[:]
        [item_id] = manager.add_batch_downloads([f"https://www.youtube.com/watch?v={video}"])
        assert wait_for(lambda: item_id not in manager.active_downloads)
        return item_id, list(asked)

    first, tried = one("aaaaaaaaaaa")
    assert tried == [None, "firefox", "edge", "chrome"]
    # Firefox could be read and was refused by YouTube: that can be different for the next song
    assert one("bbbbbbbbbbb")[1] == [None, "firefox"]
    del asked[:]
    manager.retry_download(first)
    assert wait_for(lambda: first not in manager.active_downloads and asked)
    assert asked == [None, "firefox", "edge", "chrome"], "a retry gives every browser another chance"
