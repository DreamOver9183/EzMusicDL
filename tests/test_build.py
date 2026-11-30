# -*- coding: utf-8 -*-
"""
Tests for build script, PyInstaller packaging configuration, and clean_build safety (M11b).
All file operations strictly isolated within tmp_path.
"""

import re
import fnmatch
import importlib.util
import os
from pathlib import Path
import pkgutil
import platform
from typing import Set
import zipfile
import pytest


def _load_build_module():
    """Load build.py via absolute path so cwd changes do not break loading."""
    repo_root = Path(__file__).resolve().parent.parent
    build_py = repo_root / "build.py"
    assert build_py.exists(), f"build.py not found at {build_py}"
    spec = importlib.util.spec_from_file_location("build_script", str(build_py))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hidden_imports_matches_walk_packages():
    """Verify hidden imports exactly match active ytdlp_gui modules from walk_packages."""
    build_mod = _load_build_module()
    hidden_imports = set(build_mod.get_hidden_imports())

    import ytdlp_gui

    walked_modules = {
        name
        for _, name, _ in pkgutil.walk_packages(
            path=ytdlp_gui.__path__,
            prefix=f"{ytdlp_gui.__name__}.",
        )
    }
    expected_ytdlp_modules = walked_modules | {"ytdlp_gui"}

    actual_ytdlp_modules = {
        m for m in hidden_imports if m == "ytdlp_gui" or m.startswith("ytdlp_gui.")
    }

    missing = expected_ytdlp_modules - actual_ytdlp_modules
    extra = actual_ytdlp_modules - expected_ytdlp_modules

    assert not missing and not extra, (
        f"Hidden imports mismatch with walk_packages!\n"
        f"Missing ({len(missing)}): {sorted(missing)}\n"
        f"Extra ({len(extra)}): {sorted(extra)}"
    )


def test_clean_build_selective_deletion(tmp_path: Path):
    """
    Verify clean_build only removes build_dir, dist/EasyMusicDL, current zip/sha256, and spec_path,
    preserving EasyMusicDL.rar, other version zips, other directories, and other .spec files.
    """
    build_mod = _load_build_module()

    fake_build_dir = tmp_path / "build"
    fake_build_dir.mkdir()
    (fake_build_dir / "temp_obj.o").write_text("dummy build obj")

    fake_dist_dir = tmp_path / "dist"
    fake_dist_dir.mkdir()

    # 1. dist/EasyMusicDL/ (must be deleted)
    app_dist = fake_dist_dir / "EasyMusicDL"
    app_dist.mkdir()
    (app_dist / "EasyMusicDL.exe").write_text("dummy exe")

    # 2. dist/EasyMusicDL-v<version>-win64-portable.zip & .sha256 (must be deleted)
    version = "1.2.3"
    cur_zip = fake_dist_dir / f"EasyMusicDL-v{version}-win64-portable.zip"
    cur_zip.write_text("dummy current zip")
    cur_sha = fake_dist_dir / f"EasyMusicDL-v{version}-win64-portable.zip.sha256"
    cur_sha.write_text("dummy current sha")

    # 3. spec_path (must be deleted)
    fake_spec = tmp_path / "EasyMusicDL.spec"
    fake_spec.write_text("dummy spec")

    # Items that MUST BE PRESERVED:
    rar_file = fake_dist_dir / "EasyMusicDL.rar"
    rar_file.write_text("dummy rar archive to preserve")

    other_zip = fake_dist_dir / "EasyMusicDL-v0.9.0-win64-portable.zip"
    other_zip.write_text("dummy other version zip")
    other_sha = fake_dist_dir / "EasyMusicDL-v0.9.0-win64-portable.zip.sha256"
    other_sha.write_text("dummy other version sha")

    other_dir = fake_dist_dir / "custom_release"
    other_dir.mkdir()
    (other_dir / "notes.txt").write_text("release notes")

    other_spec = tmp_path / "other.spec"
    other_spec.write_text("other spec to preserve")

    # Assert all four path arguments are strictly inside tmp_path before calling
    for p in (fake_build_dir, fake_dist_dir, fake_spec):
        assert str(p.resolve()).startswith(str(tmp_path.resolve())), f"{p} not in tmp_path"

    # Call clean_build passing all 4 arguments explicitly
    build_mod.clean_build(
        build_dir=fake_build_dir,
        dist_dir=fake_dist_dir,
        version=version,
        spec_path=fake_spec,
    )

    # Verify deleted items
    assert not fake_build_dir.exists(), "build_dir was not removed"
    assert not app_dist.exists(), "dist/EasyMusicDL was not removed"
    assert not cur_zip.exists(), "current version zip was not removed"
    assert not cur_sha.exists(), "current version sha256 was not removed"
    assert not fake_spec.exists(), "spec_path was not removed"

    # Verify preserved items
    assert rar_file.exists(), "EasyMusicDL.rar must be preserved"
    assert other_zip.exists(), "Other version zip must be preserved"
    assert other_sha.exists(), "Other version sha256 must be preserved"
    assert other_dir.exists() and (other_dir / "notes.txt").exists(), "Other dist subfolders must be preserved"
    assert other_spec.exists(), "Other .spec files must be preserved"


