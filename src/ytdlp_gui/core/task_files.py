# -*- coding: utf-8 -*-
"""
Task Files - Dedicated temporary directories and safe non-overwriting moves for EasyMusicDL.
Handles atomic isolation, hidden directory creation on Windows, and collision-free output naming.
"""

import logging
import os
from pathlib import Path
import platform
import string
from typing import Optional, Union

logger = logging.getLogger(__name__)

_HEX_CHARS = set(string.hexdigits)


def _is_reparse_or_link_entry(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
            return True
        return False
    except OSError:
        # Conservative: treat as link / do not enter
        return True


def _is_reparse_or_link_path(path: Path) -> bool:
    try:
        if path.is_symlink() or os.path.islink(path):
            return True
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & 0x0400:
            return True
        return False
    except OSError:
        # Conservative: treat as link / do not enter
        return True


def _remove_reparse_or_link(target_path: Union[str, Path]) -> None:
    path_str = str(target_path)
    try:
        os.rmdir(path_str)
    except OSError:
        try:
            os.unlink(path_str)
        except OSError as e:
            logger.debug("Failed to remove link %s: %s", path_str, e)


def _clean_dir_recursive(dir_path: Path, keep_partial: bool) -> bool:
    """
    Recursively clean dir_path using os.scandir without following symlinks or junctions.
    Returns True if dir_path is now empty of all items.
    """
    has_remaining = False

    try:
        with os.scandir(dir_path) as it:
            entries = list(it)
    except OSError as e:
        logger.debug("scandir error for %s: %s", dir_path, e)
        return False

    for entry in entries:
        try:
            if _is_reparse_or_link_entry(entry):
                # Reparse point / symlink / junction: remove link itself, NEVER enter
                _remove_reparse_or_link(entry.path)
                continue

            if entry.is_dir(follow_symlinks=False):
                child_empty = _clean_dir_recursive(Path(entry.path), keep_partial)
                if child_empty:
                    try:
                        os.rmdir(entry.path)
                    except OSError:
                        has_remaining = True
                else:
                    has_remaining = True
            else:
                # Regular file
                if keep_partial:
                    name_lower = entry.name.lower()
                    is_partial = (".part" in name_lower) or (".ytdl" in name_lower)
                    if is_partial:
                        has_remaining = True
                        continue
                try:
                    os.unlink(entry.path)
                except OSError as e:
                    logger.debug("Failed to unlink %s: %s", entry.path, e)
                    has_remaining = True
        except OSError as e:
            logger.debug("Error processing entry %s: %s", entry.path, e)
            has_remaining = True

    return not has_remaining


def task_dir_for(output_dir: Union[str, Path, None], task_id: Optional[str]) -> Optional[Path]:
    """
    Calculate dedicated task directory: <output_dir>/.ezdl-<token>.
    token is the first 16 characters of task_id with hyphens removed.
    Returns None if output_dir is empty or task_id is not at least 16 hex characters.
    """
    if not output_dir or not str(output_dir).strip():
        return None
    if isinstance(output_dir, Path) and not output_dir.parts:
        return None
    if not task_id:
        return None

    raw_id = str(task_id).replace("-", "")
    if len(raw_id) < 16 or not all(c in _HEX_CHARS for c in raw_id):
        return None

    token = raw_id[:16].lower()
    return Path(output_dir) / f".ezdl-{token}"


def create_task_dir(output_dir: Union[str, Path, None], task_id: Optional[str]) -> Path:
    """
    Create task directory (and output parent directory).
    On Windows, sets FILE_ATTRIBUTE_HIDDEN. Raises ValueError if task_dir_for returns None.
    """
    td = task_dir_for(output_dir, task_id)
    if td is None:
        raise ValueError(f"Invalid output_dir or task_id: output_dir={output_dir!r}, task_id={task_id!r}")

    td.mkdir(parents=True, exist_ok=True)

    if platform.system() == "Windows":
        try:
            import ctypes
            FILE_ATTRIBUTE_HIDDEN = 0x02
            ctypes.windll.kernel32.SetFileAttributesW(str(td), FILE_ATTRIBUTE_HIDDEN)
        except Exception as e:
            logger.debug("Failed to set hidden attribute on %s: %s", td, e)

    return td


def remove_task_dir(output_dir: Union[str, Path, None], task_id: Optional[str]) -> None:
    """
    Completely remove the dedicated task directory and its contents.
    Safely handles symlinks and junctions without deleting external target contents.
    """
    td = task_dir_for(output_dir, task_id)
    if td is None:
        return

    try:
        os.lstat(td)
    except FileNotFoundError:
        return
    except OSError:
        return

    if _is_reparse_or_link_path(td):
        _remove_reparse_or_link(td)
        return

    is_empty = _clean_dir_recursive(td, keep_partial=False)
    if is_empty:
        try:
            os.rmdir(td)
        except OSError as e:
            logger.debug("remove_task_dir rmdir error for %s: %s", td, e)


def clean_task_dir_keep_partial(output_dir: Union[str, Path, None], task_id: Optional[str]) -> None:
    """
    Recursively delete files in task dir whose filename does NOT contain .part or .ytdl (case-insensitive).
    Removes empty subdirectories. If the entire task directory becomes empty, removes it as well.
    Safely handles symlinks and junctions without deleting external target contents.
    """
    td = task_dir_for(output_dir, task_id)
    if td is None:
        return

    try:
        os.lstat(td)
    except FileNotFoundError:
        return
    except OSError:
        return

    if _is_reparse_or_link_path(td):
        # Target itself is a junction/symlink: do not touch external target at all
        return

    is_empty = _clean_dir_recursive(td, keep_partial=True)
    if is_empty:
        try:
            os.rmdir(td)
        except OSError:
            pass


def is_link(path: Union[str, Path]) -> bool:
    """True for an existing symbolic link or junction."""
    return os.path.lexists(path) and _is_reparse_or_link_path(Path(path))


def move_to_output(
    source: Union[str, Path], output_dir: Union[str, Path], stem: Optional[str] = None
) -> Path:
    """
    `stem` replaces the file name; it must come from file_names.final_stem.
    Move completed file to destination directory without overwriting existing files.
    If destination file exists, tries 'name (2).ext', 'name (3).ext' up to 999.
    Uses atomic os.rename to guarantee non-overwriting behavior.
    """
    if not output_dir or not str(output_dir).strip():
        raise ValueError("output_dir cannot be empty")
    if isinstance(output_dir, Path) and not output_dir.parts:
        raise ValueError("output_dir cannot be empty")

    src = Path(source).resolve()
    out = Path(output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)

    orig_stem = stem or src.stem
    if Path(orig_stem + src.suffix).name != orig_stem + src.suffix:
        raise ValueError("stem must be a plain file name")
    orig_suffix = src.suffix

    for i in range(1, 1000):
        if i == 1:
            candidate_name = f"{orig_stem}{orig_suffix}"
        else:
            candidate_name = f"{orig_stem} ({i}){orig_suffix}"

        dest_path = out / candidate_name

        if platform.system() == "Windows":
            try:
                os.rename(str(src), str(dest_path))
                return dest_path
            except FileExistsError:
                continue
        else:
            if dest_path.exists():
                continue
            try:
                os.rename(str(src), str(dest_path))
                return dest_path
            except FileExistsError:
                continue

    raise OSError(f"超過重名上限 999: 無法搬移 {src.name} 到 {out}")
