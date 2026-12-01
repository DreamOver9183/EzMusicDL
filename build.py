#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build Script for 音樂下載工具 (EasyMusicDL) - Portable --onedir Windows package.
Supports --zip to produce EasyMusicDL-v<version>-win64-portable.zip and .sha256.
"""

import argparse
import fnmatch
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from typing import List, Tuple, Union
import zipfile

APP_NAME = "EasyMusicDL"
BUILD_DIR = Path("build")
DIST_DIR = Path("dist")
ASSETS_DIR = Path("assets")
LICENSE_FILE = Path(__file__).resolve().parent / "LICENSE"
EXCLUDED_BIN_FILES = frozenset({"yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe"})


def read_app_version() -> str:
    """Read single-source version string from src/ytdlp_gui/__init__.py."""
    init_file = Path(__file__).resolve().parent / "src" / "ytdlp_gui" / "__init__.py"
    if not init_file.exists():
        init_file = Path("src") / "ytdlp_gui" / "__init__.py"
    if init_file.exists():
        content = init_file.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', content)
        if m:
            return m.group(1).strip()
    return "0.0.0"


APP_VERSION = read_app_version()


def get_hidden_imports() -> List[str]:
    """Return complete list of hidden imports for PyInstaller packaging."""
    return [
        "customtkinter",
        "darkdetect",
        "PIL._tkinter_finder",
        "tkinter",
        "tkinter.ttk",
        "sqlite3",
        "json",
        "threading",
        "queue",
        "logging.handlers",
        "packaging",
        "packaging.version",
        "requests",
        "ytdlp_gui",
        "ytdlp_gui.main",
        "ytdlp_gui.selfcheck",
        "ytdlp_gui.core",
        "ytdlp_gui.core.audio_formats",
        "ytdlp_gui.core.auto_normalize",
        "ytdlp_gui.core.binary_manager",
        "ytdlp_gui.core.cookie_manager",
        "ytdlp_gui.core.cookie_status",
        "ytdlp_gui.core.download_manager",
        "ytdlp_gui.core.duplicate_check",
        "ytdlp_gui.core.engine_service",
        "ytdlp_gui.core.file_names",
        "ytdlp_gui.core.gain_errors",
        "ytdlp_gui.core.history_manager",
        "ytdlp_gui.core.info_fetcher",
        "ytdlp_gui.core.input_classifier",
        "ytdlp_gui.core.loudness",
        "ytdlp_gui.core.mp3_gain",
        "ytdlp_gui.core.opus_gain",
        "ytdlp_gui.core.process_tracker",
        "ytdlp_gui.core.settings_manager",
        "ytdlp_gui.core.task_files",
        "ytdlp_gui.core.title_cleaner",
        "ytdlp_gui.core.update_checker",
        "ytdlp_gui.core.volume_normalizer",
        "ytdlp_gui.core.ytdlp_folder",
        "ytdlp_gui.core.ytdlp_wrapper",
        "ytdlp_gui.gui",
        "ytdlp_gui.gui.history_controller",
        "ytdlp_gui.gui.icons",
        "ytdlp_gui.gui.library_controller",
        "ytdlp_gui.gui.library_model",
        "ytdlp_gui.gui.main_thread_gc",
        "ytdlp_gui.gui.main_window",
        "ytdlp_gui.gui.normalize_controller",
        "ytdlp_gui.gui.queue_view_model",
        "ytdlp_gui.gui.settings_controller",
        "ytdlp_gui.gui.theme",
        "ytdlp_gui.gui.thumbnail_loader",
        "ytdlp_gui.gui.ui_event_bridge",
        "ytdlp_gui.gui.window_geometry",
        "ytdlp_gui.gui.workbench_controller",
        "ytdlp_gui.gui.components",
        "ytdlp_gui.gui.components.batch_dialog",
        "ytdlp_gui.gui.components.edit_song_dialog",
        "ytdlp_gui.gui.components.engine_banner",
        "ytdlp_gui.gui.components.history_view",
        "ytdlp_gui.gui.components.my_music_view",
        "ytdlp_gui.gui.components.normalize_view",
        "ytdlp_gui.gui.components.parser_workbench_view",
        "ytdlp_gui.gui.components.queue_card",
        "ytdlp_gui.gui.components.queue_panel",
        "ytdlp_gui.gui.components.queue_view",
        "ytdlp_gui.gui.components.settings_view",
        "ytdlp_gui.gui.components.sidebar_nav",
        "ytdlp_gui.gui.components.status_bar",
        "ytdlp_gui.utils",
        "ytdlp_gui.utils.atomic_replace",
        "ytdlp_gui.utils.background_writer",
        "ytdlp_gui.utils.error_translations",
        "ytdlp_gui.utils.lazy",
        "ytdlp_gui.utils.logger",
        "ytdlp_gui.utils.notifications",
        "ytdlp_gui.utils.paths",
        "ytdlp_gui.utils.recycle_bin",
        "ytdlp_gui.utils.redaction",
        "ytdlp_gui.utils.shell_actions",
    ]


def _is_reparse_or_link_path(path: Path) -> bool:
    try:
        if path.is_symlink() or os.path.islink(path):
            return True
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
            return True
        return False
    except OSError:
        return True


def _safe_remove_tree(dir_path: Path) -> None:
    """Safely remove directory tree without following symlinks or junctions."""
    if _is_reparse_or_link_path(dir_path):
        raise RuntimeError(f"拒絕刪除符號連結或 Junction 資料夾: {dir_path}")

    with os.scandir(dir_path) as it:
        for entry in it:
            try:
                is_link = False
                if entry.is_symlink():
                    is_link = True
                else:
                    st = entry.stat(follow_symlinks=False)
                    if getattr(st, "st_file_attributes", 0) & 0x0400:
                        is_link = True
            except OSError:
                is_link = True

            entry_path = Path(entry.path)
            if is_link:
                try:
                    os.rmdir(entry.path)
                except OSError:
                    os.unlink(entry.path)
            elif entry.is_dir():
                _safe_remove_tree(entry_path)
            else:
                entry_path.unlink()
    dir_path.rmdir()


def clean_build(
    build_dir: Union[str, Path] = BUILD_DIR,
    dist_dir: Union[str, Path] = DIST_DIR,
    version: str = APP_VERSION,
    spec_path: Union[str, Path] = Path(f"{APP_NAME}.spec"),
) -> None:
    """Clean previous build artifacts preserving unrelated files in dist."""
    build_dir = Path(build_dir)
    dist_dir = Path(dist_dir)
    spec_path = Path(spec_path)

    print("Cleaning previous build artifacts...")

    # 1. Clean build_dir
    if build_dir.exists() or os.path.lexists(build_dir):
        if _is_reparse_or_link_path(build_dir):
            raise RuntimeError(f"拒絕刪除符號連結或 Junction 資料夾: {build_dir}")
        if build_dir.is_dir():
            _safe_remove_tree(build_dir)
            print(f"   Removed {build_dir}")
        else:
            build_dir.unlink()
            print(f"   Removed {build_dir}")

    # 2. Clean dist_dir/EasyMusicDL/
    app_dist_dir = dist_dir / APP_NAME
    if app_dist_dir.exists() or os.path.lexists(app_dist_dir):
        if _is_reparse_or_link_path(app_dist_dir):
            raise RuntimeError(f"拒絕刪除符號連結或 Junction 資料夾: {app_dist_dir}")
        if app_dist_dir.is_dir():
            _safe_remove_tree(app_dist_dir)
            print(f"   Removed {app_dist_dir}")
        else:
            app_dist_dir.unlink()
            print(f"   Removed {app_dist_dir}")

    # 3. Clean this version's zip and .sha256
    zip_target = dist_dir / f"{APP_NAME}-v{version}-win64-portable.zip"
    if zip_target.exists() or os.path.lexists(zip_target):
        zip_target.unlink()
        print(f"   Removed {zip_target}")

    sha_target = dist_dir / f"{APP_NAME}-v{version}-win64-portable.zip.sha256"
    if sha_target.exists() or os.path.lexists(sha_target):
        sha_target.unlink()
        print(f"   Removed {sha_target}")

    # 4. Clean spec_path (only the designated spec, not other *.spec)
    if spec_path.exists() or os.path.lexists(spec_path):
        spec_path.unlink()
        print(f"   Removed {spec_path}")


def check_dependencies() -> bool:
    """Check if required dependencies are installed."""
    print("Checking dependencies...")
    required_packages = [
        ("pyinstaller", "PyInstaller"),
        ("customtkinter", "customtkinter"),
        ("pillow", "PIL"),
        ("requests", "requests"),
        ("packaging", "packaging"),
    ]
    missing = []
    for package_name, import_name in required_packages:
        try:
            __import__(import_name)
            print(f"   [OK] {package_name}")
        except ImportError:
            missing.append(package_name)
            print(f"   [MISSING] {package_name}")

    if missing:
        print(f"\nMissing packages: {', '.join(missing)}")
        print("Install them with: pip install -r requirements.txt pyinstaller")
        return False
    return True


def create_pyinstaller_spec() -> Path:
    """Create PyInstaller --onedir spec file."""
    print("Creating PyInstaller --onedir spec file...")

    hidden_imports = get_hidden_imports()

    datas = []
    if ASSETS_DIR.exists():
        datas.append((str(ASSETS_DIR), "assets"))
    pkg_assets = Path("src") / "ytdlp_gui" / "assets"
    if pkg_assets.exists():
        datas.append((str(pkg_assets), "ytdlp_gui/assets"))

    icon_file = None
    if ASSETS_DIR.exists():
        for ext in (".ico", ".png"):
            candidate = ASSETS_DIR / f"icon{ext}"
            if candidate.exists():
                icon_file = str(candidate)
                break

    spec_content = f"""# -*- mode: python ; coding: utf-8 -*-

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=['src'],
    binaries=[],
    datas={datas!r},
    hiddenimports={hidden_imports!r},
    hookspath=[],
    hooksconfig={{}},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='{APP_NAME}',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon={icon_file!r},
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='{APP_NAME}',
)
"""
    spec_file = Path(f"{APP_NAME}.spec")
    spec_file.write_text(spec_content, encoding="utf-8")
    print(f"   Created {spec_file}")
    return spec_file


def build_executable(spec_file: Path) -> bool:
    """Build portable directory using PyInstaller."""
    print("Building portable directory...")
    cmd = [sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", str(spec_file)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
        print("Build completed successfully")
        return True
    except subprocess.CalledProcessError as e:
        print(f"Build failed with exit code {e.returncode}")
        print(e.stdout[-1500:] if e.stdout else "")
        print(e.stderr[-1500:] if e.stderr else "")
        return False


def write_portable_helpers(package_dir: Path) -> None:
    """Generate desktop shortcut creator batch script and Traditional Chinese guide."""
    package_dir = Path(package_dir)
    package_dir.mkdir(parents=True, exist_ok=True)
    for sub in ("bin", "data", "logs"):
        (package_dir / sub).mkdir(exist_ok=True)

    # MIT requires the notice in every copy; a missing file must fail the build
    shutil.copy2(LICENSE_FILE, package_dir / "LICENSE.txt")

    ico_src = ASSETS_DIR / "icon.ico"
    if ico_src.exists():
        shutil.copy2(ico_src, package_dir / "icon.ico")

    bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        "set \"APP_DIR=%~dp0\"\r\n"
        "set \"APP_DIR=%APP_DIR:~0,-1%\"\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command "
        "\"$ws = New-Object -ComObject WScript.Shell; "
        "$desktop = [Environment]::GetFolderPath('Desktop'); "
        "$lnk = $ws.CreateShortcut((Join-Path $desktop '音樂下載工具.lnk')); "
        "$lnk.TargetPath = '%APP_DIR%\\EasyMusicDL.exe'; "
        "$lnk.WorkingDirectory = '%APP_DIR%'; "
        "if (Test-Path '%APP_DIR%\\icon.ico') { $lnk.IconLocation = '%APP_DIR%\\icon.ico' }; "
        "$lnk.Save()\"\r\n"
        "echo.\r\n"
        "echo 已在桌面建立「音樂下載工具」捷徑。\r\n"
        "pause\r\n"
    )
    (package_dir / "建立桌面捷徑.bat").write_text(bat_content, encoding="utf-8")

    readme_txt = (
        "====================================================\n"
        "  音樂下載工具（免安裝版）使用說明\n"
        "====================================================\n\n"
        "1. 第一次使用\n"
        "   - 將整個資料夾解壓縮或複製到電腦任意位置即可使用，無需安裝。\n"
        "   - 可執行「建立桌面捷徑.bat」，在桌面建立「音樂下載工具」捷徑。\n"
        "   - 開啟「EasyMusicDL.exe」後，可以馬上貼上網址；第一次會在背景下載必要引擎元件，完成後自動開始。\n\n"
        "2. 下載音樂\n"
        "   - 在「網址解析」頁輸入歌名搜尋，或貼上 YouTube 單曲、播放清單連結。\n"
        "   - 格式支援 MP3 320k、M4A、OPUS，可勾選嵌入專輯封面，確認後加入下載佇列。\n"
        "   - 切換至「下載佇列」頁可查看下載進度、重試或清除項目。\n"
        "   - 下載完成的歌曲自動存至音樂存檔資料夾（預設為 Windows 下載資料夾）。\n\n"
        "3. 我的音樂與管理\n"
        "   - 在「我的音樂」頁可瀏覽已下載的歌曲，以系統預設播放器開啟或開啟所在資料夾。\n"
        "   - 在「音量標準化」頁可把資料夾內 MP3、OPUS 的音量調到一致，不重新編碼，可還原。\n"
        "   - 若防毒軟體（例如 PC-cillin）的勒索軟體防護在調整途中關閉本程式，請在防毒軟體把\n"
        "     EasyMusicDL.exe 加入信任的程式，重新開啟後再執行一次。\n"
        "     歌曲不會損壞，已調整的仍可還原。\n\n"
        "4. 系統設定與維護\n"
        "   - 在「系統設定」頁可自訂同時下載上限、預設音訊格式與存檔資料夾。\n"
        "   - 若遇到下載異常，可於「系統設定」頁點擊「檢查並更新下載引擎」。\n"
        "   - 可點擊「檢查應用程式更新」確認是否有新版本，或點擊「複製診斷紀錄」排查問題。\n"
    )
    (package_dir / "使用說明.txt").write_text(readme_txt, encoding="utf-8")


def create_portable_zip(package_dir: Path, version: str, out_dir: Path = DIST_DIR) -> Tuple[Path, Path]:
    """Package portable --onedir folder into a release zip and matching .sha256 file."""
    package_dir = Path(package_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{APP_NAME}-v{version}-win64-portable.zip"
    zip_path = out_dir / zip_name
    sha_path = out_dir / f"{zip_name}.sha256"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for empty_sub in ("bin", "data", "logs"):
            info = zipfile.ZipInfo(f"{APP_NAME}/{empty_sub}/")
            zf.writestr(info, b"")

        collected_items: List[Path] = []

        def _collect_dir(current_dir: Path) -> None:
            try:
                with os.scandir(current_dir) as it:
                    for entry in it:
                        entry_path = Path(entry.path)
                        if _is_reparse_or_link_path(entry_path):
                            continue
                        try:
                            if entry.is_dir():
                                collected_items.append(entry_path)
                                _collect_dir(entry_path)
                            else:
                                collected_items.append(entry_path)
                        except OSError:
                            continue
            except OSError:
                pass

        _collect_dir(package_dir)

        for item in sorted(collected_items):
            rel = item.relative_to(package_dir)
            top = rel.parts[0].lower()
            name_lower = item.name.lower()
            if top in ("data", "logs", ".update_backup") or fnmatch.fnmatch(name_lower, "*cookie*.txt"):
                continue
            if top == "bin" and name_lower in EXCLUDED_BIN_FILES:
                continue
            if item.is_dir():
                if top == "bin":
                    continue
                continue
            zf.write(item, arcname=str(Path(APP_NAME) / rel))

    digest = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    sha_hex = digest.hexdigest().lower()
    sha_path.write_text(f"{sha_hex}  {zip_name}\n", encoding="utf-8")
    return zip_path, sha_path


def main():
    parser = argparse.ArgumentParser(description="Build EasyMusicDL portable Windows package")
    parser.add_argument("--zip", action="store_true", help="Also create portable .zip and .sha256")
    args = parser.parse_args()

    print(f"Building {APP_NAME} v{APP_VERSION}")
    print("=" * 50)
    print(f"Platform: {platform.system()} {platform.release()} ({platform.machine()})")
    print(f"Python:   {sys.version.split()[0]}")

    if not check_dependencies():
        sys.exit(1)

    clean_build()
    BUILD_DIR.mkdir(exist_ok=True)
    DIST_DIR.mkdir(exist_ok=True)

    spec_file = create_pyinstaller_spec()
    if not build_executable(spec_file):
        sys.exit(1)

    package_dir = DIST_DIR / APP_NAME
    write_portable_helpers(package_dir)

    print("\nBuild completed successfully!")
    print(f"Portable folder: {package_dir.resolve()}")
    print(f"Executable:      {(package_dir / (APP_NAME + '.exe')).resolve()}")

    if args.zip:
        zip_path, sha_path = create_portable_zip(package_dir, APP_VERSION, DIST_DIR)
        print(f"Portable ZIP:    {zip_path.resolve()}")
        print(f"SHA-256 file:    {sha_path.resolve()}")


if __name__ == "__main__":
    main()
