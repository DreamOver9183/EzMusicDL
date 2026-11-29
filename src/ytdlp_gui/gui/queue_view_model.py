# -*- coding: utf-8 -*-
"""
Queue View Model - Pure data structures and presentation logic for live download cards.
Calculates card states, labels, progress percentages, ordering, and incremental update plans.
"""

from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

from ytdlp_gui.core.download_manager import DownloadStatus


@dataclass(frozen=True)
class CardModel:
    id: str
    title: str
    format_label: str
    status_key: str  # waiting, downloading, converting, embedding_cover, completed, failed, cancelled
    status_text: str  # 等待中, 下載中, 轉檔中, 寫入封面, 已完成, 失敗, 已取消
    percent_text: str
    speed_text: str
    progress: float  # 0.0 - 1.0
    note: str
    error_title: str
    error_code: str
    error_message: str
    actions: Tuple[str, ...]  # cancel, open_folder, retry, remove
    thumbnail: str
    saved_filepath: str
    file_size: str
    output_path: str


@dataclass(frozen=True)
class CardPlan:
    create: List[CardModel]
    update: List[CardModel]
    remove: List[str]
    order: List[str]


def build_card_model(item: Any) -> CardModel:
    """Transform a DownloadItem into an immutable CardModel for view rendering."""
    status_obj = getattr(item, "status", None)
    status_val = status_obj.value if hasattr(status_obj, "value") else str(status_obj or "")
    stage = str(getattr(item, "stage", "") or "").lower()

    # Determine status_key, status_text, actions, speed_text, progress
    speed_text = ""
    raw_prog = float(getattr(item, "progress", 0.0) or 0.0)
    # DownloadItem.progress is always a percentage (0-100), including values below 1.
    norm_prog = max(0.0, min(1.0, raw_prog / 100.0))

    if status_val == DownloadStatus.PENDING.value or status_val == "pending":
        status_key = "waiting"
        status_text = "等待中"
        actions = ("cancel",)
        speed_text = ""
        progress = 0.0
        percent_text = ""
    elif status_val == DownloadStatus.DOWNLOADING.value or status_val == "downloading":
        if stage == "converting":
            status_key = "converting"
            status_text = "轉檔中"
        elif stage in ("embedding_cover", "embedding_thumbnail", "embed_thumbnail", "embed_cover"):
            status_key = "embedding_cover"
            status_text = "寫入封面"
        else:
            status_key = "downloading"
            status_text = "下載中"
        actions = ("cancel",)
        speed_text = str(getattr(item, "speed", "") or "")
        progress = norm_prog
        percent_text = f"{int(round(norm_prog * 100))}%"
    elif status_val == DownloadStatus.COMPLETED.value or status_val == "completed":
        status_key = "completed"
        status_text = "已完成"
        actions = ("open_folder",)
        speed_text = ""
        progress = 1.0
        percent_text = "100%"
    elif status_val == DownloadStatus.FAILED.value or status_val == "failed":
        status_key = "failed"
        status_text = "失敗"
        actions = ("retry", "remove")
        speed_text = ""
        progress = norm_prog
        percent_text = ""
    elif status_val == DownloadStatus.CANCELLED.value or status_val == "cancelled":
        status_key = "cancelled"
        status_text = "已取消"
        actions = ()
        speed_text = ""
        progress = norm_prog
        percent_text = f"{int(round(norm_prog * 100))}%"
    else:
        status_key = "waiting"
        status_text = "等待中"
        actions = ("cancel",)
        speed_text = ""
        progress = 0.0
        percent_text = ""

    quality_lbl = getattr(item, "audio_quality_label", None) or ""
    format_label = quality_lbl if quality_lbl else "MP3"

    return CardModel(
        id=str(getattr(item, "id", "")),
        title=str(getattr(item, "title", "") or ""),
        format_label=format_label,
        status_key=status_key,
        status_text=status_text,
        percent_text=percent_text,
        speed_text=speed_text,
        progress=progress,
        note=str(getattr(item, "status_note", "") or ""),
        error_title=str(getattr(item, "error_title", "") or ""),
        error_code=str(getattr(item, "error_code", "") or ""),
        error_message=str(getattr(item, "error_message", "") or ""),
        actions=actions,
        thumbnail=str(getattr(item, "thumbnail", "") or ""),
        saved_filepath=str(getattr(item, "saved_filepath", "") or ""),
        file_size=str(getattr(item, "file_size", "") or ""),
        output_path=str(getattr(item, "output_path", "") or ""),
    )


def order_for_live_panel(items: List[Any]) -> List[Any]:
    """
    Sort items for live download panel:
    Downloading (queue order) -> Waiting (queue order) -> Failed (newest to oldest) -> Completed (newest to oldest).
    Excludes cancelled items.
    """
    downloading = []
    waiting = []
    failed = []
    completed = []

    for item in items:
        status_obj = getattr(item, "status", None)
        status_val = status_obj.value if hasattr(status_obj, "value") else str(status_obj or "")
        if status_val == "downloading" or status_val == DownloadStatus.DOWNLOADING.value:
            downloading.append(item)
        elif status_val == "pending" or status_val == DownloadStatus.PENDING.value:
            waiting.append(item)
        elif status_val == "failed" or status_val == DownloadStatus.FAILED.value:
            failed.append(item)
        elif status_val == "completed" or status_val == DownloadStatus.COMPLETED.value:
            completed.append(item)

    failed_sorted = sorted(
        failed,
        key=lambda it: getattr(it, "created_at", 0.0) or 0.0,
        reverse=True,
    )
    completed_sorted = sorted(
        completed,
        key=lambda it: getattr(it, "completed_at", None) or getattr(it, "created_at", 0.0) or 0.0,
        reverse=True,
    )
    return downloading + waiting + failed_sorted + completed_sorted


def summarize(items: List[Any]) -> Tuple[int, int]:
    """
    Calculate (active, total) tuple:
    active = downloading + waiting; total = non-cancelled items.
    """
    active = 0
    total = 0
    for item in items:
        status_obj = getattr(item, "status", None)
        status_val = status_obj.value if hasattr(status_obj, "value") else str(status_obj or "")
        if status_val not in ("cancelled", DownloadStatus.CANCELLED.value):
            total += 1
            if status_val in ("downloading", DownloadStatus.DOWNLOADING.value, "pending", DownloadStatus.PENDING.value):
                active += 1
    return active, total


def plan_card_updates(
    previous: List[CardModel],
    current: List[CardModel],
) -> CardPlan:
    """
    Compute minimal create, update, remove, and order diffs between previous and current card lists.
    Items identical in content and ID are not included in update.
    """
    prev_by_id = {c.id: c for c in previous}
    curr_by_id = {c.id: c for c in current}

    create = [c for c in current if c.id not in prev_by_id]
    update = [c for c in current if c.id in prev_by_id and c != prev_by_id[c.id]]
    remove = [c.id for c in previous if c.id not in curr_by_id]
    order = [c.id for c in current]

    return CardPlan(create=create, update=update, remove=remove, order=order)
