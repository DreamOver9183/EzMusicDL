# -*- coding: utf-8 -*-
"""
Library Model - Pure domain models and scanning logic for My Music (Milestone M10).
No tkinter / customtkinter dependencies.
"""

from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
from typing import List, Optional, Tuple, Union

from ytdlp_gui.core.ytdlp_wrapper import format_bytes

AUDIO_EXTENSIONS: Tuple[str, ...] = (".mp3", ".m4a", ".opus")


@dataclass(frozen=True)
class Track:
    path: Path
    name: str
    extension: str
    format_label: str
    size: int
    mtime: float
    folder: str = ""  # name of the subfolder it is in, "" for the download folder itself


@dataclass(frozen=True)
class ScanResult:
    tracks: List[Track]
    error: str = ""


def _scan_directory(directory: Union[str, Path], label: str, tracks: List[Track], folders: List[str]) -> None:
    """Songs directly in this directory, and the names of its ordinary folders. Links are skipped."""
    with os.scandir(directory) as it:
        for entry in it:
            try:
                st = entry.stat(follow_symlinks=False)
                if getattr(st, "st_file_attributes", 0) & 0x400 and not entry.is_file(follow_symlinks=False):
                    continue  # junction
                if entry.is_dir(follow_symlinks=False):
                    # Task folders of running downloads; and names that Windows would read as another folder
                    if not entry.name.startswith(".") and not entry.name.endswith((".", " ")):
                        folders.append(entry.name)
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                ext = os.path.splitext(entry.name)[1].lower()
                if ext not in AUDIO_EXTENSIONS:
                    continue
                tracks.append(
                    Track(
                        path=Path(entry.path),
                        name=Path(entry.name).stem,
                        extension=ext,
                        format_label=ext.lstrip(".").upper(),
                        size=int(st.st_size),
                        mtime=float(st.st_mtime),
                        folder=label,
                    )
                )
            except OSError:
                continue
            except Exception:
                continue


def scan_library_with_folders(folder: Union[str, Path, None]) -> ScanResult:
    """The songs of the folder and of its direct subfolders (playlists). Never deeper."""
    return scan_library(folder, subfolders=True)


def scan_library(folder: Union[str, Path, None], subfolders: bool = False) -> ScanResult:
    """
    Scan the first level of a directory for supported audio files (.mp3, .m4a, .opus).
    Does not recurse, unless `subfolders` asks for exactly one more level.
    Sorted by mtime descending (newest first), then by name ascending.
    Never raises exceptions.
    """
    if folder is None:
        return ScanResult(tracks=[], error="找不到存檔資料夾")

    folder_str = str(folder).strip()
    if not folder_str or folder_str == ".":
        return ScanResult(tracks=[], error="找不到存檔資料夾")

    try:
        folder_path = Path(folder)
    except Exception:
        return ScanResult(tracks=[], error="找不到存檔資料夾")

    try:
        if not folder_path.exists():
            return ScanResult(tracks=[], error="找不到存檔資料夾")
        if not folder_path.is_dir():
            return ScanResult(tracks=[], error="存檔位置不是資料夾")
    except PermissionError:
        return ScanResult(tracks=[], error="沒有權限讀取存檔資料夾")
    except OSError:
        return ScanResult(tracks=[], error="無法讀取存檔資料夾")
    except Exception:
        return ScanResult(tracks=[], error="無法讀取存檔資料夾")

    tracks: List[Track] = []
    try:
        folders: List[str] = []
        _scan_directory(folder_path, "", tracks, folders)
        for name in folders if subfolders else ():
            try:
                _scan_directory(folder_path / name, name, tracks, [])
            except OSError:
                continue  # an unreadable playlist must not hide everything else
    except PermissionError:
        return ScanResult(tracks=[], error="沒有權限讀取存檔資料夾")
    except FileNotFoundError:
        return ScanResult(tracks=[], error="找不到存檔資料夾")
    except NotADirectoryError:
        return ScanResult(tracks=[], error="存檔位置不是資料夾")
    except OSError:
        return ScanResult(tracks=[], error="無法讀取存檔資料夾")
    except Exception:
        return ScanResult(tracks=[], error="無法讀取存檔資料夾")

    tracks.sort(key=lambda t: (-t.mtime, t.name))
    return ScanResult(tracks=tracks, error="")


def filter_tracks(tracks: List[Track], query: str) -> List[Track]:
    """
    Filter tracks by case-insensitive space-separated terms against track and folder names.
    Every term must appear in one of them.
    Returns all tracks if query is empty. Maintains order.
    """
    if not query or not str(query).strip():
        return list(tracks)

    terms = [term.casefold() for term in str(query).strip().split() if term.strip()]
    if not terms:
        return list(tracks)

    filtered: List[Track] = []
    for t in tracks:
        text = f"{t.name}\n{t.folder}".casefold()
        if all(term in text for term in terms):
            filtered.append(t)
    return filtered


def visible_tracks(tracks: List[Track], limit: int = 100) -> Tuple[List[Track], int]:
    """
    Return visible slice of tracks up to limit and the number of hidden tracks.
    """
    lim = max(0, limit)
    return tracks[:lim], max(0, len(tracks) - lim)


def describe_track(track: Track) -> str:
    """
    Format track metadata summary: '<size> · <YYYY/MM/DD HH:MM>'.
    Falls back to only size if timestamp is invalid or cannot be converted.
    Never raises exceptions.
    """
    try:
        size_str = format_bytes(track.size)
    except Exception:
        size_str = f"{track.size} B"

    try:
        dt = datetime.fromtimestamp(track.mtime)
        date_str = dt.strftime("%Y/%m/%d %H:%M")
        text = f"{size_str} · {date_str}"
    except Exception:
        text = size_str
    return f"{text} · {track.folder}" if track.folder else text


# (key, label). The first one is the default.
SORTS: Tuple[Tuple[str, str], ...] = (
    ("newest", "最新優先"),
    ("oldest", "最舊優先"),
    ("name", "依歌名"),
    ("format", "依格式"),
    ("size", "依大小"),
)


def valid_sort(key: object) -> str:
    return key if isinstance(key, str) and key in dict(SORTS) else SORTS[0][0]


def sort_tracks(tracks: List[Track], key: str) -> List[Track]:
    """A new list. Songs that are equal in what is sorted by are in the order of their names."""
    by_name = sorted(tracks, key=lambda t: (t.name.casefold(), t.folder.casefold(), t.extension))
    if key == "name":
        return by_name
    if key == "format":
        return sorted(by_name, key=lambda t: t.extension)
    if key == "size":
        return sorted(by_name, key=lambda t: -t.size)
    if key == "oldest":
        return sorted(by_name, key=lambda t: t.mtime)
    return sorted(by_name, key=lambda t: -t.mtime)
