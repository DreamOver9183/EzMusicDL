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


@dataclass(frozen=True)
class ScanResult:
    tracks: List[Track]
    error: str = ""


def scan_library(folder: Union[str, Path, None]) -> ScanResult:
    """
    Scan the first level of a directory for supported audio files (.mp3, .m4a, .opus).
    Does not recurse into subdirectories.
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
        with os.scandir(folder_path) as it:
            for entry in it:
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    name = entry.name
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in AUDIO_EXTENSIONS:
                        continue
                    st = entry.stat(follow_symlinks=False)
                    track = Track(
                        path=Path(entry.path),
                        name=Path(name).stem,
                        extension=ext,
                        format_label=ext.lstrip(".").upper(),
                        size=int(st.st_size),
                        mtime=float(st.st_mtime),
                    )
                    tracks.append(track)
                except OSError:
                    continue
                except Exception:
                    continue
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
    Filter tracks by case-insensitive space-separated terms against track names.
    Every term must appear in the track name.
    Returns all tracks if query is empty. Maintains order.
    """
    if not query or not str(query).strip():
        return list(tracks)

    terms = [term.casefold() for term in str(query).strip().split() if term.strip()]
    if not terms:
        return list(tracks)

    filtered: List[Track] = []
    for t in tracks:
        name_folded = t.name.casefold()
        if all(term in name_folded for term in terms):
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
        return f"{size_str} · {date_str}"
    except Exception:
        return size_str
