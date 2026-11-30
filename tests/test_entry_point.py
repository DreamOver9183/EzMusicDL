# -*- coding: utf-8 -*-
"""Packaged builds load no code from next to the executable; the window self-check is isolated (M15)."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

PROBE = """
import importlib.util, json, os, sys
repo, exe, frozen = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
sys.path.insert(0, os.path.join(repo, "src"))
spec = importlib.util.spec_from_file_location("entry", os.path.join(repo, "main.py"))
before = list(sys.path)
if frozen:
    sys.frozen, sys.executable = True, exe
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print(json.dumps([before, sys.path, os.environ["PATH"].split(os.pathsep)[0]]))
"""


def _probe(tmp_path, frozen, with_src):
    folder = tmp_path / "app"
    (folder / "bin").mkdir(parents=True)
    if with_src:
        (folder / "src").mkdir()
    result = subprocess.run(
        [sys.executable, "-c", PROBE, str(REPO), str(folder / "EasyMusicDL.exe"), "1" if frozen else "0"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return folder, json.loads(result.stdout.splitlines()[-1])


@pytest.mark.parametrize("with_src", [True, False])
def test_packaged_build_adds_nothing_to_the_module_path(tmp_path, with_src):
    folder, (before, after, first_path) = _probe(tmp_path, True, with_src)
    assert after == before
    assert not [p for p in after if p and Path(p).resolve().is_relative_to(folder.resolve())]
    assert Path(first_path) == folder / "bin"


def test_source_run_still_finds_the_package(tmp_path):
    code = PROBE.replace('sys.path.insert(0, os.path.join(repo, "src"))', "")
    result = subprocess.run(
        [sys.executable, "-c", code, str(REPO), "", "0"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    before, after, _ = json.loads(result.stdout.splitlines()[-1])
    assert after[0] == str(REPO / "src") and after[0] not in before


ISOLATE = """
import json, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ytdlp_gui.utils import paths
paths.set_isolated_root(Path(sys.argv[2]))
names = ("get_app_root", "get_bin_dir", "get_data_dir", "get_logs_dir", "get_default_downloads_dir")
print(json.dumps([str(getattr(paths, n)()) for n in names]))
"""


def test_isolated_root_redirects_every_folder(tmp_path):
    # In a fresh process: the test fixtures replace some of these functions
    root = tmp_path / "isolated"
    result = subprocess.run(
        [sys.executable, "-c", ISOLATE, str(REPO / "src"), str(root)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    folders = [Path(p) for p in json.loads(result.stdout)]
    assert len(folders) == 5 and all(p.is_relative_to(root.resolve()) for p in folders)


def test_selfcheck_never_overwrites_a_file(tmp_path):
    from ytdlp_gui.selfcheck import run_ui_selfcheck

    target = tmp_path / "report.json"
    target.write_text("keep", encoding="utf-8")
    assert run_ui_selfcheck(str(target)) == 2
    assert target.read_text(encoding="utf-8") == "keep"
    assert run_ui_selfcheck(str(tmp_path / "missing" / "report.json")) == 2


SELFCHECK = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
from ytdlp_gui import selfcheck
action = sys.argv[3]

def fake_pages(report):
    from ytdlp_gui.utils import paths
    report["root"] = str(paths.get_app_root())
    report["cwd"] = os.getcwd()
    from ytdlp_gui.core.cookie_manager import CookieManager
    from ytdlp_gui.core.download_manager import DownloadManager
    report["cookies"] = CookieManager._get_cookie_file_paths(None)
    report["start"] = [DownloadManager.start(None), DownloadManager._process_queue(None)]
    report["downloads"] = str(paths.get_default_downloads_dir())
    if action != "empty":
        report["pages"]["parse"] = ["hidden widget"] if action == "hidden" else []
    if action == "callback":
        report["callback_errors"].append("x")
    if action == "error":
        raise ValueError("x")
    if action in ("socket", "popen", "startfile", "dialog", "clipboard"):
        try:
            if action == "socket":
                import socket; socket.create_connection(("127.0.0.1", 9))
            elif action == "popen":
                import subprocess; subprocess.run([sys.executable, "--version"])
            elif action == "startfile":
                os.startfile("x")
            elif action == "dialog":
                from tkinter import messagebox; messagebox.askyesno("x", "y")
            else:
                import tkinter; tkinter.Misc.clipboard_append(None, "x")
        except Exception:
            pass

selfcheck._check_pages = fake_pages
sys.exit(selfcheck.run_ui_selfcheck(sys.argv[2]))
"""


@pytest.mark.parametrize(
    "action, code",
    [
        ("nothing", 0),
        ("empty", 1),
        ("hidden", 1),
        ("callback", 1),
        ("error", 1),
        ("socket", 1),
        ("popen", 1),
        ("startfile", 1),
        ("dialog", 1),
        ("clipboard", 1),
    ],
)
def test_selfcheck_is_isolated_and_fails_on_any_problem(tmp_path, action, code):
    # In a fresh process: the self-check replaces functions for the rest of the process
    target = tmp_path / "report.json"
    result = subprocess.run(
        [sys.executable, "-c", SELFCHECK, str(REPO / "src"), str(target), action],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        timeout=60,
    )
    assert result.returncode == code, result.stderr
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["ok"] is (code == 0)
    blocked = {
        "socket": "create_connection",
        "popen": "Popen",
        "startfile": "startfile",
        "dialog": "askyesno",
        "clipboard": "clipboard_append",
    }
    assert report["forbidden"] == ([blocked[action]] if action in blocked else [])
    assert report["cookies"] == [] and report["start"] == [None, None]
    for key in ("root", "cwd", "downloads"):
        assert "ezdl_selfcheck_" in report[key] and not Path(report[key]).exists()


def test_tk_callback_errors_reach_the_report(monkeypatch):
    from ytdlp_gui import selfcheck
    from ytdlp_gui.gui import main_window

    class Root:
        report_callback_exception = None

        def update(self):
            try:
                raise ValueError("from a callback")
            except ValueError as e:
                self.report_callback_exception(type(e), e, e.__traceback__)

    class App:
        PAGE_KEYS = ()

        def __init__(self, **kwargs):
            self.root = Root()

        def on_closing(self):
            pass

    monkeypatch.setattr(main_window, "YTDLPGUIApp", App)
    report = {"callback_errors": [], "pages": {}}
    selfcheck._check_pages(report)
    assert len(report["callback_errors"]) == 1 and "from a callback" in report["callback_errors"][0]


@pytest.mark.network  # opens a real window; needs an interactive desktop
def test_selfcheck_shows_every_page(tmp_path):
    target = tmp_path / "report.json"
    result = subprocess.run(
        [sys.executable, str(REPO / "main.py"), "--ui-selfcheck", str(target)],
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
    )
    report = json.loads(target.read_text(encoding="utf-8"))
    assert report["ok"] and result.returncode == 0, report
    assert set(report["pages"]) >= {"parse", "queue", "library", "normalize", "settings"}
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == ["report.json"]
