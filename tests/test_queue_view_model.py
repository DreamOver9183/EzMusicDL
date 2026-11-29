# -*- coding: utf-8 -*-
"""
Tests for Queue View Model (CardModel, order_for_live_panel, summarize, plan_card_updates).
Pure logic tests without UI dependencies.
"""

from types import SimpleNamespace
import pytest

from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
from ytdlp_gui.gui.queue_view_model import (
    CardModel,
    build_card_model,
    order_for_live_panel,
    plan_card_updates,
    summarize,
)


def test_build_card_model_states_and_actions():
    """Verify card model projection across states and execution stages."""
    # 1. PENDING (waiting)
    item_pending = DownloadItem(
        id="item-p",
        title="Pending Song",
        status=DownloadStatus.PENDING,
        stage="preparing",
        progress=0.0,
        speed="500 KB/s",  # should be suppressed in waiting
        audio_quality_label="M4A",
    )
    card_p = build_card_model(item_pending)
    assert card_p.status_key == "waiting"
    assert card_p.status_text == "等待中"
    assert card_p.actions == ("cancel",)
    assert card_p.speed_text == ""
    assert card_p.progress == 0.0
    assert card_p.percent_text == ""
    assert card_p.format_label == "M4A"

    # 2. DOWNLOADING - normal downloading
    item_dl = DownloadItem(
        id="item-dl",
        title="Downloading Song",
        status=DownloadStatus.DOWNLOADING,
        stage="downloading",
        progress=45.6,
        speed="2.5 MB/s",
    )
    card_dl = build_card_model(item_dl)
    assert card_dl.status_key == "downloading"
    assert card_dl.status_text == "下載中"
    assert card_dl.actions == ("cancel",)
    assert card_dl.speed_text == "2.5 MB/s"
    assert abs(card_dl.progress - 0.456) < 1e-4
    assert card_dl.percent_text == "46%"

    # Progress is a percentage even below 1: the bar must never jump ahead and fall back.
    shown = []
    for percent in (0.0, 0.4, 0.5, 0.9, 1.0, 1.1, 2.0, 100.0, 120.0):
        card = build_card_model(
            DownloadItem(id="item-low", status=DownloadStatus.DOWNLOADING, stage="downloading", progress=percent)
        )
        assert abs(card.progress - min(percent, 100.0) / 100.0) < 1e-9, percent
        shown.append(card.progress)
    assert shown == sorted(shown)

    # 3. DOWNLOADING - converting stage
    item_conv = DownloadItem(
        id="item-c",
        title="Converting Song",
        status=DownloadStatus.DOWNLOADING,
        stage="converting",
        progress=98.0,
    )
    card_conv = build_card_model(item_conv)
    assert card_conv.status_key == "converting"
    assert card_conv.status_text == "轉檔中"
    assert card_conv.actions == ("cancel",)

    # 4. DOWNLOADING - embedding_cover stage
    item_cover = DownloadItem(
        id="item-cov",
        title="Embedding Cover Song",
        status=DownloadStatus.DOWNLOADING,
        stage="embedding_cover",
        progress=99.0,
    )
    card_cov = build_card_model(item_cover)
    assert card_cov.status_key == "embedding_cover"
    assert card_cov.status_text == "寫入封面"
    assert card_cov.actions == ("cancel",)

    # 5. COMPLETED
    item_done = DownloadItem(
        id="item-done",
        title="Finished Song",
        status=DownloadStatus.COMPLETED,
        stage="finished",
        progress=50.0,  # should be forced to 1.0
        speed="1 MB/s",  # should be suppressed
        status_note="封面未嵌入",
    )
    card_done = build_card_model(item_done)
    assert card_done.status_key == "completed"
    assert card_done.status_text == "已完成"
    assert card_done.actions == ("open_folder",)
    assert card_done.speed_text == ""
    assert card_done.progress == 1.0
    assert card_done.percent_text == "100%"
    assert card_done.note == "封面未嵌入"

    # 6. FAILED
    item_fail = DownloadItem(
        id="item-f",
        title="Failed Song",
        status=DownloadStatus.FAILED,
        stage="failed",
        error_title="下載逾時",
        error_code="TIMEOUT",
    )
    card_fail = build_card_model(item_fail)
    assert card_fail.status_key == "failed"
    assert card_fail.status_text == "失敗"
    assert card_fail.actions == ("retry", "remove")
    assert card_fail.percent_text == ""
    assert card_fail.error_title == "下載逾時"
    assert card_fail.error_code == "TIMEOUT"


def test_legacy_item_format_label_defaults_to_mp3():
    """Items without audio_quality_label default to 'MP3'."""
    item = SimpleNamespace(
        id="legacy-1",
        title="Legacy Track",
        status="completed",
        stage="finished",
        progress=100.0,
        audio_quality_label="",
    )
    card = build_card_model(item)
    assert card.format_label == "MP3"


