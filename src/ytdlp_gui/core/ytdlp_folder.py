# -*- coding: utf-8 -*-
"""
The folder build of yt-dlp in bin/yt-dlp/. It starts in well under half the time of the single file,
which unpacks itself on every start.

A new version is unpacked to bin/yt-dlp-new/, verified and marked complete there, and swapped in as a
whole while no engine is running. bin/yt-dlp.exe stays where it is: older program versions and a
failed swap use it. Only the folders named here are ever removed, and links are never followed.
"""

import hashlib
import logging
import os
import stat
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from . import binary_manager, process_tracker

logger = logging.getLogger(__name__)

NAME = "yt-dlp"
NEW = "yt-dlp-new"
OLD = "yt-dlp-old"
ASSET = "yt-dlp_win.zip"
MARKER = ".complete"
_MAX_FILES = 2000
_MAX_BYTES = 400_000_000


def exe_path() -> Path:
    return binary_manager.get_bin_dir() / NAME / "yt-dlp.exe"


def is_installed() -> bool:
    return exe_path().is_file()


def has_pending() -> bool:
    return (binary_manager.get_bin_dir() / NEW / MARKER).is_file()


def _is_link(path: Path) -> bool:
    """True for symbolic links and junctions, and for anything that cannot be examined."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _remove_tree(folder: Path) -> None:
    """Delete one of our own folders. A link is refused at the top and unlinked, not entered, below."""
    if folder.name not in (NAME, NEW, OLD) or folder.parent != binary_manager.get_bin_dir():
        raise ValueError(f"refusing to remove {folder.name}")
    if not os.path.lexists(folder):
        return
    if _is_link(folder):
        raise OSError(f"{folder.name} is a link")

    def clear(directory: Path) -> None:
        with os.scandir(directory) as entries:
            for entry in list(entries):
                path = Path(entry.path)
                if _is_link(path):
                    try:
                        os.unlink(path)
                    except PermissionError:
                        os.rmdir(path)  # a junction: removes the link only
                elif entry.is_dir(follow_symlinks=False):
                    clear(path)
                    os.rmdir(path)
                else:
                    os.unlink(path)

    clear(folder)
    os.rmdir(folder)


def _try_remove(folder: Path) -> None:
    try:
        _remove_tree(folder)
    except OSError as e:
        logger.info("暫時無法移除 %s: %s", folder.name, type(e).__name__)


def recover() -> None:
    """Finish or undo a swap that was interrupted, and drop an incomplete new version."""
    bin_dir = binary_manager.get_bin_dir()
    current, old, new = bin_dir / NAME, bin_dir / OLD, bin_dir / NEW
    if os.path.lexists(old):
        if not (current / "yt-dlp.exe").is_file() and (old / "yt-dlp.exe").is_file() and not _is_link(old):
            _try_remove(current)
            if not os.path.lexists(current):
                try:
                    os.rename(old, current)
                except OSError as e:
                    logger.warning("無法復原 yt-dlp 資料夾: %s", type(e).__name__)
        else:
            _try_remove(old)
    if os.path.lexists(new) and not has_pending():
        _try_remove(new)


def _extract(archive: Path, target: Path, cancel: Optional[threading.Event]) -> None:
    with zipfile.ZipFile(archive) as zf:
        members = zf.infolist()
        if len(members) > _MAX_FILES or sum(m.file_size for m in members) > _MAX_BYTES:
            raise RuntimeError("yt-dlp 壓縮檔的內容不合理")
        for member in members:
            name = member.filename
            parts = PurePosixPath(name).parts
            if "\\" in name or ":" in name or name.startswith("/") or ".." in parts or not parts:
                raise RuntimeError("yt-dlp 壓縮檔內有不安全的路徑")
        for member in members:
            binary_manager._check_cancelled(cancel)
            out = target.joinpath(*PurePosixPath(member.filename).parts)
            if member.is_dir():
                out.mkdir(parents=True, exist_ok=True)
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, open(out, "xb") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)


def stage(
    base_url: str,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Download, verify and unpack a version next to the current one. Returns its version."""
    bin_dir = binary_manager.get_bin_dir()
    new = bin_dir / NEW
    archive = bin_dir / f"{ASSET}.tmp"
    _remove_tree(new)
    try:
        sums = binary_manager._fetch_text(f"{base_url}/SHA2-256SUMS")
        expected = binary_manager.parse_checksum(sums, ASSET)
        actual = binary_manager._download_file(f"{base_url}/{ASSET}", archive, cancel=cancel, progress=progress)
        binary_manager._verify_checksum(actual, expected, ASSET)
        new.mkdir()
        _extract(archive, new, cancel)
        version = binary_manager._validate_ytdlp(new / "yt-dlp.exe", cancel)
        binary_manager._check_cancelled(cancel)
        # Written last: a folder without it is an interrupted installation
        (new / MARKER).write_text(version, encoding="utf-8")
        return version
    except BaseException:
        _try_remove(new)
        raise
    finally:
        try:
            archive.unlink(missing_ok=True)
        except OSError:
            pass


