# -*- coding: utf-8 -*-
"""
Volume normalizer: analyse one file, plan its gain, apply or undo it (MP3Gain style).

MP3 and OPUS are adjusted losslessly. M4A is only measured. This is the only place in the
application that rewrites a user's existing music file, and only on explicit request: the new
content is written to a temporary file beside it, then swapped in atomically.
"""

from dataclasses import dataclass, replace
import errno
import logging
import math
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import Callable, Optional, Tuple, Union
import uuid

from ytdlp_gui.core import loudness, mp3_gain, opus_gain
from ytdlp_gui.core.gain_errors import GainError
from ytdlp_gui.core.loudness import Loudness
from ytdlp_gui.core.process_tracker import ProcessCancelled

logger = logging.getLogger(__name__)

TARGET_DEFAULT_DB = 89.0
TARGET_MIN_DB = 80.0
TARGET_MAX_DB = 100.0

# Measured loudness and peak are printed with one decimal
_PEAK_MARGIN_DB = 0.05
_OPUS_TOLERANCE_DB = 0.1

MAX_FILE_SIZE = 300 * 1024 * 1024
_WRITE_CHUNK = 1024 * 1024
_TEMP_PREFIX = ".ezdl-gain-"
_TEMP_NAME_RE = re.compile(r"\.ezdl-gain-[0-9a-f]{8}\.tmp")
_TEMP_STALE_SECONDS = 3600

# Parsing needs several times the file size in memory: one file at a time
_parse_lock = threading.Lock()

MSG_M4A = "M4A 只分析，不修改"
MSG_NOT_FOUND = "找不到檔案"
MSG_CHANGED = "檔案在分析後有變動，請重新分析"
MSG_LOCKED = "檔案唯讀，或正被其他程式使用"
MSG_DISK_FULL = "磁碟空間不足"
MSG_READ = "無法讀取檔案"
MSG_WRITE = "無法寫入檔案"
MSG_TOO_LARGE = "檔案過大，不支援"
MSG_LINKED = "檔案有多個硬連結，不調整"
MSG_PATH_TOO_LONG = "資料夾路徑太長，無法寫入"

LIMIT_CLIPPING = "clipping"
LIMIT_RANGE = "range"


@dataclass(frozen=True)
class FileStamp:
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class Analysis:
    """
    Measurement of one file. Gains are integers in units of unit_db (1.5 dB steps for MP3,
    1/256 dB for OPUS). undo_units 0 means the file carries no adjustment.
    """

    path: Path
    stamp: FileStamp
    volume_db: float
    peak_db: float
    unit_db: float = 0.0
    min_units: int = 0
    max_units: int = 0
    undo_units: int = 0
    note: str = ""

    @property
    def adjustable(self) -> bool:
        return self.unit_db > 0

    @property
    def applied_db(self) -> float:
        """Adjustment currently stored in the file relative to the original."""
        return -self.undo_units * self.unit_db


@dataclass(frozen=True)
class Plan:
    units: int
    gain_db: float
    limit: str = ""  # why the target is not reached: LIMIT_*


def _codec_for(path: Path):
    return {".mp3": mp3_gain, ".opus": opus_gain}.get(path.suffix.lower())


def _unit_db(path: Path) -> float:
    suffix = path.suffix.lower()
    if suffix == ".mp3":
        return mp3_gain.STEP_DB
    if suffix == ".opus":
        return 1.0 / opus_gain.UNITS_PER_DB
    return 0.0


def _state(codec, data: bytes) -> Tuple[int, int, int]:
    """(smallest change, largest change, change that undoes everything). Raises GainError."""
    info = codec.inspect(data)
    if codec is mp3_gain:
        return info.min_steps, info.max_steps, info.undo_steps or 0
    return info.min_units, info.max_units, info.undo_units or 0


