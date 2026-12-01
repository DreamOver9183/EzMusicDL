# -*- coding: utf-8 -*-
"""My Music: one level of subfolders, sorting, recycle bin (M26, M27). Nothing is really recycled here."""

import ctypes
import os
import subprocess
import sys
import types
import time
import threading
from pathlib import Path

import pytest

from ytdlp_gui.core.settings_manager import SettingsManager

from ytdlp_gui.gui.library_controller import LibraryController
from ytdlp_gui.gui.library_model import (
    SORTS,
    ScanResult,
    Track,
    describe_track,
    filter_tracks,
    scan_library,
    scan_library_with_folders,
    sort_tracks,
    valid_sort,
)
from ytdlp_gui.utils import recycle_bin as rb
from ytdlp_gui.utils.recycle_bin import move_to_recycle_bin


def make(folder: Path, name: str, data: bytes = b"x", when: int = 1_600_000_000) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    os.utime(path, (when, when))
    return path


# ---- scanning ----------------------------------------------------------------------------------------------


def test_one_more_level_and_no_deeper(tmp_path):
    make(tmp_path, "top.mp3")
    make(tmp_path / "List A", "a.m4a")
    make(tmp_path / "List A" / "deeper", "hidden.mp3")
    make(tmp_path / "List B", "b.opus")
    make(tmp_path / "List B", "notes.txt")
    make(tmp_path / ".ezdl-0123456789abcdef", "unfinished.mp3")
    make(tmp_path / ".other", "x.mp3")
    found = scan_library_with_folders(tmp_path)
    assert sorted((t.name, t.folder) for t in found.tracks) == [("a", "List A"), ("b", "List B"), ("top", "")]
    assert [t.name for t in scan_library(tmp_path).tracks] == ["top"], "the volume page stays on the first level"


def test_links_are_not_entered(tmp_path):
    outside = tmp_path / "outside"
    make(outside, "secret.mp3")
    root = tmp_path / "root"
    make(root, "top.mp3")
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "List"), str(outside)], capture_output=True)
    assert result.returncode == 0
    assert [t.name for t in scan_library_with_folders(root).tracks] == ["top"]


def test_unreadable_playlist_does_not_hide_the_rest(tmp_path, monkeypatch):
    make(tmp_path, "top.mp3")
    make(tmp_path / "bad", "x.mp3")
    make(tmp_path / "good", "y.mp3")
    real = os.scandir

    def scandir(path):
        if Path(path).name == "bad":
            raise PermissionError("x")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert sorted(t.name for t in scan_library_with_folders(tmp_path).tracks) == ["top", "y"]


def track(name="n", folder="", mtime=1.0, size=1, ext=".mp3"):
    return Track(Path(f"C:/{folder}/{name}{ext}"), name, ext, ext[1:].upper(), size, mtime, folder)


def test_folder_is_shown_and_found():
    t = track("song", "My List")
    assert describe_track(t).endswith("· My List") and "My List" not in describe_track(track("song"))
    tracks = [t, track("other")]
    assert filter_tracks(tracks, "my song") == [t] and filter_tracks(tracks, "list") == [t]
    assert filter_tracks([track("a", "b")], "ab") == [], "name and folder are not glued together"


# ---- sorting -------------------------------------------------------------------------------------------------


TRACKS = [
    track("b", "", 2.0, 30, ".mp3"),
    track("A", "", 3.0, 10, ".opus"),
    track("c", "", 1.0, 20, ".m4a"),
    track("a", "", 2.0, 30, ".mp3"),
]


@pytest.mark.parametrize(
    "key, expected",
    [
        ("newest", [1, 3, 0, 2]),
        ("oldest", [2, 3, 0, 1]),
        ("name", [3, 1, 0, 2]),
        ("format", [2, 3, 0, 1]),
        ("size", [3, 0, 2, 1]),
        ("unknown", [1, 3, 0, 2]),
    ],
)
def test_sort(key, expected):
    before = list(TRACKS)
    assert sort_tracks(TRACKS, key) == [TRACKS[i] for i in expected]
    assert TRACKS == before