def _swap() -> None:
    bin_dir = binary_manager.get_bin_dir()
    current, old, new = bin_dir / NAME, bin_dir / OLD, bin_dir / NEW
    moved = False
    if os.path.lexists(current):
        os.rename(current, old)
        moved = True
    try:
        os.rename(new, current)
    except OSError:
        if moved:
            os.rename(old, current)
        raise


def apply_pending(cancel: Optional[threading.Event] = None) -> bool:
    """Swap in the staged version while no engine is running; otherwise it stays for later."""
    bin_dir = binary_manager.get_bin_dir()
    new = bin_dir / NEW
    # Two failed renames can leave the working version in the old place: put it back first
    recover()
    if not has_pending() or _is_link(new):
        return False
    if not is_installed() and os.path.lexists(bin_dir / OLD):
        # It could not be put back yet, and the old place holds the only verified version
        return False
    try:
        binary_manager._validate_ytdlp(new / "yt-dlp.exe", cancel)
    except Exception as e:
        # While closing or cancelling nothing can be started, which says nothing about the files
        if binary_manager.interrupted(cancel):
            return False
        logger.warning("捨棄無效的待更新 yt-dlp 資料夾: %s", e)
        _try_remove(new)
        return False
    try:
        _remove_tree(bin_dir / OLD)
        if not process_tracker.tracker.run_when_idle(_swap):
            return False
    except OSError as e:
        logger.info("yt-dlp 資料夾暫時無法替換: %s", type(e).__name__)
        return False
    logger.info("已套用待更新的 yt-dlp 資料夾")
    _try_remove(bin_dir / OLD)
    return True


def discard_current(cancel: Optional[threading.Event] = None) -> bool:
    """
    Take a folder build that does not run out of use - but only when the single file was just seen
    running. A timeout or a virus scan also looks like "does not run", and an engine that might work
    tomorrow is worth more than none.
    """
    bin_dir = binary_manager.get_bin_dir()
    single = bin_dir / "yt-dlp.exe"
    if not single.is_file() or binary_manager._run_version_cmd(single, "--version", cancel) is None:
        return False
    if binary_manager.interrupted(cancel):
        return False

    def move_away() -> None:
        os.rename(bin_dir / NAME, bin_dir / OLD)

    try:
        _remove_tree(bin_dir / OLD)
        if not process_tracker.tracker.run_when_idle(move_away):
            return False
    except OSError as e:
        logger.info("無法停用 yt-dlp 資料夾: %s", type(e).__name__)
        return False
    logger.warning("yt-dlp 資料夾版無法執行，改用單一執行檔")
    _try_remove(bin_dir / OLD)
    return True


def fingerprint() -> str:
    """Names, sizes and times of all files: changes when anything in the folder was touched."""
    digest = hashlib.sha256()
    root = exe_path().parent

    def walk(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name):
                if _is_link(Path(entry.path)):
                    raise OSError("link in the engine folder")
                if entry.is_dir(follow_symlinks=False):
                    walk(Path(entry.path), f"{prefix}{entry.name}/")
                else:
                    info = os.lstat(entry.path)
                    digest.update(f"{prefix}{entry.name}|{info.st_size}|{info.st_mtime_ns}\n".encode("utf-8"))

    walk(root, "")
    return digest.hexdigest()