def test_order_for_live_panel():
    """Downloading -> Waiting -> Failed (newest) -> Completed (newest completed_at); excludes cancelled."""
    items = [
        SimpleNamespace(id="w1", status=DownloadStatus.PENDING, created_at=10.0),
        SimpleNamespace(id="c_old", status=DownloadStatus.COMPLETED, created_at=1.0, completed_at=5.0),
        SimpleNamespace(id="f_old", status=DownloadStatus.FAILED, created_at=2.0),
        SimpleNamespace(id="dl1", status=DownloadStatus.DOWNLOADING, created_at=12.0),
        SimpleNamespace(id="can", status=DownloadStatus.CANCELLED, created_at=20.0),
        SimpleNamespace(id="c_new", status=DownloadStatus.COMPLETED, created_at=3.0, completed_at=15.0),
        SimpleNamespace(id="w2", status=DownloadStatus.PENDING, created_at=11.0),
        SimpleNamespace(id="f_new", status=DownloadStatus.FAILED, created_at=8.0),
        SimpleNamespace(id="dl2", status=DownloadStatus.DOWNLOADING, created_at=13.0),
    ]

    ordered = order_for_live_panel(items)
    ordered_ids = [it.id for it in ordered]

    expected = [
        "dl1", "dl2",       # Downloading in queue order
        "w1", "w2",         # Waiting in queue order
        "f_new", "f_old",   # Failed: newest to oldest by created_at (8.0 > 2.0)
        "c_new", "c_old",   # Completed: newest to oldest by completed_at (15.0 > 5.0)
    ]
    assert ordered_ids == expected
    assert "can" not in ordered_ids


def test_summarize():
    """active = downloading + waiting; total = non-cancelled."""
    items = [
        SimpleNamespace(status=DownloadStatus.DOWNLOADING),
        SimpleNamespace(status=DownloadStatus.DOWNLOADING),
        SimpleNamespace(status=DownloadStatus.PENDING),
        SimpleNamespace(status=DownloadStatus.COMPLETED),
        SimpleNamespace(status=DownloadStatus.FAILED),
        SimpleNamespace(status=DownloadStatus.CANCELLED),
        SimpleNamespace(status=DownloadStatus.CANCELLED),
    ]
    active, total = summarize(items)
    assert active == 3  # 2 dl + 1 pending
    assert total == 5   # 7 total - 2 cancelled


def test_plan_card_updates_incremental_diff():
    """Verify minimal create, update, remove, and order planning."""
    c1 = CardModel(
        id="1", title="A", format_label="MP3", status_key="downloading",
        status_text="下載中", percent_text="10%", speed_text="1MB/s",
        progress=0.1, note="", error_title="", error_code="", error_message="",
        actions=("cancel",), thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    c2 = CardModel(
        id="2", title="B", format_label="MP3", status_key="waiting",
        status_text="等待中", percent_text="0%", speed_text="",
        progress=0.0, note="", error_title="", error_code="", error_message="",
        actions=("cancel",), thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    c3 = CardModel(
        id="3", title="C", format_label="MP3", status_key="completed",
        status_text="已完成", percent_text="100%", speed_text="",
        progress=1.0, note="", error_title="", error_code="", error_message="",
        actions=("open_folder",), thumbnail="", saved_filepath="", file_size="", output_path="",
    )

    prev = [c1, c2, c3]

    # In current state:
    # - c1 progress updated to 50%
    # - c2 unchanged
    # - c3 removed
    # - c4 newly created
    # - order is c4, c1, c2
    c1_updated = CardModel(
        id="1", title="A", format_label="MP3", status_key="downloading",
        status_text="下載中", percent_text="50%", speed_text="2MB/s",
        progress=0.5, note="", error_title="", error_code="", error_message="",
        actions=("cancel",), thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    c4 = CardModel(
        id="4", title="D", format_label="M4A", status_key="waiting",
        status_text="等待中", percent_text="0%", speed_text="",
        progress=0.0, note="", error_title="", error_code="", error_message="",
        actions=("cancel",), thumbnail="", saved_filepath="", file_size="", output_path="",
    )

    current = [c4, c1_updated, c2]

    plan = plan_card_updates(prev, current)

    # 1. create has only c4
    assert [c.id for c in plan.create] == ["4"]
    # 2. update has only c1 (c2 is identical, so not in update!)
    assert [c.id for c in plan.update] == ["1"]
    # 3. remove has only c3
    assert plan.remove == ["3"]
    # 4. order matches current
    assert plan.order == ["4", "1", "2"]


def test_fit_text_pure_function():
    """Verify fit_text truncation, ellipsis handling, and edge cases."""
    from ytdlp_gui.gui.components.queue_card import fit_text

    # Mock measure function: 1 char = 10 px
    mock_measure = lambda s: len(s) * 10

    # 1. Fits within max_px
    assert fit_text("Hello", 60, mock_measure) == "Hello"
    assert fit_text("Hello", 50, mock_measure) == "Hello"

    # 2. Truncates and appends ellipsis
    # 40px: "Hel" (30) + "…" (10) = 40px
    assert fit_text("Hello World", 40, mock_measure) == "Hel…"
    # 20px: "H" (10) + "…" (10) = 20px
    assert fit_text("Hello World", 20, mock_measure) == "H…"
    # 10px: "…" (10) = 10px
    assert fit_text("Hello World", 10, mock_measure) == "…"

    # 3. Smaller than ellipsis itself
    assert fit_text("Hello World", 5, mock_measure) == ""
    assert fit_text("Hello World", 0, mock_measure) == ""
    assert fit_text("Hello World", -10, mock_measure) == ""

    # 4. Empty string
    assert fit_text("", 50, mock_measure) == ""