def _os_error(exc: OSError, default: str) -> GainError:
    if isinstance(exc, FileNotFoundError):
        return GainError(MSG_NOT_FOUND)
    if isinstance(exc, PermissionError):
        return GainError(MSG_LOCKED)
    if exc.errno == errno.ENOSPC:
        return GainError(MSG_DISK_FULL)
    logger.warning("音量調整檔案操作失敗: %s (errno=%s)", type(exc).__name__, exc.errno)
    return GainError(default)


def read_stamp(path: Path) -> FileStamp:
    """Identity of a regular file. Links are refused. Raises GainError."""
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError as exc:
        raise _os_error(exc, MSG_READ)
    if not stat.S_ISREG(st.st_mode):
        raise GainError(MSG_READ)
    return FileStamp(st.st_size, st.st_mtime_ns)


def _check_links(path: Path) -> None:
    """Replacing a file that has another hard link would silently split the two names."""
    try:
        links = os.stat(path, follow_symlinks=False).st_nlink
    except OSError as exc:
        raise _os_error(exc, MSG_READ)
    if links > 1:
        raise GainError(MSG_LINKED)


def _read(path: Path, stamp: FileStamp) -> bytes:
    if stamp.size > MAX_FILE_SIZE:
        raise GainError(MSG_TOO_LARGE)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise _os_error(exc, MSG_READ)
    if len(data) != stamp.size:
        raise GainError(MSG_CHANGED)
    return data


def analyze_file(
    path: Path,
    cancel_event: Optional[threading.Event] = None,
    measure: Optional[Callable[..., Loudness]] = None,
) -> Analysis:
    """Measure one file and check whether it can be adjusted. Raises GainError or ProcessCancelled."""
    path = Path(path)
    stamp = read_stamp(path)
    codec = _codec_for(path)
    fields = {}
    if codec is None:
        fields["note"] = MSG_M4A
    else:
        _check_links(path)
        with _parse_lock:
            _check_cancelled(cancel_event)
            low, high, undo = _state(codec, _read(path, stamp))
        fields.update(unit_db=_unit_db(path), min_units=low, max_units=high, undo_units=undo)
    result = (measure or loudness.measure)(path, cancel_event)
    if read_stamp(path) != stamp:
        raise GainError(MSG_CHANGED)
    return Analysis(path=path, stamp=stamp, volume_db=result.volume_db, peak_db=result.peak_db, **fields)


def plan_gain(analysis: Analysis, target_db: float, prevent_clipping: bool) -> Plan:
    """
    Gain that brings the file closest to the target. Clipping prevention only limits a boost;
    a reduction is never made larger or smaller because of the peak.
    """
    if not analysis.adjustable:
        return Plan(0, 0.0)
    unit = analysis.unit_db
    wanted = target_db - analysis.volume_db
    units = math.floor(wanted / unit + 0.5)
    limit = ""

    if prevent_clipping:
        headroom = -analysis.peak_db - _PEAK_MARGIN_DB
        allowed = max(0, math.floor(headroom / unit))
        if units > allowed:
            units, limit = allowed, LIMIT_CLIPPING
    if units > analysis.max_units:
        units, limit = max(0, analysis.max_units), LIMIT_RANGE
    elif units < analysis.min_units:
        units, limit = min(0, analysis.min_units), LIMIT_RANGE
    if abs(units * unit) < _OPUS_TOLERANCE_DB:
        units = 0
    return Plan(units, units * unit, limit)