def test_clean_build_junction_not_recursed(tmp_path: Path):
    """Verify clean_build stops with error when target is a junction and does not delete target files."""
    build_mod = _load_build_module()

    # Target directory that must NOT have its contents deleted
    target_dir = tmp_path / "real_target"
    target_dir.mkdir()
    canary_file = target_dir / "canary.txt"
    canary_file.write_text("CANARY DO NOT DELETE", encoding="utf-8")

    link_dir = tmp_path / "build"
    # Create junction without mklink /J
    created = False
    is_windows = platform.system() == "Windows"
    win_err = None
    if is_windows:
        try:
            import _winapi
            _winapi.CreateJunction(str(target_dir), str(link_dir))
            created = True
        except Exception as e:
            win_err = e
    if not created:
        try:
            os.symlink(str(target_dir), str(link_dir), target_is_directory=True)
            created = True
        except OSError:
            pass

    if not created:
        if is_windows:
            pytest.fail(f"Failed to create junction on Windows: {win_err}")
        else:
            pytest.skip("Junction/symlink creation not supported in this environment")

    # Verify junction link can read target canary
    assert (link_dir / "canary.txt").read_text(encoding="utf-8") == "CANARY DO NOT DELETE"

    fake_dist = tmp_path / "dist"
    fake_dist.mkdir()
    fake_spec = tmp_path / "test.spec"
    fake_spec.write_text("spec")

    # Assert paths in tmp_path
    for p in (link_dir, fake_dist, fake_spec):
        assert str(p.resolve()).startswith(str(tmp_path.resolve()))

    # Expect clean_build to stop and report error
    with pytest.raises((RuntimeError, OSError)):
        build_mod.clean_build(
            build_dir=link_dir,
            dist_dir=fake_dist,
            version="1.0.0",
            spec_path=fake_spec,
        )

    # CRITICAL: Verify canary file in target destination was NOT deleted
    assert canary_file.exists(), "Target file in junction destination was deleted!"
    assert canary_file.read_text(encoding="utf-8") == "CANARY DO NOT DELETE"


def test_clean_build_internal_junction_removed_without_deleting_target(tmp_path: Path):
    """
    Verify clean_build removes an internal junction inside dist/EasyMusicDL/
    without recursing into or modifying the junction destination.
    """
    build_mod = _load_build_module()

    # Destination directory outside dist/EasyMusicDL
    target_dir = tmp_path / "external_junction_target"
    target_dir.mkdir()
    target_file = target_dir / "safe_data.txt"
    target_content = "CRITICAL_EXTERNAL_DATA_DO_NOT_DELETE"
    target_file.write_text(target_content, encoding="utf-8")

    fake_build = tmp_path / "build"
    fake_build.mkdir()

    fake_dist = tmp_path / "dist"
    fake_dist.mkdir()
    app_dist = fake_dist / "EasyMusicDL"
    app_dist.mkdir()
    (app_dist / "EasyMusicDL.exe").write_text("app binary")

    internal_link = app_dist / "linked_folder"

    is_windows = platform.system() == "Windows"
    created = False
    win_err = None
    if is_windows:
        try:
            import _winapi
            _winapi.CreateJunction(str(target_dir), str(internal_link))
            created = True
        except Exception as e:
            win_err = e
    if not created:
        try:
            os.symlink(str(target_dir), str(internal_link), target_is_directory=True)
            created = True
        except OSError:
            pass

    if not created:
        if is_windows:
            pytest.fail(f"Failed to create junction on Windows: {win_err}")
        else:
            pytest.skip("Junction/symlink creation not supported in this environment")

    # Verify junction link is functioning before test
    assert (internal_link / "safe_data.txt").exists()
    assert (internal_link / "safe_data.txt").read_text(encoding="utf-8") == target_content

    fake_spec = tmp_path / "EasyMusicDL.spec"
    fake_spec.write_text("spec")

    # Assert all paths within tmp_path before calling
    for p in (fake_build, fake_dist, fake_spec, target_dir, target_file, app_dist, internal_link):
        assert str(p.resolve()).startswith(str(tmp_path.resolve()))

    build_mod.clean_build(
        build_dir=fake_build,
        dist_dir=fake_dist,
        version="1.0.0",
        spec_path=fake_spec,
    )

    # Junction link and app_dist must be gone
    assert not app_dist.exists(), "dist/EasyMusicDL was not removed"
    assert not internal_link.exists(), "Internal junction was not removed"

    # Destination directory and file must be completely intact
    assert target_dir.exists(), "Junction destination directory was removed!"
    assert target_file.exists(), "File inside junction destination was removed!"
    assert target_file.read_text(encoding="utf-8") == target_content


