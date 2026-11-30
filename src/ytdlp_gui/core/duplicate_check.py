# -*- coding: utf-8 -*-
"""Which of the songs about to be added are in the queue already or were downloaded before. Pure functions."""

from typing import Any, Callable, Dict, Iterable, List, Sequence

from .audio_formats import DEFAULT_AUDIO_FORMAT
from .history_manager import HistoryRecord, video_id_of

IN_QUEUE = "已在佇列中"
DOWNLOADED = "已下載過"
MAYBE_DOWNLOADED = "曾下載過，無法確認檔案是否還在"


def find_duplicates(
    urls: Sequence[str],
    audio_format: str,
    queue_items: Iterable[Any],
    records: Sequence[HistoryRecord],
    file_exists: Callable[[str], bool],
) -> Dict[int, str]:
    """
    Reason by position in `urls`; positions that are not duplicates are missing.

    The same video in another format is not a duplicate. A completed download whose file is gone is
    not a duplicate either. `records` are completed downloads, newest first.
    """
    wanted_format = audio_format or DEFAULT_AUDIO_FORMAT
    waiting = set()
    files: Dict[str, List[str]] = {}
    for item in queue_items:
        video_id = video_id_of(item.url)
        if not video_id or (item.audio_format or DEFAULT_AUDIO_FORMAT) != wanted_format:
            continue
        state = item.status.value
        if state in ("pending", "downloading"):
            waiting.add(video_id)
        elif state == "completed" and item.saved_filepath:
            # Also known without a usable history file
            files.setdefault(video_id, []).append(item.saved_filepath)
    for record in records:
        if record.video_id and (record.audio_format or DEFAULT_AUDIO_FORMAT) == wanted_format:
            files.setdefault(record.video_id, []).append(record.saved_filepath)

    result: Dict[int, str] = {}
    known: Dict[str, str] = {}
    for position, url in enumerate(urls):
        video_id = video_id_of(url)
        if not video_id:
            continue
        if video_id not in known:
            paths = files.get(video_id, [])
            if video_id in waiting:
                known[video_id] = IN_QUEUE
            elif any(path and file_exists(path) for path in paths):
                known[video_id] = DOWNLOADED
            elif paths and not paths[0]:
                # Written by an older version, which did not note the file
                known[video_id] = MAYBE_DOWNLOADED
            else:
                known[video_id] = ""
        if known[video_id]:
            result[position] = known[video_id]
    return result


def describe_duplicates(total: int, duplicates: Dict[int, str]) -> str:
    counts = {reason: list(duplicates.values()).count(reason) for reason in (IN_QUEUE, DOWNLOADED, MAYBE_DOWNLOADED)}
    if total == 1:
        return f"這首歌{next(iter(duplicates.values()))}。"
    parts = [f"{count} 首{reason}" for reason, count in counts.items() if count]
    return f"{total} 首中有 " + "、".join(parts) + "。"
