# -*- coding: utf-8 -*-
"""
Loudness measurement with FFmpeg (EBU R128 integrated loudness and sample peak).

Volume is expressed on the MP3Gain scale, where 89 dB is the usual reference. ReplayGain 2
defines that reference as -18 LUFS, so volume_db = LUFS + 107. Mono is measured as dual mono,
because that is how it is played: otherwise mono songs would end up 3 dB louder than stereo.
"""

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import subprocess
import threading
from typing import List, Optional

from ytdlp_gui.core import process_tracker
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.process_tracker import ProcessCancelled, kill_process_tree
from ytdlp_gui.utils.paths import get_bin_dir

logger = logging.getLogger(__name__)

LUFS_TO_VOLUME = 107.0
PROCESS_GROUP = "loudness"
TIMEOUT_SECONDS = 1800

MSG_NO_FFMPEG = "找不到 FFmpeg，請到系統設定修復下載引擎"
MSG_FAILED = "無法讀取音訊"
MSG_SILENT = "沒有足夠的聲音可供量測"
MSG_TIMEOUT = "分析逾時"

# ebur128 reports -70 LUFS when nothing passed the absolute gate
_SILENCE_LUFS = -69.9

_LOUDNESS_RE = re.compile(r"^\s*I:\s+(-?[\d.]+) LUFS", re.MULTILINE)
_PEAK_RE = re.compile(r"^\s*Peak:\s+(-?(?:[\d.]+|inf)) dBFS", re.MULTILINE)


@dataclass(frozen=True)
class Loudness:
    volume_db: float
    peak_db: float


def build_command(ffmpeg: Path, path: Path) -> List[str]:
    return [
        str(ffmpeg),
        "-hide_banner",
        "-nostats",
        "-nostdin",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-af",
        "ebur128=peak=sample:dualmono=true:framelog=quiet",
        "-f",
        "null",
        "-",
    ]


def parse_summary(text: str) -> Loudness:
    """Read the summary printed by the ebur128 filter. Raises GainError."""
    start = text.rfind("Summary:")
    if start < 0:
        raise GainError(MSG_FAILED)
    loud = _LOUDNESS_RE.search(text, start)
    peak = _PEAK_RE.search(text, start)
    if loud is None or peak is None:
        raise GainError(MSG_FAILED)
    lufs, peak_db = float(loud.group(1)), float(peak.group(1))
    if lufs <= _SILENCE_LUFS or peak_db == float("-inf"):
        raise GainError(MSG_SILENT)
    return Loudness(lufs + LUFS_TO_VOLUME, peak_db)


def _creation_flags() -> int:
    if os.name != "nt":
        return 0
    return subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS


def measure(path: Path, cancel_event: Optional[threading.Event] = None) -> Loudness:
    """Decode the file once and measure it. Raises GainError or ProcessCancelled."""
    ffmpeg = get_bin_dir() / "ffmpeg.exe"
    if not ffmpeg.is_file():
        raise GainError(MSG_NO_FFMPEG)

    tracker = process_tracker.tracker
    try:
        proc = tracker.spawn(
            build_command(ffmpeg, path),
            group=PROCESS_GROUP,
            cancel_event=cancel_event,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            creationflags=_creation_flags(),
        )
    except OSError as exc:
        logger.warning("無法啟動 FFmpeg: %s", type(exc).__name__)
        raise GainError(MSG_FAILED)
    try:
        try:
            _, raw = proc.communicate(timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise GainError(MSG_TIMEOUT)
        if tracker.was_terminated(proc) or (cancel_event is not None and cancel_event.is_set()):
            raise ProcessCancelled("loudness measurement cancelled")
        if proc.returncode != 0:
            raise GainError(MSG_FAILED)
        return parse_summary(raw.decode("utf-8", errors="replace"))
    finally:
        if proc.poll() is None:
            kill_process_tree(proc)
        tracker.release(proc)
        if proc.stderr is not None:
            proc.stderr.close()