def test_create_portable_zip_excludes_cookies_and_bin_engines(tmp_path: Path):
    """
    Verify create_portable_zip includes normal files but excludes any *cookies*.txt,
    bin engines, data/, logs/, and .update_backup/.
    """
    build_mod = _load_build_module()

    package_dir = tmp_path / "EasyMusicDL"
    package_dir.mkdir()

    # Normal files that MUST be in zip
    (package_dir / "EasyMusicDL.exe").write_text("fake binary")
    (package_dir / "readme.txt").write_text("fake readme")
    assets_dir = package_dir / "assets"
    assets_dir.mkdir()
    (assets_dir / "logo.png").write_text("fake logo")

    # Excluded cookie files (various casings)
    (package_dir / "cookies.txt").write_text("secret cookie 1")
    (package_dir / "my_cookies.txt").write_text("secret cookie 2")
    (package_dir / "YouTube-Cookies.TXT").write_text("secret cookie 3")

    # Excluded dirs with contents
    data_dir = package_dir / "data"
    data_dir.mkdir()
    (data_dir / "settings.json").write_text("secret user settings")

    logs_dir = package_dir / "logs"
    logs_dir.mkdir()
    (logs_dir / "app.log").write_text("secret logs")

    backup_dir = package_dir / ".update_backup"
    backup_dir.mkdir()
    (backup_dir / "old_backup.dll").write_text("backup")

    # Excluded bin engines
    bin_dir = package_dir / "bin"
    bin_dir.mkdir()
    (bin_dir / "yt-dlp.exe").write_text("fake yt-dlp")
    (bin_dir / "ffmpeg.exe").write_text("fake ffmpeg")
    (bin_dir / "ffprobe.exe").write_text("fake ffprobe")
    (bin_dir / "deno.exe").write_text("fake deno")
    # Allowed file in bin (if any non-engine file exists)
    (bin_dir / "bin_helper.txt").write_text("helper")

    out_dir = tmp_path / "dist"
    version = "2.0.0"

    zip_path, sha_path = build_mod.create_portable_zip(package_dir, version, out_dir=out_dir)

    assert zip_path.exists()
    assert sha_path.exists()

    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()

        # 1. First assert normal files ARE in zip (prevent empty/trivial pass)
        assert "EasyMusicDL/EasyMusicDL.exe" in namelist
        assert "EasyMusicDL/readme.txt" in namelist
        assert "EasyMusicDL/assets/logo.png" in namelist
        assert "EasyMusicDL/bin/bin_helper.txt" in namelist

        # 2. Assert cookie files are completely excluded
        for name in namelist:
            file_name = Path(name).name.lower()
            assert not fnmatch.fnmatch(file_name, "*cookie*.txt"), f"Cookie file found in zip: {name}"

        # 3. Assert data/ and logs/ files are not in zip (only empty dir entries allowed)
        for name in namelist:
            if name.startswith("EasyMusicDL/data/") and name != "EasyMusicDL/data/":
                pytest.fail(f"File inside data/ found in zip: {name}")
            if name.startswith("EasyMusicDL/logs/") and name != "EasyMusicDL/logs/":
                pytest.fail(f"File inside logs/ found in zip: {name}")
            if ".update_backup" in name:
                pytest.fail(f"Backup file found in zip: {name}")

        # 4. Assert bin engines are excluded
        for excluded_bin in ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"):
            assert f"EasyMusicDL/bin/{excluded_bin}" not in namelist, f"Bin engine {excluded_bin} found in zip"


