# -*- coding: utf-8 -*-
"""
Queue View Model - Pure data structures and presentation logic for live download cards.
Calculates card states, labels, progress percentages, ordering, and incremental update plans.
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from ytdlp_gui.core.download_manager import DownloadStatus

QUEUE_FILTERS = ("all", "active", "completed", "failed")
QUEUE_FILTER_LABELS: Dict[str, str] = {
    "all": "全部",
    "active": "進行中",
    "completed": "已完成",
    "failed": "失敗",
}

_EMPTY_MESSAGES: Dict[str, str] = {
    "all": "目前沒有下載任務",
    "active": "目前沒有進行中的下載",
    "completed": "目前沒有已完成的項目",
    "failed": "目前沒有失敗的項目",
}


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
        elif stage == "normalizing":
            status_key = "normalizing"
            status_text = "調整音量"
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
        status_val = _get_item_status(item)
        if status_val in ("downloading", DownloadStatus.DOWNLOADING.value):
            downloading.append(item)
        elif status_val in ("pending", DownloadStatus.PENDING.value):
            waiting.append(item)
        elif status_val in ("failed", DownloadStatus.FAILED.value):
            failed.append(item)
        elif status_val in ("completed", DownloadStatus.COMPLETED.value):
            completed.append(item)

    failed_sorted = sorted(
        failed,
        key=lambda it: getattr(it, "created_at", 0) or 0,
        reverse=True,
    )
    completed_sorted = sorted(
        completed,
        key=lambda it: getattr(it, "completed_at", None) or getattr(it, "created_at", 0) or 0,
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


def _get_item_status(item: Any) -> str:
    status_obj = getattr(item, "status", None)
    if status_obj is not None:
        return status_obj.value if hasattr(status_obj, "value") else str(status_obj or "")
    status_key = getattr(item, "status_key", None)
    if status_key is not None:
        if status_key in ("waiting", "pending"):
            return "pending"
        elif status_key in ("downloading", "converting", "embedding_cover", "normalizing"):
            return "downloading"
        return str(status_key)
    return ""


def filter_counts(items: List[Any]) -> Dict[str, int]:
    """
    Calculate item counts for each filter category:
    all = non-cancelled items; active = downloading + waiting.
    """
    counts = {"all": 0, "active": 0, "completed": 0, "failed": 0}
    for item in items:
        status_val = _get_item_status(item)
        if status_val in ("cancelled", DownloadStatus.CANCELLED.value):
            continue
        counts["all"] += 1
        if status_val in ("downloading", DownloadStatus.DOWNLOADING.value, "pending", DownloadStatus.PENDING.value):
            counts["active"] += 1
        elif status_val in ("completed", DownloadStatus.COMPLETED.value):
            counts["completed"] += 1
        elif status_val in ("failed", DownloadStatus.FAILED.value):
            counts["failed"] += 1
    return counts


def filter_items(items: List[Any], key: str) -> List[Any]:
    """
    Sort items via order_for_live_panel first, then filter by category key.
    Unknown keys fall back to 'all'.
    """
    ordered = order_for_live_panel(items)
    if key == "active":
        return [
            it for it in ordered
            if _get_item_status(it) in (
                "downloading", DownloadStatus.DOWNLOADING.value, "pending", DownloadStatus.PENDING.value
            )
        ]
    elif key == "completed":
        return [
            it for it in ordered
            if _get_item_status(it) in ("completed", DownloadStatus.COMPLETED.value)
        ]
    elif key == "failed":
        return [
            it for it in ordered
            if _get_item_status(it) in ("failed", DownloadStatus.FAILED.value)
        ]
    # "all" or unknown
    return ordered


def row_detail_text(model: Any) -> Tuple[str, str]:
    """
    Return (line1, line2) detail text tuple for a card model:
    - completed: line1 = full output path (saved_filepath or output_path), line2 = file size
    - failed: line1 = '錯誤代碼 <code>' (or UNKNOWN_ERROR), line2 = error_message (or error_title)
    - others: ('', '')
    """
    status_k = getattr(model, "status_key", None)
    if status_k is None:
        st = getattr(model, "status", None)
        status_k = st.value if hasattr(st, "value") else str(st or "")
    if status_k == "completed":
        line1 = getattr(model, "saved_filepath", "") or getattr(model, "output_path", "") or ""
        line2 = getattr(model, "file_size", "") or ""
        return line1, line2
    elif status_k == "failed":
        code = getattr(model, "error_code", "") or "UNKNOWN_ERROR"
        line1 = f"錯誤代碼 {code}"
        line2 = getattr(model, "error_message", "") or getattr(model, "error_title", "") or ""
        return line1, line2
    return "", ""


def empty_message(filter_key: str) -> str:
    """Return descriptive empty queue text for the given filter category."""
    return _EMPTY_MESSAGES.get(filter_key, _EMPTY_MESSAGES["all"])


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
