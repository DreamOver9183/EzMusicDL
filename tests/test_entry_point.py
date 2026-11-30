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
    with pytest.raises(FileExistsError):
        run_ui_selfcheck(str(target))
    assert target.read_text(encoding="utf-8") == "keep"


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