def test_create_portable_zip_case_insensitive_exclusions(tmp_path: Path):
    """
    Verify create_portable_zip excludes case-variant Data/, LOGS/, Bin/yt-dlp.exe,
    .Update_Backup/, cookie.txt, and My_Cookie.TXT while preserving normal files.
    """
    build_mod = _load_build_module()

    package_dir = tmp_path / "EasyMusicDL"
    package_dir.mkdir()

    # Normal files that MUST be in zip
    (package_dir / "app.exe").write_text("executable")
    (package_dir / "readme.txt").write_text("readme")

    # Case-variant excluded directories and files
    data_dir = package_dir / "Data"
    data_dir.mkdir()
    (data_dir / "user_settings.json").write_text("settings")

    logs_dir = package_dir / "LOGS"
    logs_dir.mkdir()
    (logs_dir / "output.log").write_text("logs")

    bin_dir = package_dir / "Bin"
    bin_dir.mkdir()
    (bin_dir / "yt-dlp.exe").write_text("engine binary")

    backup_dir = package_dir / ".Update_Backup"
    backup_dir.mkdir()
    (backup_dir / "backup.bin").write_text("backup")

    (package_dir / "cookie.txt").write_text("single cookie")
    (package_dir / "My_Cookie.TXT").write_text("custom cookie")

    out_dir = tmp_path / "dist"
    version = "3.0.0"

    # Assert paths within tmp_path before calling
    for p in (package_dir, out_dir):
        assert str(p.resolve()).startswith(str(tmp_path.resolve()))

    zip_path, sha_path = build_mod.create_portable_zip(package_dir, version, out_dir=out_dir)

    assert zip_path.exists()
    assert sha_path.exists()

    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()

        # 1. First assert normal files ARE in zip
        assert "EasyMusicDL/app.exe" in namelist
        assert "EasyMusicDL/readme.txt" in namelist

        # 2. Assert case-variant Data/ and LOGS/ files not in zip
        for name in namelist:
            if name.lower().startswith("easymusicdl/data/") and name != "EasyMusicDL/data/":
                pytest.fail(f"File inside Data/ found in zip: {name}")
            if name.lower().startswith("easymusicdl/logs/") and name != "EasyMusicDL/logs/":
                pytest.fail(f"File inside LOGS/ found in zip: {name}")
            if ".update_backup" in name.lower():
                pytest.fail(f"File inside .Update_Backup/ found in zip: {name}")

        # 3. Assert Bin/yt-dlp.exe not in zip
        assert "EasyMusicDL/Bin/yt-dlp.exe" not in namelist
        assert "EasyMusicDL/bin/yt-dlp.exe" not in namelist

        # 4. Assert cookie.txt and My_Cookie.TXT not in zip
        for name in namelist:
            file_name = Path(name).name.lower()
            assert not fnmatch.fnmatch(file_name, "*cookie*.txt"), f"Cookie file found in zip: {name}"


def test_create_portable_zip_does_not_follow_junction(tmp_path: Path):
    """
    Verify create_portable_zip does not recurse into junctions inside the package directory,
    ensuring external files pointed to by junctions are not included in the release zip.
    """
    build_mod = _load_build_module()

    # External target directory containing an external dummy file
    external_target = tmp_path / "external_data_folder"
    external_target.mkdir()
    (external_target / "secret_external_file.txt").write_text("EXTERNAL_SECRET_DATA", encoding="utf-8")

    # Package directory
    package_dir = tmp_path / "EasyMusicDL"
    package_dir.mkdir()

    # Normal files that MUST be in zip (premise)
    (package_dir / "app.exe").write_text("dummy executable", encoding="utf-8")
    (package_dir / "readme.txt").write_text("dummy readme", encoding="utf-8")

    # Junction inside package_dir pointing to external_target
    junction_folder = package_dir / "junction_linked"

    is_windows = platform.system() == "Windows"
    created = False
    win_err = None
    if is_windows:
        try:
            import _winapi
            _winapi.CreateJunction(str(external_target), str(junction_folder))
            created = True
        except Exception as e:
            win_err = e
    if not created:
        try:
            os.symlink(str(external_target), str(junction_folder), target_is_directory=True)
            created = True
        except OSError:
            pass

    if not created:
        if is_windows:
            pytest.fail(f"Failed to create junction on Windows: {win_err}")
        else:
            pytest.skip("Junction/symlink creation not supported in this environment")

    # Verify junction link is readable before packaging
    assert (junction_folder / "secret_external_file.txt").exists()

    out_dir = tmp_path / "dist"
    version = "5.0.0"

    # All paths strictly inside tmp_path
    for p in (external_target, package_dir, junction_folder, out_dir):
        assert str(p.resolve()).startswith(str(tmp_path.resolve()))

    zip_path, sha_path = build_mod.create_portable_zip(package_dir, version, out_dir=out_dir)

    assert zip_path.exists()
    assert sha_path.exists()

    with zipfile.ZipFile(zip_path, "r") as zf:
        namelist = zf.namelist()

        # 1. Assert normal files ARE in zip (premise)
        assert "EasyMusicDL/app.exe" in namelist
        assert "EasyMusicDL/readme.txt" in namelist

        # 2. Assert junction destination files and junction itself are NOT in zip
        for name in namelist:
            assert "secret_external_file.txt" not in name, f"File from junction target found in zip: {name}"
            assert "junction_linked" not in name, f"Junction directory entry found in zip: {name}"


