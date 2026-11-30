# -*- coding: utf-8 -*-
"""
Volume normalization of a song that was just downloaded and is still in its task folder (off by default).

Uses the analysis, limits, refusals and undo records of volume_normalizer. Whatever goes wrong, the song
itself is kept as it was downloaded; only a note says that its volume was not adjusted.
"""

import logging
import threading
from pathlib import Path
from typing import Optional

from . import volume_normalizer
from .gain_errors import GainError
from .process_tracker import ProcessCancelled

logger = logging.getLogger(__name__)

# Not offered for now: PC-cillin ended the unsigned build while it adjusted the fifth download (see
# docs/rgs/specs/M24-auto-normalize.md). Whether to offer it is the user's decision.
AVAILABLE = False

NOTE_PREFIX = "音量未調整"
NOTE_INTERRUPTED = f"{NOTE_PREFIX}：上次調整時程式被關閉，這首不再自動調整"

# One song at a time: several downloads may finish together, and every file is read into memory
_slot = threading.Semaphore(1)


def is_enabled(settings_manager) -> bool:
    return AVAILABLE and settings_manager.get("auto_normalize", False) is True


def target_from(settings_manager) -> float:
    """The target of the volume page; anything unusable counts as the default."""
    try:
        value = float(settings_manager.get("normalize_target_db", 0))
    except (TypeError, ValueError):
        return volume_normalizer.TARGET_DEFAULT_DB
    # NaN fails both comparisons
    if volume_normalizer.TARGET_MIN_DB <= value <= volume_normalizer.TARGET_MAX_DB:
        return value
    return volume_normalizer.TARGET_DEFAULT_DB


def normalize_download(path: Path, settings_manager, cancel_event: Optional[threading.Event] = None) -> str:
    """Adjust one file. Returns "" or a note for the user. Raises ProcessCancelled only."""
    while not _slot.acquire(timeout=0.2):
        if cancel_event is not None and cancel_event.is_set():
            raise ProcessCancelled("cancelled while waiting")
    try:
        analysis = volume_normalizer.analyze_file(path, cancel_event)
        if not analysis.adjustable:
            return f"{NOTE_PREFIX}：{analysis.note}" if analysis.note else NOTE_PREFIX
        prevent_clipping = bool(settings_manager.get("normalize_prevent_clipping", True))
        plan = volume_normalizer.plan_gain(analysis, target_from(settings_manager), prevent_clipping)
        volume_normalizer.apply_gain(analysis, plan.units, cancel_event)
        logger.info("[NORMALIZE] 已調整下載的歌曲: %+.1f dB", plan.gain_db)
        return ""
    except ProcessCancelled:
        raise
    except GainError as e:
        return f"{NOTE_PREFIX}：{e}"
    except Exception as e:
        logger.error("[NORMALIZE] 自動標準化失敗: %s", type(e).__name__, exc_info=True)
        return NOTE_PREFIX
    finally:
        _slot.release()