@pytest.mark.parametrize("value", [None, "", "x", 5, [], "newest"])
def test_unknown_order_is_the_default(value):
    assert valid_sort(value) == "newest" == SORTS[0][0]


def controller(tracks, **kwargs):
    c = LibraryController(
        lambda: "C:/music", scan=lambda f: ScanResult(list(tracks)), run_in_thread=lambda fn, *a: fn(*a), **kwargs
    )
    c.refresh()
    c.poll()
    return c


def test_controller_sorts_before_it_cuts_off():
    tracks = [track(f"{i:03d}", mtime=float(i)) for i in range(150)]
    c = controller(tracks)
    assert c.visible[0].name == "149" and c.hidden_count == 50
    c.set_sort("oldest")
    assert c.visible[0].name == "000" and len(c.visible) == 100
    c.set_query("14")
    assert [t.name for t in c.visible][:2] == ["014", "114"]
    c.refresh()
    c.poll()
    assert c.sort == "oldest" and c.visible[0].name == "014"


def test_saved_order_is_used_and_nonsense_is_not():
    assert controller(TRACKS, sort="size").visible[0].size == 30
    assert controller(TRACKS, sort="nonsense").sort == "newest"


# ---- recycle bin: rules ----------------------------------------------------------------------------------------


class Shell:
    """Windows, without moving anything. `recycle` removes the file like the real one does."""

    def __init__(self, **values):
        self.values = {"root": "C:\\", "type": 3, "bin": True, "guid": "{1}", "settings": {}, "result": (0, False), "works": True}
        self.values.update(values)
        self.recycled = []

    def drive_root(self, path):
        return self.values["root"]

    def drive_type(self, root):
        return self.values["type"]

    def has_bin(self, root):
        return self.values["bin"]

    def volume_guid(self, root):
        return self.values["guid"]

    def setting(self, key, name):
        return self.values["settings"].get(name)

    def recycle(self, path):
        self.recycled.append(path)
        if self.values["works"]:
            path.unlink()
        return self.values["result"]


@pytest.fixture
def song(tmp_path):
    return make(tmp_path, "song.mp3", b"music")


def attempt(path, shell, size=None, mtime=None):
    info = os.lstat(path) if os.path.lexists(path) else None
    return move_to_recycle_bin(
        path, info.st_size if size is None and info else size or 0, info.st_mtime if mtime is None and info else mtime or 0, shell
    )


def test_moves_exactly_this_file(song):
    other = make(song.parent, "song (2).mp3")
    shell = Shell()
    assert attempt(song, shell) == (True, "")
    assert shell.recycled == [song] and not song.exists() and other.exists()


@pytest.mark.parametrize(
    "values, message",
    [
        ({"root": ""}, rb.MSG_NO_BIN),
        ({"type": 2}, rb.MSG_NO_BIN),  # removable
        ({"type": 4}, rb.MSG_NO_BIN),  # network
        ({"type": 5}, rb.MSG_NO_BIN),
        ({"type": 0}, rb.MSG_NO_BIN),
        ({"type": 6}, rb.MSG_NO_BIN),
        ({"bin": False}, rb.MSG_NO_BIN),
        ({"guid": ""}, rb.MSG_NO_BIN),
        ({"settings": {"NukeOnDelete": 1}}, rb.MSG_BIN_OFF),
        ({"settings": {"NoRecycleFiles": 1}}, rb.MSG_BIN_OFF),
        ({"settings": {"MaxCapacity": 0}}, rb.MSG_TOO_LARGE),
    ],
)
def test_refuses_wherever_windows_would_delete_for_good(song, values, message):
    shell = Shell(**values)
    assert attempt(song, shell) == (False, message)
    assert shell.recycled == [] and song.read_bytes() == b"music"


def test_file_that_fits_into_the_bin_is_moved(song):
    assert attempt(song, Shell(settings={"MaxCapacity": 1, "NukeOnDelete": 0, "NoRecycleFiles": 0}))[0]


