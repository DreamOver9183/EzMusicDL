# -*- coding: utf-8 -*-
"""
Tests for Queue View Model (CardModel, order_for_live_panel, summarize, plan_card_updates).
Pure logic tests without UI dependencies.
"""

from types import SimpleNamespace
import pytest

from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
from ytdlp_gui.gui.queue_view_model import (
    QUEUE_FILTERS,
    QUEUE_FILTER_LABELS,
    CardModel,
    build_card_model,
    empty_message,
    filter_counts,
    filter_items,
    order_for_live_panel,
    plan_card_updates,
    row_detail_text,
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


def test_filter_counts_and_filters():
    """Verify QUEUE_FILTERS constants and filter_counts categorizations."""
    assert QUEUE_FILTERS == ("all", "active", "completed", "failed")
    assert QUEUE_FILTER_LABELS["all"] == "全部"
    assert QUEUE_FILTER_LABELS["active"] == "進行中"
    assert QUEUE_FILTER_LABELS["completed"] == "已完成"
    assert QUEUE_FILTER_LABELS["failed"] == "失敗"

    items = [
        SimpleNamespace(status=DownloadStatus.PENDING),
        SimpleNamespace(status=DownloadStatus.DOWNLOADING),
        SimpleNamespace(status=DownloadStatus.COMPLETED),
        SimpleNamespace(status=DownloadStatus.COMPLETED),
        SimpleNamespace(status=DownloadStatus.FAILED),
        SimpleNamespace(status=DownloadStatus.CANCELLED),
    ]

    counts = filter_counts(items)
    # all: non-cancelled (5 items)
    assert counts["all"] == 5
    # active: pending + downloading (2 items)
    assert counts["active"] == 2
    # completed: 2 items
    assert counts["completed"] == 2
    # failed: 1 item
    assert counts["failed"] == 1


def test_filter_items_order_and_filtering():
    """Verify filter_items sorts via order_for_live_panel and filters by category."""
    items = [
        SimpleNamespace(id="w1", status=DownloadStatus.PENDING, created_at=10.0),
        SimpleNamespace(id="c1", status=DownloadStatus.COMPLETED, created_at=1.0, completed_at=5.0),
        SimpleNamespace(id="f1", status=DownloadStatus.FAILED, created_at=2.0),
        SimpleNamespace(id="dl1", status=DownloadStatus.DOWNLOADING, created_at=12.0),
        SimpleNamespace(id="can", status=DownloadStatus.CANCELLED, created_at=20.0),
    ]

    # "all" -> excludes cancelled, sorted
    all_res = filter_items(items, "all")
    assert [it.id for it in all_res] == ["dl1", "w1", "f1", "c1"]

    # "active" -> dl1, w1
    active_res = filter_items(items, "active")
    assert [it.id for it in active_res] == ["dl1", "w1"]

    # "completed" -> c1
    comp_res = filter_items(items, "completed")
    assert [it.id for it in comp_res] == ["c1"]

    # "failed" -> f1
    fail_res = filter_items(items, "failed")
    assert [it.id for it in fail_res] == ["f1"]

    # unknown key -> falls back to "all"
    unknown_res = filter_items(items, "non_existent_key")
    assert [it.id for it in unknown_res] == ["dl1", "w1", "f1", "c1"]


def test_row_detail_text_all_states():
    """Verify row_detail_text for completed, failed, and other states."""
    # 1. Completed with saved_filepath and file_size
    m_comp = CardModel(
        id="c1", title="Comp", format_label="MP3", status_key="completed",
        status_text="已完成", percent_text="100%", speed_text="", progress=1.0,
        note="", error_title="", error_code="", error_message="", actions=(),
        thumbnail="", saved_filepath="D:/Music/song.mp3", file_size="8.4 MB", output_path="D:/Music",
    )
    line1, line2 = row_detail_text(m_comp)
    assert line1 == "D:/Music/song.mp3"
    assert line2 == "8.4 MB"

    # 2. Completed without saved_filepath -> falls back to output_path
    m_comp_fallback = CardModel(
        id="c2", title="Comp Fallback", format_label="MP3", status_key="completed",
        status_text="已完成", percent_text="100%", speed_text="", progress=1.0,
        note="", error_title="", error_code="", error_message="", actions=(),
        thumbnail="", saved_filepath="", file_size="", output_path="D:/Music",
    )
    line1, line2 = row_detail_text(m_comp_fallback)
    assert line1 == "D:/Music"
    assert line2 == ""

    # 3. Failed with error_code and error_message
    m_fail = CardModel(
        id="f1", title="Fail", format_label="MP3", status_key="failed",
        status_text="失敗", percent_text="", speed_text="", progress=0.0,
        note="", error_title="下載失敗", error_code="HTTP_403",
        error_message="存取遭拒，建議更新 Cookie", actions=(),
        thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    line1, line2 = row_detail_text(m_fail)
    assert line1 == "錯誤代碼 HTTP_403"
    assert line2 == "存取遭拒，建議更新 Cookie"

    # 4. Failed without error_code or error_message -> UNKNOWN_ERROR and error_title
    m_fail_unknown = CardModel(
        id="f2", title="Fail Unknown", format_label="MP3", status_key="failed",
        status_text="失敗", percent_text="", speed_text="", progress=0.0,
        note="", error_title="未知問題", error_code="", error_message="", actions=(),
        thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    line1, line2 = row_detail_text(m_fail_unknown)
    assert line1 == "錯誤代碼 UNKNOWN_ERROR"
    assert line2 == "未知問題"

    # 5. Waiting / Downloading -> empty lines
    m_dl = CardModel(
        id="dl", title="DL", format_label="MP3", status_key="downloading",
        status_text="下載中", percent_text="50%", speed_text="1MB/s", progress=0.5,
        note="", error_title="", error_code="", error_message="", actions=(),
        thumbnail="", saved_filepath="", file_size="", output_path="",
    )
    assert row_detail_text(m_dl) == ("", "")


def test_empty_message_all_keys():
    """Verify distinct empty message strings for each filter category and fallback."""
    msgs = {k: empty_message(k) for k in QUEUE_FILTERS}
    # All 4 messages must be distinct
    assert len(set(msgs.values())) == 4
    # Unknown key returns "all" message
    assert empty_message("unknown_category") == empty_message("all")


def test_filter_items_with_card_models():
    """Verify passing a list of CardModel to filter_items is not emptied and filters properly."""
    cards = [
        CardModel(
            id="c_wait", title="Waiting Song", format_label="MP3", status_key="waiting",
            status_text="等待中", percent_text="", speed_text="", progress=0.0,
            note="", error_title="", error_code="", error_message="", actions=(),
            thumbnail="", saved_filepath="", file_size="", output_path="",
        ),
        CardModel(
            id="c_dl", title="Downloading Song", format_label="MP3", status_key="downloading",
            status_text="下載中", percent_text="50%", speed_text="1MB/s", progress=0.5,
            note="", error_title="", error_code="", error_message="", actions=(),
            thumbnail="", saved_filepath="", file_size="", output_path="",
        ),
        CardModel(
            id="c_done", title="Completed Song", format_label="MP3", status_key="completed",
            status_text="已完成", percent_text="100%", speed_text="", progress=1.0,
            note="", error_title="", error_code="", error_message="", actions=(),
            thumbnail="", saved_filepath="", file_size="", output_path="",
        ),
        CardModel(
            id="c_fail", title="Failed Song", format_label="MP3", status_key="failed",
            status_text="失敗", percent_text="", speed_text="", progress=0.0,
            note="", error_title="", error_code="ERR", error_message="msg", actions=(),
            thumbnail="", saved_filepath="", file_size="", output_path="",
        ),
        CardModel(
            id="c_cancel", title="Cancelled Song", format_label="MP3", status_key="cancelled",
            status_text="已取消", percent_text="", speed_text="", progress=0.0,
            note="", error_title="", error_code="", error_message="", actions=(),
            thumbnail="", saved_filepath="", file_size="", output_path="",
        ),
    ]

    all_cards = filter_items(cards, "all")
    assert len(all_cards) == 4
    assert [c.id for c in all_cards] == ["c_dl", "c_wait", "c_fail", "c_done"]

    active_cards = filter_items(cards, "active")
    assert [c.id for c in active_cards] == ["c_dl", "c_wait"]

    completed_cards = filter_items(cards, "completed")
    assert [c.id for c in completed_cards] == ["c_done"]

    failed_cards = filter_items(cards, "failed")
    assert [c.id for c in failed_cards] == ["c_fail"]