def test_portable_zip_includes_the_license(tmp_path: Path):
    """MIT requires the copyright notice in every distributed copy (M12)."""
    build_mod = _load_build_module()
    package_dir = tmp_path / "dist" / "EasyMusicDL"

    build_mod.write_portable_helpers(package_dir)
    zip_path, _ = build_mod.create_portable_zip(package_dir, "1.0.0", tmp_path / "dist")

    source = (Path(__file__).resolve().parent.parent / "LICENSE").read_bytes()
    assert b"Copyright (c)" in source
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.read("EasyMusicDL/LICENSE.txt") == source


def test_missing_license_fails_the_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    build_mod = _load_build_module()
    monkeypatch.setattr(build_mod, "LICENSE_FILE", tmp_path / "no-such-license")

    with pytest.raises(FileNotFoundError):
        build_mod.write_portable_helpers(tmp_path / "dist" / "EasyMusicDL")


def test_ci_creates_a_draft_release():
    """A pushed tag must not publish to users before the build is verified (M12)."""
    workflow = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "build.yml"
    lines = [line.strip() for line in workflow.read_text(encoding="utf-8").splitlines()]
    settings = [line for line in lines if not line.startswith("#")]

    assert sum(line.startswith("uses: softprops/action-gh-release@") for line in
               (item.lstrip("- ") for item in settings)) == 1
    assert "draft: true" in settings
    assert not any(line.startswith("generate_release_notes:") for line in settings)


def _workflow_jobs():
    workflow = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "build.yml"
    head, jobs = workflow.read_text(encoding="utf-8").split("\njobs:\n")
    blocks = {}
    for line in jobs.splitlines():
        if line.startswith("  ") and not line.startswith("   ") and line.rstrip().endswith(":"):
            name = line.strip()[:-1]
            blocks[name] = []
        elif line.strip():
            blocks[name].append(line.strip())
    return head, blocks


def test_package_and_release_wait_for_the_tests():
    head, jobs = _workflow_jobs()
    assert set(jobs) == {"test", "build", "release"}
    # The exact line: "pytest ...; exit 0" would hide every failure
    assert "run: python -m pytest tests -q -rs" in jobs["test"]
    for job in ("test", "build"):
        assert not any(line.startswith(("continue-on-error", "permissions")) for line in jobs[job])
    assert not any(line.startswith("if:") for line in jobs["test"])
    triggers = [line.strip() for line in head.split("\non:\n")[1].split("\npermissions:")[0].splitlines()]
    assert triggers[:5] == ["push:", "branches:", "- main", "tags:", "- 'v*'"]
    tag_only = "if: startsWith(github.ref, 'refs/tags/v')"
    assert "needs: test" in jobs["build"] and tag_only in jobs["build"]
    assert "needs: build" in jobs["release"] and tag_only in jobs["release"]
    # Only the release job may write to the repository
    assert "contents: read" in head and "contents: write" not in head
    assert "contents: write" in jobs["release"] and "contents: write" not in jobs["build"] + jobs["test"]


def test_ci_versions_are_pinned_and_cover_the_requirements():
    root = Path(__file__).resolve().parent.parent
    lines = [l.strip() for l in (root / "requirements-build.txt").read_text(encoding="utf-8").splitlines()]
    pins = [l for l in lines if l and not l.startswith("#")]
    assert pins and all(re.fullmatch(r"[A-Za-z0-9._-]+==[0-9][A-Za-z0-9.]*", l) for l in pins), pins
    names = {l.split("==")[0].lower() for l in pins}
    required = re.findall(r"^([A-Za-z0-9._-]+)>=", (root / "requirements.txt").read_text(encoding="utf-8"), re.M)
    assert required and {r.lower() for r in required} <= names
    _, jobs = _workflow_jobs()
    for job in ("test", "build"):
        installs = [line for line in jobs[job] if "pip install" in line]
        assert installs == ["python -m pip install -r requirements-build.txt"]