def test_capacity_is_counted_in_megabytes():
    shell = Shell(settings={"MaxCapacity": 3})
    assert rb._refusal(Path("C:\\a.mp3"), 3 * 1024 * 1024, shell) == ""
    assert rb._refusal(Path("C:\\a.mp3"), 3 * 1024 * 1024 + 1, shell) == rb.MSG_TOO_LARGE


@pytest.mark.parametrize("attribute", [0x400, 0x1000, 0x40000, 0x400000])
def test_files_of_a_cloud_drive_are_refused(song, monkeypatch, attribute):
    shell = Shell()
    real = os.lstat(song)
    fake = types.SimpleNamespace(
        st_mode=real.st_mode, st_size=real.st_size, st_mtime=real.st_mtime, st_file_attributes=0x20 | attribute
    )
    with monkeypatch.context() as m:
        m.setattr(rb.os, "lstat", lambda path: fake)
        result = move_to_recycle_bin(song, real.st_size, real.st_mtime, shell)
    assert result == (False, rb.MSG_CLOUD) and shell.recycled == [] and song.exists()


class Registry:
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE = "user", "machine"

    def __init__(self, **values):
        self.values = values

    def OpenKey(self, hive, key):
        import contextlib

        if self.values.get(hive) is PermissionError:
            raise PermissionError("denied")
        if hive not in self.values:
            raise FileNotFoundError(key)
        return contextlib.nullcontext(hive)

    def QueryValueEx(self, hive, name):
        return self.values[hive], 4


@pytest.mark.parametrize(
    "values, name, expected",
    [
        ({}, "NukeOnDelete", None),
        ({"user": 0}, "NukeOnDelete", 0),
        ({"user": 1}, "NukeOnDelete", 1),
        ({"machine": 1}, "NukeOnDelete", 1),
        ({"user": 0, "machine": 1}, "NoRecycleFiles", 1),
        ({"user": 1, "machine": 0}, "NoRecycleFiles", 1),
        ({"user": 10, "machine": 5}, "MaxCapacity", 5),
    ],
)
def test_the_more_careful_setting_counts(monkeypatch, values, name, expected):
    monkeypatch.setitem(sys.modules, "winreg", Registry(**values))
    assert rb.WindowsShell().setting("key", name) == expected


@pytest.mark.parametrize("values", [{"user": PermissionError}, {"machine": PermissionError, "user": 0}, {"user": b"\x01"}, {"user": "1"}])
def test_setting_that_cannot_be_read_means_no(song, monkeypatch, values):
    monkeypatch.setitem(sys.modules, "winreg", Registry(**values))

    class Unreadable(Shell):
        def setting(self, key, name):
            return rb.WindowsShell.setting(self, key, name)

    shell = Unreadable()
    assert attempt(song, shell) == (False, rb.MSG_NO_BIN) and shell.recycled == []


@pytest.mark.parametrize("text", ["C:\\List.\\a.mp3", "C:\\List \\a.mp3", "C:\\a.mp3.", "C:\\a.mp3 "])
def test_names_that_windows_reads_differently_are_refused(text):
    assert rb._refusal(Path(text), 1, Shell()) == rb.MSG_NOT_A_FILE


def test_length_is_counted_like_windows_does():
    text = "C:\\" + "\U0001f3b5" * 130 + ".mp3"
    assert len(text) < 259 and rb._refusal(Path(text), 1, Shell()) == rb.MSG_NO_BIN


@pytest.mark.parametrize("kind", ["size", "older", "newer"])
def test_refuses_a_file_that_is_not_the_one_in_the_list(song, kind):
    shell = Shell()
    info = os.lstat(song)
    size = info.st_size + 1 if kind == "size" else info.st_size
    mtime = info.st_mtime + {"size": 0, "older": 1, "newer": -1}[kind]
    assert move_to_recycle_bin(song, size, mtime, shell) == (False, rb.MSG_CHANGED)
    assert shell.recycled == [] and song.exists()