def _check_cancelled(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise ProcessCancelled("volume adjustment cancelled")


def _replace_content(
    path: Path,
    data: bytes,
    expected: FileStamp,
    cancel_event: Optional[threading.Event],
) -> FileStamp:
    """
    Swap in new content atomically and keep the modification time (My Music sorts by it).
    On any failure or cancellation the original file is untouched and the temporary file removed.
    """
    temp = path.with_name(f"{_TEMP_PREFIX}{uuid.uuid4().hex[:8]}.tmp")
    created = False
    try:
        with open(temp, "xb") as handle:
            created = True
            for start in range(0, len(data), _WRITE_CHUNK):
                _check_cancelled(cancel_event)
                handle.write(data[start : start + _WRITE_CHUNK])
            handle.flush()
            os.fsync(handle.fileno())
        os.utime(temp, ns=(expected.mtime_ns, expected.mtime_ns))
        _check_cancelled(cancel_event)
        if read_stamp(path) != expected:
            raise GainError(MSG_CHANGED)
        os.replace(temp, path)
        created = False
        return read_stamp(path)
    except FileNotFoundError:
        # The temporary name can be longer than a short song name
        raise GainError(MSG_NOT_FOUND if created or not path.exists() else MSG_PATH_TOO_LONG)
    except OSError as exc:
        # With long paths enabled in Windows a name that is too long is an invalid argument instead
        if not created and exc.errno == errno.EINVAL and path.exists():
            raise GainError(MSG_PATH_TOO_LONG)
        raise _os_error(exc, MSG_WRITE)
    finally:
        if created:
            try:
                os.unlink(temp)
            except OSError as exc:
                logger.warning("無法移除音量調整暫存檔: %s", type(exc).__name__)


def _rewrite(
    analysis: Analysis,
    transform: Callable[[bytes], bytes],
    units: int,
    cancel_event: Optional[threading.Event],
) -> Analysis:
    _check_cancelled(cancel_event)
    if read_stamp(analysis.path) != analysis.stamp:
        raise GainError(MSG_CHANGED)
    _check_links(analysis.path)
    codec = _codec_for(analysis.path)
    with _parse_lock:
        _check_cancelled(cancel_event)
        data = _read(analysis.path, analysis.stamp)
        # Size and time are not proof: this program (like MP3Gain) keeps the time, and a second
        # adjustment keeps the size. Applying a stale plan would add the gain twice.
        if _state(codec, data) != (analysis.min_units, analysis.max_units, analysis.undo_units):
            raise GainError(MSG_CHANGED)
        data = transform(data)
    stamp = _replace_content(analysis.path, data, analysis.stamp, cancel_event)
    gain = units * analysis.unit_db
    return replace(
        analysis,
        stamp=stamp,
        volume_db=analysis.volume_db + gain,
        peak_db=analysis.peak_db + gain,
        min_units=analysis.min_units - units,
        max_units=analysis.max_units - units,
        undo_units=analysis.undo_units - units,
    )


def apply_gain(
    analysis: Analysis,
    units: int,
    cancel_event: Optional[threading.Event] = None,
) -> Analysis:
    """Adjust the file and return its updated analysis. Raises GainError or ProcessCancelled."""
    codec = _codec_for(analysis.path)
    if codec is None:
        raise GainError(MSG_M4A)
    if units == 0:
        return analysis
    return _rewrite(analysis, lambda data: codec.adjust(data, units), units, cancel_event)


def undo_gain(
    analysis: Analysis,
    cancel_event: Optional[threading.Event] = None,
) -> Analysis:
    """Restore the original volume. Raises GainError or ProcessCancelled."""
    codec = _codec_for(analysis.path)
    if codec is None:
        raise GainError(MSG_M4A)
    if not analysis.undo_units:
        raise GainError(mp3_gain.MSG_NO_UNDO)

    return _rewrite(analysis, lambda data: codec.undo(data)[0], analysis.undo_units, cancel_event)


def remove_stale_temp_files(folder: Union[str, Path]) -> int:
    """
    Delete temporary files a crash left behind: first level only, exact name pattern, regular
    files (never links), created more than an hour ago. Returns how many were removed.
    """
    removed = 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not _TEMP_NAME_RE.fullmatch(entry.name):
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
                        continue
                    # The modification time is copied from the song, so only creation time counts
                    if time.time() - getattr(st, "st_birthtime", st.st_ctime) < _TEMP_STALE_SECONDS:
                        continue
                    os.unlink(entry.path)
                    removed += 1
                except OSError as exc:
                    logger.warning("無法移除殘留的音量調整暫存檔: %s", type(exc).__name__)
    except OSError as exc:
        logger.warning("無法檢查殘留的音量調整暫存檔: %s", type(exc).__name__)
    return removed