def test_refuses_links_folders_and_relative_paths(tmp_path, song):
    shell = Shell()
    folder = tmp_path / "folder"
    make(folder, "keep.mp3")
    link = tmp_path / "link"
    assert subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(folder)], capture_output=True).returncode == 0
    for path in (folder, link, Path("song.mp3"), tmp_path / "x" / ".." / "song.mp3", tmp_path):
        assert attempt(path, shell) == (False, rb.MSG_NOT_A_FILE), path
    assert move_to_recycle_bin(tmp_path / "missing.mp3", 1, 1.0, shell) == (False, rb.MSG_GONE)
    assert shell.recycled == [] and (folder / "keep.mp3").exists() and song.exists()


@pytest.mark.parametrize(
    "text", ["\\\\server\\share\\a.mp3", "\\\\?\\C:\\a.mp3", "C:\\" + "x" * 300 + ".mp3", "C:\\a*.mp3", "C:\\a?.mp3", "C:\\a.mp3\0D:\\b.mp3"]
)
def test_paths_that_mean_something_else_to_windows_are_refused(text):
    assert rb._refusal(Path(text), 1, Shell()) == rb.MSG_NO_BIN


@pytest.mark.parametrize(
    "result, message",
    [((0, True), rb.MSG_CANCELLED), ((32, False), rb.MSG_LOCKED), ((5, False), rb.MSG_FAILED), ((0, False), rb.MSG_FAILED)],
)
def test_file_that_is_still_there_was_not_moved(song, result, message):
    assert attempt(song, Shell(works=False, result=result)) == (False, message)


def test_never_raises(song):
    class Broken(Shell):
        def recycle(self, path):
            raise OSError("x")

    assert attempt(song, Broken()) == (False, rb.MSG_FAILED)
    for bad in (None, "", 5, "\0", b"x"):
        assert move_to_recycle_bin(bad, 1, 1.0, Shell())[0] is False


def test_no_way_to_delete_for_good():
    """The module asks Windows for the recycle bin, for a warning otherwise, and has no other deletion."""
    assert rb._FLAGS & 0x0040 and rb._FLAGS & 0x4000
    source = Path(rb.__file__).read_text(encoding="utf-8")
    for word in ("os.remove", "unlink", "rmtree", "rmdir", "DeleteFile", "send2trash", "os.rename", "os.replace"):
        assert word not in source, word
    assert source.count("SHFileOperationW") == 1


def test_structure_matches_windows():
    expected = 56 if ctypes.sizeof(ctypes.c_void_p) == 8 else 30
    assert ctypes.sizeof(rb._SHFILEOPSTRUCTW) in (expected, 32)
    assert rb._SHFILEOPSTRUCTW.pFrom.offset == (16 if ctypes.sizeof(ctypes.c_void_p) == 8 else 8)


@pytest.mark.parametrize("name", ["a.mp3", "夜曲.mp3", "\U0001f3b5.mp3"])
def test_list_of_files_has_a_second_zero_of_its_own(name):
    text = "C:\\" + name
    files = rb._file_list(Path(text))
    content = ctypes.wstring_at(files, ctypes.sizeof(files) // ctypes.sizeof(ctypes.c_wchar))
    assert content == text + "\0\0"


def test_list_of_files_is_what_windows_gets(song, monkeypatch):
    seen, addresses = [], []

    class Api:
        @staticmethod
        def SHFileOperationW(pointer):
            operation = ctypes.cast(pointer, ctypes.POINTER(rb._SHFILEOPSTRUCTW)).contents
            address = ctypes.c_void_p.from_buffer(operation, rb._SHFILEOPSTRUCTW.pFrom.offset).value
            addresses.append(address)
            seen.append((ctypes.wstring_at(address, len(str(song)) + 2), operation.wFunc, operation.fFlags))
            return 0

    monkeypatch.setattr(rb.ctypes, "windll", type("W", (), {"shell32": Api}))
    made = []
    real = rb._file_list
    monkeypatch.setattr(rb, "_file_list", lambda path: made.append(real(path)) or made[-1])
    rb.WindowsShell().recycle(song)
    assert addresses == [ctypes.addressof(made[0])], "Windows must get the list that ends correctly"
    assert seen == [(str(song) + "\0\0", 3, rb._FLAGS)] and song.exists()


def test_abort_is_reported_by_windows(song, monkeypatch):
    class Api:
        @staticmethod
        def SHFileOperationW(pointer):
            ctypes.cast(pointer, ctypes.POINTER(rb._SHFILEOPSTRUCTW)).contents.fAnyOperationsAborted = 1
            return 0

    monkeypatch.setattr(rb.ctypes, "windll", type("W", (), {"shell32": Api}))
    assert rb.WindowsShell().recycle(song) == (0, True)


def test_volume_page_lists_the_first_level_only(tmp_path):
    from ytdlp_gui.gui.normalize_controller import NormalizeController

    make(tmp_path / "music" / "List", "deep.mp3")
    make(tmp_path / "music", "top.mp3")
    c = NormalizeController(SettingsManager(), lambda: str(tmp_path / "music"))
    c.refresh()
    end = time.monotonic() + 10
    while not c.rows and time.monotonic() < end:
        c.poll()
        time.sleep(0.01)
    c.shutdown()
    assert [r.name for r in c.rows] == ["top"]


def test_folders_with_a_dot_at_the_end_are_not_listed(tmp_path, monkeypatch):
    """Windows reads "List." as "List": its songs would be shown twice, and moved from the other folder."""
    from ytdlp_gui.gui import library_model

    make(tmp_path / "music" / "List", "a.mp3")
    real = os.scandir

    class Entry:
        def __init__(self, entry, name):
            self._entry, self.name, self.path = entry, name, os.path.join(os.path.dirname(entry.path), name)

        def __getattr__(self, name):
            return getattr(self._entry, name)

    class Scan:
        def __init__(self, entries):
            self.entries = entries

        def __enter__(self):
            return iter(self.entries)

        def __exit__(self, *a):
            return None

    def scandir(path):
        with real(path) as it:
            entries = list(it)
        return Scan(entries + [Entry(e, e.name + end) for e in entries if e.is_dir() for end in (".", " ")])

    with monkeypatch.context() as m:
        m.setattr(library_model.os, "scandir", scandir)
        result = library_model.scan_library_with_folders(tmp_path / "music")
    assert [(t.folder, t.name) for t in result.tracks] == [("List", "a")]


# ---- controller ---------------------------------------------------------------------------------------------------


def test_recycling_runs_in_the_background_once_and_reports_once():
    jobs, calls = [], []
    c = LibraryController(
        lambda: "C:/m",
        scan=lambda f: ScanResult([]),
        run_in_thread=lambda fn, *a: jobs.append((fn, a)),
        recycle=lambda *a: (calls.append(a), (True, ""))[1],
    )
    t = track("a", "", 5.0, 7)
    assert c.recycle(t) and c.recycling and not c.recycle(t) and calls == [] and len(jobs) == 1
    jobs[0][0](*jobs[0][1])
    assert c.poll() and not c.recycling
    assert calls == [(t.path, 7, 5.0)] and c.pop_recycled() == (t, True, "") and c.pop_recycled() is None
    assert c.recycle(t)


def test_failure_and_closing():
    def broken(*args):
        raise RuntimeError("x")

    c = controller(TRACKS, recycle=broken)
    assert c.recycle(TRACKS[0])
    c.poll()
    assert c.pop_recycled() == (TRACKS[0], False, rb.MSG_FAILED)
    c.shutdown()
    assert not c.recycle(TRACKS[0])


def test_result_of_recycling_and_of_a_scan_can_arrive_together():
    go_on = threading.Event()
    c = LibraryController(
        lambda: "C:/m", scan=lambda f: ScanResult(list(TRACKS)), run_in_thread=lambda fn, *a: fn(*a), recycle=lambda *a: (True, "")
    )
    c.recycle(TRACKS[0])
    c.refresh()
    assert c.poll() and c.total == 4 and c.pop_recycled() is not None
    assert not c.poll() and not go_on.is_set()
