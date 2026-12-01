# -*- coding: utf-8 -*-
"""
Layout and UI Smoke Verification Tool for EasyMusicDL (Milestone M7).
Usage: python tools/ui_smoke.py [--screenshots <dir>]

Performs completely isolated offline inspection of window geometry,
component mapping, boundary constraints, font sizes, control heights,
and shell behavior across primary resolutions.
"""

import argparse
import json
import logging
import os
from pathlib import Path
import platform
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

LONG_TRACK_NAME = (
    "這是一首非常非常長的中英文混合歌曲名稱用於測試介面縮放與單行文字截斷是否正常運作並且不會發生超出視窗邊界或覆蓋按鈕的現象"
    "_Super_Long_Music_Track_Title_With_Many_Characters_1234567890"
)
LONG_QUEUE_TITLE = (
    "這是一個非常非常長的中英文混合佇列任務標題用於測試卡片文字縮放與截斷是否正常運作"
    "_Super_Long_Queue_Title_Track_Name_1234567890_ABCDEFG"
)
LONG_STATUS_NOTE = (
    "封面未嵌入：這是一個很長的狀態附註訊息例如封面未嵌入且音訊標籤寫入失敗等等說明文字_Long_Status_Note_Text"
)

# Pure validation functions (no Tkinter dependencies)


def check_widget_in_bounds(
    left: int,
    top: int,
    right: int,
    bottom: int,
    container_w: int,
    container_h: int,
    margin: int = 2,
) -> Tuple[bool, str]:
    """Check whether a widget bounding box is contained inside container boundaries."""
    if left < -margin:
        return (False, f"左邊界越界: left={left} < {-margin}")
    if top < -margin:
        return (False, f"頂邊界越界: top={top} < {-margin}")
    if right > container_w + margin:
        return (False, f"右邊界越界: right={right} > {container_w + margin}")
    if bottom > container_h + margin:
        return (False, f"底邊界越界: bottom={bottom} > {container_h + margin}")
    return (True, "")


def check_font_size_rule(
    font_size: int,
    min_size: int = 12,
    max_size: int = 18,
) -> Tuple[bool, str]:
    """Check whether font size conforms to the 12-18 pt guideline."""
    if not (min_size <= font_size <= max_size):
        return (False, f"字型大小 {font_size} 不在範圍 [{min_size}, {max_size}] 內")
    return (True, "")


def check_widget_height_rule(
    logical_height: float,
    is_primary: bool = False,
    tolerance: float = 1.0,
) -> Tuple[bool, str]:
    """Check whether control height conforms to guidelines (>=38 standard, >=44 primary)."""
    min_required = 44.0 if is_primary else 38.0
    if logical_height < min_required - tolerance:
        role = "主要動作按鈕" if is_primary else "一般控制元件"
        return (
            False,
            f"{role}高度 {logical_height:.1f} 小於要求 {min_required} (容許誤差 {tolerance})",
        )
    return (True, "")


def check_text_width_rule(
    reqwidth: int,
    width: int,
    tolerance: int = 2,
) -> Tuple[bool, str]:
    """Check whether element width accommodates requested text rendering width."""
    if reqwidth > width + tolerance:
        return (
            False,
            f"文字需求寬度 {reqwidth} 超過元件寬度 {width} (容許誤差 {tolerance})",
        )
    return (True, "")


def extract_widget_font_size(widget: Any) -> Optional[int]:
    """Extract integer font size from a CustomTkinter widget if accessible."""
    try:
        f = widget.cget("font")
        if f is None:
            return None
        if hasattr(f, "cget"):
            try:
                sz = f.cget("size")
                if sz is not None:
                    return abs(int(sz))
            except Exception:
                pass
        if isinstance(f, (list, tuple)) and len(f) >= 2:
            try:
                return abs(int(f[1]))
            except Exception:
                pass
        if isinstance(f, (int, float)):
            return abs(int(f))
    except Exception:
        pass
    return None


def walk_visible_subtrees(widget: Any):
    """Walk mapped widget hierarchy while pruning is_legacy_view subtrees."""
    if getattr(widget, "is_legacy_view", False):
        return
    yield widget
    try:
        children = widget.winfo_children()
    except Exception:
        children = []
    for child in children:
        if getattr(child, "is_legacy_view", False):
            continue
        try:
            if not child.winfo_ismapped():
                continue
        except Exception:
            continue
        yield from walk_visible_subtrees(child)


def _start_watchdog(timeout_seconds: int = 360) -> None:
    """Set 360-second fail-safe watchdog timer."""
    def _timeout_exit():
        time.sleep(timeout_seconds)
        print(f"\n[WATCHDOG] 執行超過 {timeout_seconds} 秒，強制終止。", file=sys.stderr)
        os._exit(3)

    t = threading.Thread(target=_timeout_exit, daemon=True)
    t.start()


def _pump_events(root, duration: float = 0.6) -> None:
    """Pump GUI events continuously for duration seconds to ensure DWM canvas paints."""
    end_time = time.time() + duration
    while time.time() < end_time:
        try:
            root.update_idletasks()
            root.update()
        except Exception:
            break
        time.sleep(0.04)


def _cleanup_logging_handlers() -> None:
    """Flush, close, and remove all logging handlers across loggers to avoid file locks."""
    loggers = [logging.getLogger()] + [
        lg
        for lg in logging.Logger.manager.loggerDict.values()
        if isinstance(lg, logging.Logger)
    ]
    for lg in loggers:
        for h in list(lg.handlers):
            try:
                h.close()
            except Exception:
                pass
            try:
                lg.removeHandler(h)
            except Exception:
                pass
    try:
        logging.shutdown()
    except Exception:
        pass


def check_behavior_parse_failure(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 1: Parse failure displays error card details and opens settings."""
    failures: List[Tuple[str, str, str, str]] = []

    class AgeLimitParser:
        def search(self, query):
            return [], "Sign in to confirm your age. This video may be inappropriate for some users."

        def playlist(self, url):
            from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

            return PlaylistResult(error="Sign in to confirm your age.")

    app.workbench_controller._parsers = AgeLimitParser()
    app.show_page("parse")
    _pump_events(app.root, 0.2)
    app.workbench_controller.submit("age limit query")
    _pump_events(app.root, 0.4)

    if app.workbench_controller.phase != "error":
        failures.append(
            ("行為檢查", "parse", "failure_state", f"phase={app.workbench_controller.phase}，預期 error")
        )
    if not app.parse_view.error_frame.winfo_ismapped():
        failures.append(("行為檢查", "parse", "error_frame", "失敗卡未顯示"))
    else:
        t_txt = app.parse_view.err_title_lbl.cget("text")
        d_txt = app.parse_view.err_detail_lbl.cget("text")
        s_txt = app.parse_view.err_sugg_lbl.cget("text")
        c_txt = app.parse_view.err_code_lbl.cget("text")
        if not t_txt or not d_txt or not s_txt or not c_txt:
            failures.append(
                (
                    "行為檢查",
                    "parse",
                    "error_card_content",
                    f"失敗卡資訊不完整: title='{t_txt}', code='{c_txt}'",
                )
            )

    app.parse_view.err_settings_btn.invoke()
    _pump_events(app.root, 0.3)
    if app.current_page != "settings":
        failures.append(
            (
                "行為檢查",
                "parse",
                "err_settings_btn",
                f"按設定按鈕後頁面為 {app.current_page}，預期 settings",
            )
        )

    return failures


def check_behavior_parse_no_freeze(app: Any, fake_5_candidates: List[dict]) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 2: 3-second background parse does not freeze UI thread timers."""
    failures: List[Tuple[str, str, str, str]] = []
    ticks: List[float] = []
    last_tick = [time.time()]
    running = [True]

    def _tick():
        now = time.time()
        ticks.append(now - last_tick[0])
        last_tick[0] = now
        if running[0]:
            try:
                app.root.after(100, _tick)
            except Exception:
                pass

    app.root.after(100, _tick)

    class DelayParser:
        def search(self, query):
            time.sleep(3.0)
            return fake_5_candidates, ""

        def playlist(self, url):
            from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

            time.sleep(3.0)
            return PlaylistResult(title="Delay", entries=fake_5_candidates)

    app.workbench_controller._parsers = DelayParser()
    app.show_page("parse")
    _pump_events(app.root, 0.2)
    app.workbench_controller.submit("delay query")

    start_t = time.time()
    while time.time() - start_t < 3.6:
        _pump_events(app.root, 0.05)
        if app.workbench_controller.phase == "results":
            break

    running[0] = False
    if len(ticks) < 20:
        failures.append(("行為檢查", "parse", "no_freeze", f"計時器執行次數 {len(ticks)} < 20"))
    intervals = ticks[1:]
    max_interval = max(intervals) if intervals else 0.0
    if max_interval > 0.5:
        failures.append(
            ("行為檢查", "parse", "no_freeze", f"計時器間隔過長: 最大 {max_interval:.3f}s > 0.5s")
        )

    return failures


def check_behavior_outdated_results(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 3: Late arriving slow result A is discarded and does not overwrite fast B."""
    failures: List[Tuple[str, str, str, str]] = []
    gate_A = threading.Event()
    cand_A = [
        {
            "id": "candA",
            "title": "慢查詢歌曲 A",
            "uploader": "歌手 A",
            "duration": 100,
            "duration_str": "1:40",
            "thumbnail": "",
            "url": "https://www.youtube.com/watch?v=candA000001",
        }
    ]
    cand_B = [
        {
            "id": "candB",
            "title": "快查詢歌曲 B",
            "uploader": "歌手 B",
            "duration": 200,
            "duration_str": "3:20",
            "thumbnail": "",
            "url": "https://www.youtube.com/watch?v=candB000002",
        }
    ]

    class OutdatedParser:
        def search(self, query):
            if query == "query_A":
                gate_A.wait(timeout=5.0)
                return cand_A, ""
            elif query == "query_B":
                return cand_B, ""
            return [], ""

        def playlist(self, url):
            from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

            return PlaylistResult(title="B", entries=cand_B)

    app.workbench_controller._parsers = OutdatedParser()
    app.show_page("parse")
    _pump_events(app.root, 0.2)

    app.workbench_controller.submit("query_A")
    _pump_events(app.root, 0.1)

    app.workbench_controller.submit("query_B")
    _pump_events(app.root, 0.3)

    gate_A.set()
    _pump_events(app.root, 0.3)

    if not app.workbench_controller.candidates or app.workbench_controller.candidates[0]["id"] != "candB":
        act_id = (
            app.workbench_controller.candidates[0]["id"]
            if app.workbench_controller.candidates
            else "empty"
        )
        failures.append(
            ("行為檢查", "parse", "outdated_results", f"目前候選為 {act_id}，預期 candB")
        )
    if app.parse_view.preview_title_lbl.cget("text") != "快查詢歌曲 B":
        failures.append(
            (
                "行為檢查",
                "parse",
                "outdated_results",
                f"標題為 {app.parse_view.preview_title_lbl.cget('text')}，預期 快查詢歌曲 B",
            )
        )

    return failures


def check_behavior_inplace_update(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 4: In-place update retains the exact same card widget instance."""
    failures: List[Tuple[str, str, str, str]] = []
    cards_before = app.parse_view.queue_panel.get_cards()
    if not cards_before:
        failures.append(("行為檢查", "queue_panel", "inplace_update", "右欄沒有佇列卡"))
        return failures

    first_card = cards_before[0]
    card_id = first_card.model.id
    item = app.download_manager.get_download_item(card_id)
    if not item:
        failures.append(("行為檢查", "queue_panel", "inplace_update", f"找不到任務 {card_id}"))
        return failures

    item.progress = 65.0
    item.speed = "2.3 MB/s"
    app.parse_view.refresh_queue(app.download_manager.get_snapshot())
    _pump_events(app.root, 0.2)

    cards_after = app.parse_view.queue_panel.get_cards()
    if not cards_after or cards_after[0] is not first_card:
        failures.append(("行為檢查", "queue_panel", "inplace_update", "更新後卡片 widget 非原物件"))

    return failures


def check_behavior_throttling(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 5: Live panel throttles render frequency to at most ~4 renders per second."""
    import math

    failures: List[Tuple[str, str, str, str]] = []
    queue_items = app.download_manager.get_queue()
    if not queue_items:
        failures.append(("行為檢查", "queue_panel", "throttling", "佇列為空無法測試節流"))
        return failures

    item = queue_items[0]
    start_render_count = app.parse_view.queue_panel.render_count
    events_sent = [0]
    stop_bg = threading.Event()

    def _emitter():
        # Evenly emit at least 50 events over ~1.0 second (55 intervals of 0.018s ~ 0.99s)
        total_to_send = 55
        interval = 1.0 / total_to_send
        for i in range(total_to_send):
            if stop_bg.is_set():
                break
            item.progress = float(i % 100)
            app.download_manager._notify_listeners("progress", item.id)
            events_sent[0] += 1
            time.sleep(interval)

    bg_thread = threading.Thread(target=_emitter, daemon=True)
    t0 = time.time()
    bg_thread.start()

    while bg_thread.is_alive():
        _pump_events(app.root, 0.02)

    _pump_events(app.root, 0.3)

    total_elapsed = time.time() - t0
    end_render_count = app.parse_view.queue_panel.render_count
    rendered_diff = end_render_count - start_render_count

    if total_elapsed > 2.5:
        failures.append(
            (
                "行為檢查",
                "queue_panel",
                "throttling",
                f"經過時間 {total_elapsed:.2f}s 超過 2.5s，介面被拖慢",
            )
        )
    max_allowed = math.ceil(total_elapsed / 0.25) + 1
    if not (1 <= rendered_diff <= max_allowed):
        failures.append(
            (
                "行為檢查",
                "queue_panel",
                "throttling",
                f"render_count 增加 {rendered_diff}，預期在 [1, {max_allowed}] 之間 (耗時 {total_elapsed:.2f}s, 送出 {events_sent[0]} 次)",
            )
        )

    return failures


def check_behavior_hidden_page_update(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check: Hidden page item update does not leave ghost buttons and keeps empty state hidden."""
    failures: List[Tuple[str, str, str, str]] = []
    queue_items = app.download_manager.get_queue()
    pending_items = [
        it for it in queue_items
        if str(getattr(it, "status", "")).lower() in ("pending", "downloadstatus.pending")
    ]
    if not pending_items:
        failures.append(("行為檢查", "queue_card", "hidden_page_update", "找不到等待中任務進行隱藏頁面測試"))
        return failures

    target_item = pending_items[0]
    app.show_page("library")
    _pump_events(app.root, 0.4)

    from ytdlp_gui.core.download_manager import DownloadStatus
    target_item.status = DownloadStatus.COMPLETED
    target_item.stage = "finished"
    target_item.progress = 100.0
    target_item.status_note = "封面未嵌入"

    app.download_manager._notify_listeners("status_changed", target_item.id)
    _pump_events(app.root, 0.4)

    app.show_page("parse")
    _pump_events(app.root, 0.4)

    cards = [c for c in app.parse_view.queue_panel.get_cards() if c.model.id == target_item.id]
    if not cards:
        failures.append(("行為檢查", "queue_card", "hidden_page_update", f"找不到卡片 {target_item.id}"))
        return failures

    card = cards[0]
    if card.btn_cancel.winfo_manager() != "":
        failures.append(("行為檢查", "queue_card", "hidden_page_update", "完成卡片上取消按鈕仍顯示 (winfo_manager != '')"))
    if card.btn_open_folder.winfo_manager() == "":
        failures.append(("行為檢查", "queue_card", "hidden_page_update", "完成卡片上開啟資料夾按鈕未顯示 (winfo_manager == '')"))

    if app.parse_view.queue_panel.empty_label.winfo_manager() != "":
        failures.append(("行為檢查", "queue_panel", "hidden_page_update", "切換回解析頁後空佇列說明仍顯示"))

    return failures


def check_behavior_candidate_rebuild_optimization(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check: Clicking another candidate row updates selection without recreating rows."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("parse")
    _pump_events(app.root, 0.2)

    fake_candidates = [
        {
            "id": f"opt_cand_{i}",
            "title": f"Candidate Track {i}",
            "uploader": f"Artist {i}",
            "duration": 180,
            "duration_str": "3:00",
            "thumbnail": "",
            "url": f"https://www.youtube.com/watch?v=optcand000{i}",
        }
        for i in range(1, 4)
    ]

    class RebuildOptParser:
        def search(self, query):
            return fake_candidates, ""

        def playlist(self, url):
            from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

            return PlaylistResult(title="Playlist", entries=fake_candidates)

    app.workbench_controller._parsers = RebuildOptParser()
    app.workbench_controller.submit("rebuild_opt_query")
    start_t = time.time()
    while time.time() - start_t < 1.0:
        _pump_events(app.root, 0.05)
        if len(app.parse_view._candidate_rows) >= 2:
            break

    if len(app.parse_view._candidate_rows) < 2:
        failures.append(("行為檢查", "candidate_list", "rebuild_opt", "候選清單少於 2 列無法測試重繪"))
        return failures

    count_before = app.parse_view.candidate_rebuild_count
    app.parse_view._on_candidate_row_clicked(1)
    _pump_events(app.root, 0.3)

    count_after = app.parse_view.candidate_rebuild_count
    if count_after != count_before:
        failures.append(
            (
                "行為檢查",
                "candidate_list",
                "rebuild_opt",
                f"點擊另一列時候選清單被重建 (重建次數從 {count_before} 變為 {count_after})",
            )
        )

    if app.workbench_controller.preview_index != 1:
        failures.append(
            (
                "行為檢查",
                "candidate_list",
                "rebuild_opt",
                f"點擊第 2 列後 preview_index 為 {app.workbench_controller.preview_index}，預期 1",
            )
        )

    return failures


def check_behavior_cancel(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 6: Cancel calls remove_download exactly once and card vanishes."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("parse")
    _pump_events(app.root, 0.2)

    cancel_item_id = "44444444555555556666666677777774"
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    cards = app.parse_view.queue_panel.get_cards()
    waiting_cards = [
        c for c in cards
        if c.model.status_key in ("waiting", "downloading") and c.model.id == cancel_item_id
    ]
    if not waiting_cards:
        # Create dedicated pending item for cancel test
        new_item = DownloadItem(
            id=cancel_item_id,
            url="https://www.youtube.com/watch?v=cancel000001",
            title="Cancel Test Track",
            status=DownloadStatus.PENDING,
            output_path="test_cancel.mp3",
            stage="preparing",
            progress=0.0,
            audio_format="mp3_320",
            audio_quality_label="MP3 320k",
        )
        with app.download_manager.queue_lock:
            app.download_manager.download_queue.append(new_item)
        app.download_manager._notify_listeners("added", cancel_item_id)
        start_t = time.time()
        while time.time() - start_t < 1.0:
            _pump_events(app.root, 0.05)
            waiting_cards = [
                c for c in app.parse_view.queue_panel.get_cards()
                if c.model.id == cancel_item_id and c.model.status_key in ("waiting", "downloading")
            ]
            if waiting_cards:
                break

    if not waiting_cards:
        failures.append(("行為檢查", "queue_panel", "cancel", "沒有等待中或進行中的卡片"))
        return failures

    target_card = waiting_cards[0]
    target_id = target_card.model.id
    orig_remove = app.download_manager.remove_download
    calls: List[str] = []

    def _tracking_remove(did):
        calls.append(did)
        return orig_remove(did)

    app.download_manager.remove_download = _tracking_remove
    try:
        target_card.btn_cancel.invoke()
        _pump_events(app.root, 0.4)
        if len(calls) != 1:
            failures.append(
                (
                    "行為檢查",
                    "queue_panel",
                    "cancel",
                    f"remove_download 被呼叫 {len(calls)} 次，預期 1 次",
                )
            )
        remaining_ids = [c.model.id for c in app.parse_view.queue_panel.get_cards()]
        if target_id in remaining_ids:
            failures.append(
                ("行為檢查", "queue_panel", "cancel", f"卡片 {target_id} 取消後仍存在於清單")
            )
    finally:
        app.download_manager.remove_download = orig_remove

    return failures


def check_behavior_completed_note(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior Check 7: Completed card displays note; items without note don't display it."""
    failures: List[Tuple[str, str, str, str]] = []
    cards = app.parse_view.queue_panel.get_cards()
    completed_cards = [c for c in cards if c.model.status_key == "completed"]
    if not completed_cards:
        failures.append(("行為檢查", "queue_panel", "completed_note", "沒有已完成卡片"))
        return failures

    comp_card = completed_cards[0]
    if not comp_card.note_label.winfo_manager():
        failures.append(("行為檢查", "queue_panel", "completed_note", "完成卡 note_label 未顯示"))
    elif "封面未嵌入" not in comp_card.note_label.cget("text"):
        failures.append(
            (
                "行為檢查",
                "queue_panel",
                "completed_note",
                f"完成卡 note 為 '{comp_card.note_label.cget('text')}'，預期包含 封面未嵌入",
            )
        )

    for c in cards:
        if not c.model.note and c.model.status_key != "failed":
            if c.note_label.winfo_manager():
                failures.append(
                    (
                        "行為檢查",
                        "queue_panel",
                        "completed_note",
                        f"卡片 {c.model.id} 無 note 但 note_label 仍顯示",
                    )
                )

    return failures


def check_behavior_candidate_rows_visible(
    app: Any,
    fake_5_candidates: Optional[List[dict]] = None,
    test_dimensions: Optional[List[Tuple[int, int]]] = None,
) -> List[Tuple[str, str, str, str]]:
    """Behavior Check: Candidate list shows >= 3 rows on window resize."""
    failures: List[Tuple[str, str, str, str]] = []

    if test_dimensions is None:
        test_dimensions = [(1200, 760), (1020, 660)]

    # 1. Premise: On initial size, obtain 5 candidates with fake parsers and confirm 5 rows in list
    app.show_page("parse")
    app.root.geometry(f"{test_dimensions[0][0]}x{test_dimensions[0][1]}")
    _pump_events(app.root, 0.4)

    if fake_5_candidates is None:
        fake_5_candidates = [
            {
                "id": f"smoke00000{i}",
                "title": f"Smoke Candidate Track {i}",
                "uploader": f"Smoke Artist {i}",
                "duration": 180 + i * 20,
                "duration_str": f"3:{20+i*20:02d}",
                "thumbnail": "",
                "url": f"https://www.youtube.com/watch?v=smoke00000{i}",
            }
            for i in range(1, 6)
        ]

    class Fake5RowsParser:
        def search(self, query):
            return fake_5_candidates, ""

        def playlist(self, url):
            from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

            return PlaylistResult(title="Smoke 5 Rows", entries=fake_5_candidates)

    app.workbench_controller._parsers = Fake5RowsParser()
    app.workbench_controller.submit("smoke 5 rows check query")

    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if (
            app.workbench_controller.phase == "results"
            and len(app.parse_view._candidate_rows) == 5
        ):
            break

    if len(app.parse_view._candidate_rows) != 5:
        failures.append(
            (
                "行為檢查",
                "parse",
                "candidate_rows",
                f"前提失敗: 候選清單未載入 5 列 (目前 {len(app.parse_view._candidate_rows)} 列)",
            )
        )
        return failures

    app._dismiss_update_banner()
    _pump_events(app.root, 0.3)
    if app.update_banner.winfo_manager() != "":
        failures.append(
            (
                "行為檢查",
                "parse",
                "candidate_rows",
                f"前提失敗: 更新橫幅未隱藏 (winfo_manager={app.update_banner.winfo_manager()!r})",
            )
        )
        return failures
    assert app.update_banner.winfo_manager() == ""

    # 2. Sequentially in test dimensions:
    # Only change window geometry, do NOT resubmit query, do NOT call any internal recalculation method, pump >= 1.0s.
    for target_w, target_h in test_dimensions:
        dim_key = f"{target_w}x{target_h}"
        app.root.geometry(dim_key)
        _pump_events(app.root, 1.0)

        # 3. Calculate rows completely located within candidates_scroll._parent_canvas visible bounds
        # using winfo_rooty() and winfo_height()
        canvas = getattr(
            app.parse_view.candidates_scroll,
            "_parent_canvas",
            app.parse_view.candidates_scroll,
        )
        canvas_top = canvas.winfo_rooty()
        canvas_bottom = canvas_top + canvas.winfo_height()

        visible_count = 0
        for row in app.parse_view._candidate_rows:
            try:
                if not row.winfo_ismapped():
                    continue
                row_top = row.winfo_rooty()
                row_bottom = row_top + row.winfo_height()
                if row_top >= canvas_top - 1 and row_bottom <= canvas_bottom + 1:
                    visible_count += 1
            except Exception:
                pass

        preview_h = getattr(app.parse_view, "_current_preview_height", None)
        if preview_h is None:
            try:
                preview_h = app.parse_view.thumb_box.cget("height")
            except Exception:
                preview_h = "未知"

        if visible_count < 3:
            failures.append(
                (
                    dim_key,
                    "parse",
                    "candidate_rows",
                    f"候選清單完整可見列數只有 {visible_count} 列（預期 >= 3），目前預覽高度為 {preview_h}",
                )
            )

    return failures


def check_behavior_queue_filters(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 1: Filter capsule counts match queue; selecting 'failed' or 'completed' filters rows."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    id_p = "91000000000000000000000000000001"
    id_c = "91000000000000000000000000000002"
    id_f = "91000000000000000000000000000003"
    id_can = "91000000000000000000000000000004"

    item_p = DownloadItem(id=id_p, status=DownloadStatus.PENDING, title="P Track", url="https://youtube.com/watch?v=p1")
    item_c = DownloadItem(id=id_c, status=DownloadStatus.COMPLETED, title="C Track", url="https://youtube.com/watch?v=c1")
    item_f = DownloadItem(id=id_f, status=DownloadStatus.FAILED, title="F Track", url="https://youtube.com/watch?v=f1")
    item_can = DownloadItem(id=id_can, status=DownloadStatus.CANCELLED, title="Can Track", url="https://youtube.com/watch?v=can1")

    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [item_p, item_c, item_f, item_can]

    app.queue_view.set_filter("all")
    app.queue_view.refresh(app.download_manager.get_snapshot())
    _pump_events(app.root, 0.2)

    txt_all = app.queue_view.filter_buttons["all"].cget("text")
    txt_act = app.queue_view.filter_buttons["active"].cget("text")
    txt_comp = app.queue_view.filter_buttons["completed"].cget("text")
    txt_fail = app.queue_view.filter_buttons["failed"].cget("text")

    if txt_all != "全部 3":
        failures.append(("行為檢查", "queue", "filter_capsules", f"全部 膠囊文字為 '{txt_all}'，預期 '全部 3'"))
    if txt_act != "進行中 1":
        failures.append(("行為檢查", "queue", "filter_capsules", f"進行中 膠囊文字為 '{txt_act}'，預期 '進行中 1'"))
    if txt_comp != "已完成 1":
        failures.append(("行為檢查", "queue", "filter_capsules", f"已完成 膠囊文字為 '{txt_comp}'，預期 '已完成 1'"))
    if txt_fail != "失敗 1":
        failures.append(("行為檢查", "queue", "filter_capsules", f"失敗 膠囊文字為 '{txt_fail}'，預期 '失敗 1'"))

    app.queue_view.set_filter("failed")
    _pump_events(app.root, 0.2)
    cards = app.queue_view.get_cards()
    if len(cards) != 1 or cards[0].model.status_key != "failed":
        failures.append(("行為檢查", "queue", "filter_failed", f"選取失敗後卡片數為 {len(cards)}，預期 1 張失敗卡片"))

    app.queue_view.set_filter("completed")
    _pump_events(app.root, 0.2)
    cards = app.queue_view.get_cards()
    if len(cards) != 1 or cards[0].model.status_key != "completed":
        failures.append(("行為檢查", "queue", "filter_completed", f"選取已完成後卡片數為 {len(cards)}，預期 1 張已完成卡片"))

    app.queue_view.set_filter("all")
    return failures


def check_behavior_queue_cancel_sync(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 2: Canceling a row in queue page calls remove_download exactly once, row vanishes, and parse panel syncs."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    id_target = "92000000000000000000000000000001"
    item = DownloadItem(
        id=id_target,
        status=DownloadStatus.PENDING,
        title="Cancel In Queue Track",
        url="https://youtube.com/watch?v=cancel92",
    )
    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [item]

    app.queue_view.set_filter("all")
    snapshot = app.download_manager.get_snapshot()
    app.queue_view.refresh(snapshot)
    app.parse_view.refresh_queue(snapshot)
    _pump_events(app.root, 0.2)

    cards = app.queue_view.get_cards()
    if not cards:
        failures.append(("行為檢查", "queue", "cancel", "佇列頁沒有卡片"))
        return failures

    orig_remove = app.download_manager.remove_download
    calls: List[str] = []

    def _tracking_remove(did):
        calls.append(did)
        return orig_remove(did)

    app.download_manager.remove_download = _tracking_remove
    try:
        cards[0].btn_cancel.invoke()
        _pump_events(app.root, 0.3)

        if len(calls) != 1:
            failures.append(("行為檢查", "queue", "cancel", f"remove_download 被呼叫 {len(calls)} 次，預期 1 次"))
        elif calls[0] != id_target:
            failures.append(("行為檢查", "queue", "cancel", f"remove_download 傳入 id={calls[0]}，預期 {id_target}"))

        cur_queue_cards = [c.model.id for c in app.queue_view.get_cards()]
        if id_target in cur_queue_cards:
            failures.append(("行為檢查", "queue", "cancel", "卡片取消後仍存在於下載佇列頁"))

        app.show_page("parse")
        _pump_events(app.root, 0.2)
        parse_panel_cards = [c.model.id for c in app.parse_view.queue_panel.get_cards()]
        if id_target in parse_panel_cards:
            failures.append(("行為檢查", "parse", "cancel", "卡片取消後切回解析頁右欄仍存在"))
    finally:
        app.download_manager.remove_download = orig_remove

    return failures


def check_behavior_queue_retry_all(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 3: Retry all failed transitions failed rows to waiting, syncing parse right panel."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    id_f1 = "93000000000000000000000000000001"
    id_f2 = "93000000000000000000000000000002"
    f1 = DownloadItem(id=id_f1, status=DownloadStatus.FAILED, title="Retry Fail 1", url="https://youtube.com/watch?v=rf1")
    f2 = DownloadItem(id=id_f2, status=DownloadStatus.FAILED, title="Retry Fail 2", url="https://youtube.com/watch?v=rf2")

    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [f1, f2]

    app.queue_view.set_filter("all")
    snapshot = app.download_manager.get_snapshot()
    app.queue_view.refresh(snapshot)
    app.parse_view.refresh_queue(snapshot)
    _pump_events(app.root, 0.2)

    app.queue_view.retry_all_button.invoke()
    _pump_events(app.root, 0.4)

    queue_statuses = [c.model.status_key for c in app.queue_view.get_cards()]
    if not queue_statuses or any(s != "waiting" for s in queue_statuses):
        failures.append(("行為檢查", "queue", "retry_all", f"重試全部失敗後佇列卡片狀態為 {queue_statuses}，預期全為 waiting"))

    app.show_page("parse")
    _pump_events(app.root, 0.2)
    panel_statuses = [c.model.status_key for c in app.parse_view.queue_panel.get_cards()]
    if not panel_statuses or any(s != "waiting" for s in panel_statuses):
        failures.append(("行為檢查", "parse", "retry_all", f"重試全部失敗後解析頁右欄狀態為 {panel_statuses}，預期全為 waiting"))

    return failures


def check_behavior_queue_clear_buttons_and_disabled(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 4: Clear completed and clear failed only remove corresponding items; buttons disable at count 0."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    id_c = "94000000000000000000000000000001"
    id_f = "94000000000000000000000000000002"
    id_p = "94000000000000000000000000000003"

    c_item = DownloadItem(id=id_c, status=DownloadStatus.COMPLETED, title="Completed Item", url="https://youtube.com/watch?v=c94")
    f_item = DownloadItem(id=id_f, status=DownloadStatus.FAILED, title="Failed Item", url="https://youtube.com/watch?v=f94")
    p_item = DownloadItem(id=id_p, status=DownloadStatus.PENDING, title="Pending Item", url="https://youtube.com/watch?v=p94")

    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [c_item, f_item, p_item]

    app.queue_view.set_filter("all")
    app.queue_view.refresh(app.download_manager.get_snapshot())
    _pump_events(app.root, 0.2)

    if app.queue_view.clear_completed_button.cget("state") != "normal":
        failures.append(("行為檢查", "queue", "clear_completed", "有完成項目時清除已完成按鈕未啟用"))
    if app.queue_view.clear_failed_button.cget("state") != "normal":
        failures.append(("行為檢查", "queue", "clear_failed", "有失敗項目時清除失敗按鈕未啟用"))

    app.queue_view.clear_completed_button.invoke()
    _pump_events(app.root, 0.3)

    rem_ids = [c.model.id for c in app.queue_view.get_cards()]
    if id_c in rem_ids:
        failures.append(("行為檢查", "queue", "clear_completed", "清除已完成後完成項仍存在"))
    if id_f not in rem_ids or id_p not in rem_ids:
        failures.append(("行為檢查", "queue", "clear_completed", "清除已完成誤移除了失敗或等待中的項目"))
    if app.queue_view.clear_completed_button.cget("state") != "disabled":
        failures.append(("行為檢查", "queue", "clear_completed", "完成項為 0 時清除已完成按鈕未停用"))

    app.queue_view.clear_failed_button.invoke()
    _pump_events(app.root, 0.3)

    rem_ids2 = [c.model.id for c in app.queue_view.get_cards()]
    if id_f in rem_ids2:
        failures.append(("行為檢查", "queue", "clear_failed", "清除失敗後失敗項仍存在"))
    if id_p not in rem_ids2:
        failures.append(("行為檢查", "queue", "clear_failed", "清除失敗誤移除了等待中的項目"))
    if app.queue_view.clear_failed_button.cget("state") != "disabled":
        failures.append(("行為檢查", "queue", "clear_failed", "失敗項為 0 時清除失敗按鈕未停用"))
    if app.queue_view.retry_all_button.cget("state") != "disabled":
        failures.append(("行為檢查", "queue", "retry_all", "失敗項為 0 時重試全部按鈕未停用"))

    return failures


def check_behavior_queue_detailed_card_display(
    app: Any, downloads_dir: Optional[Path] = None
) -> List[Tuple[str, str, str, str]]:
    """Behavior 5: Completed row displays note when present and hides it when absent; failed row displays code and error without click."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
    import customtkinter as ctk

    if downloads_dir is None:
        import ytdlp_gui.utils.paths as paths_mod
        downloads_dir = paths_mod.get_default_downloads_dir()

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    id_c_note = "95000000000000000000000000000001"
    id_c_plain = "95000000000000000000000000000002"
    id_fail = "95000000000000000000000000000003"

    song1_path = str(downloads_dir / "song1.mp3")
    song2_path = str(downloads_dir / "song2.mp3")

    item_c_note = DownloadItem(
        id=id_c_note,
        status=DownloadStatus.COMPLETED,
        title="Completed With Note",
        url="https://youtube.com/watch?v=c951",
        status_note="封面未嵌入",
        file_size="12.3 MB",
        saved_filepath=song1_path,
        output_path=song1_path,
    )
    item_c_plain = DownloadItem(
        id=id_c_plain,
        status=DownloadStatus.COMPLETED,
        title="Completed Plain",
        url="https://youtube.com/watch?v=c952",
        status_note="",
        file_size="8.1 MB",
        saved_filepath=song2_path,
        output_path=song2_path,
    )
    item_fail = DownloadItem(
        id=id_fail,
        status=DownloadStatus.FAILED,
        title="Failed Track Detailed",
        url="https://youtube.com/watch?v=f953",
        error_code="ERR_CUSTOM_TEST",
        error_message="測試錯誤說明訊息與建議措施",
    )

    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [item_c_note, item_c_plain, item_fail]

    app.queue_view.set_filter("all")
    app.queue_view.refresh(app.download_manager.get_snapshot())
    _pump_events(app.root, 0.2)

    cards_by_id = {c.model.id: c for c in app.queue_view.get_cards()}

    card1 = cards_by_id.get(id_c_note)
    if not card1 or not card1.note_label.winfo_manager() or card1.note_label.cget("text") != "封面未嵌入":
        failures.append(("行為檢查", "queue", "detailed_card", "有 status_note 的完成列未顯示「封面未嵌入」"))

    card2 = cards_by_id.get(id_c_plain)
    if not card2 or card2.note_label.winfo_manager():
        failures.append(("行為檢查", "queue", "detailed_card", "無 status_note 的完成列仍顯示了 note_label"))

    card3 = cards_by_id.get(id_fail)
    if not card3:
        failures.append(("行為檢查", "queue", "detailed_card", "失敗卡片不存在"))
    else:
        if not hasattr(card3, "detailed_frame") or not card3.detailed_frame.winfo_manager():
            failures.append(("行為檢查", "queue", "detailed_card", "失敗列詳細區未預設展開顯示"))
        else:
            line1_txt = card3.detail_line1_lbl.cget("text")
            line2_txt = card3.detail_line2_lbl.cget("text")
            if "ERR_CUSTOM_TEST" not in line1_txt:
                failures.append(("行為檢查", "queue", "detailed_card", f"失敗列未顯示錯誤代碼: {line1_txt}"))
            if "測試錯誤說明訊息" not in line2_txt:
                failures.append(("行為檢查", "queue", "detailed_card", f"失敗列未顯示完整說明: {line2_txt}"))

    # Check heights: completed <= 145, failed <= 180 (logical pixels)
    for c_card, c_name in [(card1, "完成列(含註記)"), (card2, "完成列(一般)")]:
        if c_card:
            scaling = ctk.ScalingTracker.get_widget_scaling(c_card) or 1.0
            log_h = c_card.winfo_height() / scaling
            if log_h > 145:
                failures.append(("行為檢查", "queue", "detailed_card_height", f"{c_name}高度 {log_h:.1f} 超過上限 145"))

    if card3:
        scaling = ctk.ScalingTracker.get_widget_scaling(card3) or 1.0
        log_h = card3.winfo_height() / scaling
        if log_h > 180:
            failures.append(("行為檢查", "queue", "detailed_card_height", f"失敗列高度 {log_h:.1f} 超過上限 180"))

    return failures


def check_behavior_queue_hidden_throttling(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 6: QueueView does not increment render_count when hidden; updates to latest when shown."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("parse")
    _pump_events(app.root, 0.2)

    before_count = app.queue_view.render_count

    app._on_bridge_events([("progress", "any_id")])
    _pump_events(app.root, 0.2)

    if app.queue_view.render_count != before_count:
        failures.append((
            "行為檢查",
            "queue",
            "render_count",
            f"佇列頁不可見時收到事件仍增加了 render_count ({before_count} -> {app.queue_view.render_count})",
        ))

    new_id = "96000000000000000000000000000001"
    item = DownloadItem(id=new_id, status=DownloadStatus.PENDING, title="Hidden Test Track", url="https://youtube.com/watch?v=h96")
    with app.download_manager.queue_lock:
        app.download_manager.download_queue.append(item)

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    if app.queue_view.render_count <= before_count:
        failures.append((
            "行為檢查",
            "queue",
            "render_count",
            f"切換至佇列頁後 render_count 未增加 ({before_count} -> {app.queue_view.render_count})",
        ))

    card_ids = [c.model.id for c in app.queue_view.get_cards()]
    if new_id not in card_ids:
        failures.append(("行為檢查", "queue", "hidden_refresh", "切換回佇列頁後內容未反映最新 snapshot"))

    return failures


def check_behavior_queue_preserves_files(app: Any, downloads_dir: Path) -> List[Tuple[str, str, str, str]]:
    """Behavior 7: Clear completed and retry do not delete completed downloaded output files."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus

    app.show_page("queue")
    _pump_events(app.root, 0.2)

    fake_file = downloads_dir / "keep_me_safe.mp3"
    fake_file.write_bytes(b"IMPORTANT_AUDIO_DATA")

    id_safe = "97000000000000000000000000000001"
    safe_item = DownloadItem(
        id=id_safe,
        status=DownloadStatus.COMPLETED,
        title="Safe Download Track",
        url="https://youtube.com/watch?v=safe97",
        saved_filepath=str(fake_file),
        output_path=str(fake_file),
    )

    with app.download_manager.queue_lock:
        app.download_manager.download_queue = [safe_item]

    app.queue_view.set_filter("all")
    app.queue_view.refresh(app.download_manager.get_snapshot())
    _pump_events(app.root, 0.2)

    app.queue_view.clear_completed_button.invoke()
    _pump_events(app.root, 0.3)

    if not fake_file.exists():
        failures.append(("行為檢查", "queue", "preserve_files", "清除已完成時誤刪了已下載檔案"))
    elif fake_file.read_bytes() != b"IMPORTANT_AUDIO_DATA":
        failures.append(("行為檢查", "queue", "preserve_files", "清除已完成時修改了檔案內容"))

    assert str(downloads_dir).lower() in str(fake_file.resolve()).lower()
    fake_file.unlink()

    return failures


def check_behavior_library_files_and_badge(
    app: Any, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 1: 3 extensions (incl uppercase) listed; .txt and temp subfolders ignored; badge=total."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.4)

    tracks = app.library_view.controller._all_tracks
    names = {t.name for t in tracks}
    exts = {t.extension for t in tracks}

    expected_names = {"test_track_1", "test_track_2", "test_track_3", LONG_TRACK_NAME}
    if not expected_names.issubset(names):
        failures.append(
            (
                "行為檢查",
                "library",
                "file_list",
                f"曲目清單缺少預期檔案: 實際={names}, 預期包含={expected_names}",
            )
        )

    if "notes" in names:
        failures.append(("行為檢查", "library", "file_list", ".txt 檔案不應出現在音樂清單中"))
    if "hidden" in names:
        failures.append(("行為檢查", "library", "file_list", "暫存夾內的音樂檔案不應出現在清單中"))

    if not {".mp3", ".m4a", ".opus"}.issubset(exts):
        failures.append(("行為檢查", "library", "extensions", f"副檔名未正確正規化為小寫: {exts}"))

    badge_lbl = getattr(app.sidebar, "_badges", {}).get("library")
    badge_val = int(badge_lbl.cget("text")) if (badge_lbl and badge_lbl.winfo_manager() != "") else 0
    if badge_val != len(tracks):
        failures.append(
            ("行為檢查", "library", "badge", f"側欄徽章為 {badge_val}，預期總數 {len(tracks)}")
        )

    return failures


def check_behavior_library_search(app: Any) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 2: Search filters matches and count text format; clearing restores full list."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    total = app.library_view.controller.total

    app.library_view.search_entry.delete(0, "end")
    app.library_view.search_entry.insert(0, "track_2")
    app.library_view._apply_search()
    _pump_events(app.root, 0.3)

    matches = app.library_view.controller.matches
    if len(matches) != 1 or matches[0].name != "test_track_2":
        failures.append(
            (
                "行為檢查",
                "library",
                "search",
                f"搜尋 track_2 結果不正確: {[t.name for t in matches]}",
            )
        )

    count_txt = app.library_view.count_label.cget("text")
    if count_txt != f"符合 1 / 共 {total} 首":
        failures.append(
            (
                "行為檢查",
                "library",
                "search_count",
                f"數量文字為 '{count_txt}'，預期 '符合 1 / 共 {total} 首'",
            )
        )

    app.library_view.search_entry.delete(0, "end")
    app.library_view._apply_search()
    _pump_events(app.root, 0.3)

    if len(app.library_view.controller.matches) != total:
        failures.append(
            (
                "行為檢查",
                "library",
                "search_restore",
                f"清空搜尋後曲目數為 {len(app.library_view.controller.matches)}，預期 {total}",
            )
        )

    count_restored = app.library_view.count_label.cget("text")
    if count_restored != f"共 {total} 首":
        failures.append(
            (
                "行為檢查",
                "library",
                "search_restore_count",
                f"清空後數量文字為 '{count_restored}'，預期 '共 {total} 首'",
            )
        )

    return failures


def check_behavior_library_row_click_and_actions(
    app: Any, shell_calls: Dict[str, List[Any]]
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 3: Click row label opens bottom bar with correct path; close bar dismisses."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    rows = app.library_view._row_widgets
    if not rows:
        failures.append(("行為檢查", "library", "row_click", "沒有曲目列可點擊"))
        return failures

    first_row = rows[0]
    expected_path = first_row._track.path

    inner_target = getattr(first_row._title_label, "_label", first_row._title_label)
    inner_target.event_generate("<Button-1>")
    _pump_events(app.root, 0.3)

    if app.library_view.bottom_bar.winfo_manager() == "":
        failures.append(("行為檢查", "library", "bottom_bar", "點擊曲目列後底部列未顯示"))

    if (
        app.library_view.controller.selected is None
        or app.library_view.controller.selected.path != expected_path
    ):
        failures.append(
            (
                "行為檢查",
                "library",
                "selection",
                f"選取狀態未更新為第 1 首路徑 {expected_path}",
            )
        )

    shell_calls["open_file"].clear()
    app.library_view.play_button.invoke()
    _pump_events(app.root, 0.2)
    if not shell_calls["open_file"] or shell_calls["open_file"][-1] != expected_path:
        failures.append(
            (
                "行為檢查",
                "library",
                "play_action",
                f"播放按鈕未呼叫 open_file 或路徑不符: {shell_calls['open_file']}",
            )
        )

    shell_calls["reveal_file"].clear()
    app.library_view.reveal_button.invoke()
    _pump_events(app.root, 0.2)
    if not shell_calls["reveal_file"] or shell_calls["reveal_file"][-1] != expected_path:
        failures.append(
            (
                "行為檢查",
                "library",
                "reveal_action",
                f"顯示位置按鈕未呼叫 reveal_file 或路徑不符: {shell_calls['reveal_file']}",
            )
        )

    # Fix-1 item 1: Click time/size label inner of another row (row 1)
    if len(rows) > 1:
        row1 = rows[1]
        target_meta = getattr(row1._meta_label, "_label", row1._meta_label)
        target_meta.event_generate("<Button-1>")
        _pump_events(app.root, 0.2)
        if (
            app.library_view.controller.selected is None
            or app.library_view.controller.selected.path != row1._track.path
        ):
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "meta_click_selection",
                    f"點擊時間/大小內層標籤後選取未更新為第 2 首: {getattr(app.library_view.controller.selected, 'path', None)}",
                )
            )

    # Fix-1 item 1: Click format badge inner of another row (row 2)
    if len(rows) > 2:
        row2 = rows[2]
        target_badge = getattr(row2._format_label, "_label", row2._format_label)
        target_badge.event_generate("<Button-1>")
        _pump_events(app.root, 0.2)
        if (
            app.library_view.controller.selected is None
            or app.library_view.controller.selected.path != row2._track.path
        ):
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "badge_click_selection",
                    f"點擊格式徽章內層標籤後選取未更新為第 3 首: {getattr(app.library_view.controller.selected, 'path', None)}",
                )
            )

    # Fix-1 item 1: Click row background canvas of another row (row 3)
    if len(rows) > 3:
        row3 = rows[3]
        target_canvas = getattr(row3, "_canvas", row3)
        target_canvas.event_generate("<Button-1>")
        _pump_events(app.root, 0.2)
        if (
            app.library_view.controller.selected is None
            or app.library_view.controller.selected.path != row3._track.path
        ):
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "canvas_click_selection",
                    f"點擊列底畫布後選取未更新為第 4 首: {getattr(app.library_view.controller.selected, 'path', None)}",
                )
            )

    app.library_view.close_bar_button.invoke()
    _pump_events(app.root, 0.3)
    if app.library_view.bottom_bar.winfo_manager() != "":
        failures.append(("行為檢查", "library", "close_bar", "點擊關閉後底部列仍顯示"))
    if app.library_view.controller.selected is not None:
        failures.append(("行為檢查", "library", "close_bar", "點擊關閉後選取未清除"))

    return failures


def check_behavior_library_open_fail_msg(
    app: Any, s_actions: Any, shell_calls: Dict[str, List[Any]]
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 4: Open file failure displays error msg in bottom bar; reveal folder still works."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    rows = app.library_view._row_widgets
    if not rows:
        failures.append(("行為檢查", "library", "open_fail", "沒有曲目列可測試"))
        return failures

    first_row = rows[0]
    app.library_view._on_row_clicked(first_row._track.path)
    _pump_events(app.root, 0.3)

    orig_open = s_actions.open_file
    try:
        s_actions.open_file = lambda p: (False, "找不到可開啟這個檔案的程式")
        app.library_view.play_button.invoke()
        _pump_events(app.root, 0.2)

        msg_txt = app.library_view.bar_msg_label.cget("text")
        if "找不到可開啟這個檔案的程式" not in msg_txt:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "open_fail_msg",
                    f"底部列訊息為 '{msg_txt}'，預期包含 '找不到可開啟這個檔案的程式'",
                )
            )

        shell_calls["reveal_file"].clear()
        app.library_view.reveal_button.invoke()
        _pump_events(app.root, 0.2)
        if not shell_calls["reveal_file"]:
            failures.append(
                ("行為檢查", "library", "reveal_after_fail", "開啟失敗後開啟所在資料夾按鈕未正常運作")
            )
    finally:
        s_actions.open_file = orig_open

    app.library_view._on_close_bar()
    _pump_events(app.root, 0.2)
    return failures


def check_behavior_library_file_deleted_on_play(
    app: Any, fake_downloads: Path, tmp_path: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 5: Deleted file shows message on play and is removed on rescan without exception."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    del_file = fake_downloads / "temp_delete_test.mp3"
    assert str(tmp_path).lower() in str(del_file.resolve()).lower()
    del_file.write_bytes(b"TO_BE_DELETED")

    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if any(t.name == "temp_delete_test" for t in app.library_view.controller.matches):
            break

    app.library_view.controller.select(del_file)
    app.library_view._update_selection_ui()
    _pump_events(app.root, 0.2)

    if app.library_view.controller.selected is None:
        failures.append(("行為檢查", "library", "del_on_play", "選取待刪除檔案失敗"))
        return failures

    assert str(tmp_path).lower() in str(del_file.resolve()).lower()
    del_file.unlink()

    app.library_view.play_button.invoke()
    _pump_events(app.root, 0.3)

    # Wait for background rescan to complete pruning the deleted file
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if (
            app.library_view.controller.phase == "ready"
            and not any(t.name == "temp_delete_test" for t in app.library_view.controller.matches)
        ):
            break

    # Fix-1 item 3: Extra 0.5s pump to ensure rescan completion, then verify notice_label visible with '找不到檔案'
    _pump_events(app.root, 0.5)

    notice = app.library_view.notice_label
    if notice.winfo_manager() == "":
        failures.append(
            ("行為檢查", "library", "del_on_play_notice", "檔案刪除後播放重掃完成，頂部 notice_label 未顯示 (winfo_manager == '')")
        )
    elif "找不到檔案" not in notice.cget("text"):
        failures.append(
            (
                "行為檢查",
                "library",
                "del_on_play_notice",
                f"檔案刪除後播放訊息為 '{notice.cget('text')}'，預期包含 '找不到檔案'",
            )
        )

    if any(t.name == "temp_delete_test" for t in app.library_view.controller.matches):
        failures.append(
            ("行為檢查", "library", "del_on_play_refresh", "清單重新整理後仍包含已刪除檔案")
        )

    app.library_view._clear_notice()
    app.library_view._on_close_bar()
    _pump_events(app.root, 0.2)
    return failures


def check_behavior_library_105_files(
    app: Any, tmp_path: Path, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 6: 105 files displays 100 rows + footer note; badge is 105; search finds #105."""
    failures: List[Tuple[str, str, str, str]] = []
    many_dir = tmp_path / "many_library_105"
    assert str(tmp_path).lower() in str(many_dir.resolve()).lower()
    many_dir.mkdir(parents=True, exist_ok=True)

    for i in range(1, 106):
        fname = "track_extra_special_105.mp3" if i == 105 else f"bulk_track_{i:03d}.mp3"
        f = many_dir / fname
        f.write_bytes(b"BULK")
        t_time = 1700000000.0 - i * 10
        os.utime(f, (t_time, t_time))

    app.settings_manager.set("output_directory", str(many_dir))
    app.library_view.refresh_list()

    start_t = time.time()
    while time.time() - start_t < 3.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.total == 105 and app.library_view.controller.phase == "ready":
            break

    start_t = time.time()
    while time.time() - start_t < 3.0:
        _pump_events(app.root, 0.05)
        if app.library_view._batch_timer is None and len(app.library_view._row_widgets) == 100:
            break

    if len(app.library_view._row_widgets) != 100:
        failures.append(
            (
                "行為檢查",
                "library",
                "105_files_limit",
                f"顯示列數為 {len(app.library_view._row_widgets)}，預期 100 列",
            )
        )

    if app.library_view.controller.hidden_count != 5:
        failures.append(
            (
                "行為檢查",
                "library",
                "105_files_hidden",
                f"hidden_count 為 {app.library_view.controller.hidden_count}，預期 5",
            )
        )

    badge_lbl = getattr(app.sidebar, "_badges", {}).get("library")
    badge_val = int(badge_lbl.cget("text")) if (badge_lbl and badge_lbl.winfo_manager() != "") else 0
    if badge_val != 105:
        failures.append(
            ("行為檢查", "library", "105_files_badge", f"側欄徽章為 {badge_val}，預期 105")
        )

    app.library_view.search_entry.delete(0, "end")
    app.library_view.search_entry.insert(0, "extra_special_105")
    app.library_view._apply_search()
    _pump_events(app.root, 0.3)

    if (
        len(app.library_view.controller.matches) != 1
        or app.library_view.controller.matches[0].name != "track_extra_special_105"
    ):
        failures.append(("行為檢查", "library", "105_files_search", "搜尋未能找到第 101 名以後的曲目"))

    app.library_view.search_entry.delete(0, "end")
    app.library_view._apply_search()
    _pump_events(app.root, 0.2)
    if app.library_view.controller.query != "":
        failures.append(
            (
                "行為檢查",
                "library",
                "105_files_search_clear",
                f"清空搜尋輸入框並套用後 query 為 '{app.library_view.controller.query}'，預期為空字串",
            )
        )

    app.settings_manager.set("output_directory", str(fake_downloads))
    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.total == 4 and app.library_view._batch_timer is None:
            break

    return failures


def check_behavior_library_invalid_folder(
    app: Any, tmp_path: Path, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 7: Non-existent folder displays error reason, 0 rows, badge 0."""
    failures: List[Tuple[str, str, str, str]] = []
    non_existent = tmp_path / "non_existent_folder_abc"
    assert str(tmp_path).lower() in str(non_existent.resolve()).lower()

    app.settings_manager.set("output_directory", str(non_existent))
    app.library_view.refresh_list()

    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "error":
            break

    if app.library_view.controller.phase != "error":
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_phase",
                f"phase 為 {app.library_view.controller.phase}，預期 error",
            )
        )

    if app.library_view.controller.error != "找不到存檔資料夾":
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_reason",
                f"錯誤原因為 '{app.library_view.controller.error}'，預期 '找不到存檔資料夾'",
            )
        )

    if len(app.library_view._row_widgets) != 0:
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_rows",
                f"錯誤狀態下存在 {len(app.library_view._row_widgets)} 列，預期 0 列",
            )
        )

    badge_lbl = getattr(app.sidebar, "_badges", {}).get("library")
    badge_val = int(badge_lbl.cget("text")) if (badge_lbl and badge_lbl.winfo_manager() != "") else 0
    if badge_val != 0:
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_badge",
                f"錯誤狀態下側欄徽章為 {badge_val}，預期 0",
            )
        )

    # Fix-1 item 4: Assert non_existent folder was NOT created and settings_manager setting was NOT reverted
    if non_existent.exists():
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_not_created",
                f"查看不存在的資料夾不應自動建立該資料夾: {non_existent}",
            )
        )

    actual_setting = app.settings_manager.get("output_directory")
    if actual_setting != str(non_existent):
        failures.append(
            (
                "行為檢查",
                "library",
                "invalid_folder_setting_preserved",
                f"存檔資料夾設定不應被改回預設值: 實際='{actual_setting}', 預期='{non_existent}'",
            )
        )

    app.settings_manager.set("output_directory", str(fake_downloads))
    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready":
            break

    return failures


def check_behavior_library_delay_and_outdated(
    app: Any, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 8: 3s scan does not freeze UI timer; late slow scan discarded without overwriting fast."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.gui.library_model import ScanResult, Track

    ticks: List[float] = []
    last_tick = [time.time()]
    running = [True]

    def _tick():
        now = time.time()
        ticks.append(now - last_tick[0])
        last_tick[0] = now
        if running[0]:
            try:
                app.root.after(100, _tick)
            except Exception:
                pass

    app.root.after(100, _tick)

    orig_scan = app.library_view.controller._scan

    def _delayed_scan(f):
        time.sleep(3.0)
        return orig_scan(f)

    app.library_view.controller._scan = _delayed_scan
    app.library_view.refresh_list()

    start_t = time.time()
    while time.time() - start_t < 3.6:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready":
            break

    running[0] = False
    if len(ticks) < 20:
        failures.append(
            ("行為檢查", "library", "no_freeze", f"掃描期間計時器執行次數 {len(ticks)} < 20")
        )
    intervals = ticks[1:]
    max_interval = max(intervals) if intervals else 0.0
    if max_interval > 0.5:
        failures.append(
            ("行為檢查", "library", "no_freeze", f"計時器最大間隔 {max_interval:.3f}s > 0.5s")
        )

    gate_A = threading.Event()
    first_started = threading.Event()
    first_finished = threading.Event()
    track_A = [
        Track(
            path=fake_downloads / "slow_A.mp3",
            name="慢掃描歌曲 A",
            extension=".mp3",
            format_label="MP3",
            size=1000,
            mtime=1700000000.0,
        )
    ]
    track_B = [
        Track(
            path=fake_downloads / "fast_B.mp3",
            name="快掃描歌曲 B",
            extension=".mp3",
            format_label="MP3",
            size=2000,
            mtime=1700000100.0,
        )
    ]

    scan_calls = [0]

    def _race_scan(f):
        scan_calls[0] += 1
        call_num = scan_calls[0]
        if call_num == 1:
            first_started.set()
            gate_A.wait(timeout=5.0)
            res = ScanResult(tracks=track_A, error="")
            first_finished.set()
            return res
        else:
            return ScanResult(tracks=track_B, error="")

    app.library_view.controller._scan = _race_scan

    # 1. 啟動慢掃描
    app.library_view.refresh_list()
    if not first_started.wait(2.0):
        failures.append(
            ("行為檢查", "library", "outdated_race_start", "慢掃描未在 2 秒內進入假函式")
        )

    # 2. 啟動快掃描
    app.library_view.refresh_list()

    # 3. 放行 gate_A 之前，先輪詢確認 controller 與畫面列已是「快掃描歌曲 B」（逾時就記一筆失敗並放行、結束該情境）
    start_t = time.time()
    fast_ready = False
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        ctrl_ok = (
            bool(app.library_view.controller.matches)
            and app.library_view.controller.matches[0].name == "快掃描歌曲 B"
        )
        rows_ok = (
            len(app.library_view._row_widgets) == 1
            and getattr(app.library_view._row_widgets[0], "_track", None) is not None
            and app.library_view._row_widgets[0]._track.name == "快掃描歌曲 B"
        )
        if ctrl_ok and rows_ok:
            fast_ready = True
            break

    if not fast_ready:
        failures.append(
            (
                "行為檢查",
                "library",
                "outdated_race_pre",
                "放行慢掃描前未及時套用快掃描歌曲 B",
            )
        )
        gate_A.set()
        app.library_view.controller._scan = orig_scan
        app.library_view.refresh_list()
        _pump_events(app.root, 0.3)
        return failures

    # 4. 放行 gate_A
    gate_A.set()

    # 5. 慢掃描執行緒也要確認已結束（例如在假函式回傳前 set() 一個事件並等待它）
    if not first_finished.wait(2.0):
        failures.append(
            (
                "行為檢查",
                "library",
                "outdated_race_slow_finish",
                "慢掃描執行緒未在 2 秒內結束",
            )
        )

    # 6. 之後再多處理事件至少 0.5 秒才做最後斷言
    _pump_events(app.root, 0.6)

    # 7. 放行後再斷言仍是 B
    ctrl_ok_after = (
        bool(app.library_view.controller.matches)
        and app.library_view.controller.matches[0].name == "快掃描歌曲 B"
    )
    rows_ok_after = (
        len(app.library_view._row_widgets) == 1
        and getattr(app.library_view._row_widgets[0], "_track", None) is not None
        and app.library_view._row_widgets[0]._track.name == "快掃描歌曲 B"
    )
    if not (ctrl_ok_after and rows_ok_after):
        act_name = (
            app.library_view.controller.matches[0].name
            if app.library_view.controller.matches
            else "empty"
        )
        failures.append(
            (
                "行為檢查",
                "library",
                "outdated_race",
                f"慢掃描完成後曲目或列被覆蓋，目前為 '{act_name}'，預期 '快掃描歌曲 B'",
            )
        )

    app.library_view.controller._scan = orig_scan
    app.library_view.refresh_list()
    _pump_events(app.root, 0.3)

    return failures


def check_behavior_library_open_fail_preserved(
    app: Any, s_actions: Any
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 9: Open fail msg in bar_msg_label remains after refresh_list() and search for same selected track."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    rows = app.library_view._row_widgets
    if not rows:
        failures.append(("行為檢查", "library", "open_fail_preserved", "沒有曲目列可測試"))
        return failures

    first_row = rows[0]
    app.library_view._on_row_clicked(first_row._track.path)
    _pump_events(app.root, 0.3)

    orig_open = s_actions.open_file
    try:
        s_actions.open_file = lambda p: (False, "自訂播放失敗錯誤訊息測試")
        app.library_view.play_button.invoke()
        _pump_events(app.root, 0.2)

        msg1 = app.library_view.bar_msg_label.cget("text")
        if "自訂播放失敗錯誤訊息測試" not in msg1:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "open_fail_preserved_initial",
                    f"播放失敗訊息未顯示在 bar_msg_label: '{msg1}'",
                )
            )

        # Trigger refresh_list() and wait for scan to complete
        app.library_view.refresh_list()
        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if app.library_view.controller.phase == "ready":
                break

        _pump_events(app.root, 0.2)
        msg2 = app.library_view.bar_msg_label.cget("text")
        if "自訂播放失敗錯誤訊息測試" not in msg2:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "open_fail_preserved_rescan",
                    f"重掃後同一首仍選取時播放失敗訊息消失: '{msg2}'",
                )
            )

        # Trigger search matching the selected track
        frag = first_row._track.name[:4]
        app.library_view.search_entry.delete(0, "end")
        app.library_view.search_entry.insert(0, frag)
        app.library_view._apply_search()
        _pump_events(app.root, 0.3)

        msg3 = app.library_view.bar_msg_label.cget("text")
        if "自訂播放失敗錯誤訊息測試" not in msg3:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "open_fail_preserved_search",
                    f"搜尋後同一首仍選取時播放失敗訊息消失: '{msg3}'",
                )
            )
    finally:
        s_actions.open_file = orig_open
        app.library_view.search_entry.delete(0, "end")
        app.library_view._apply_search()
        app.library_view._on_close_bar()
        _pump_events(app.root, 0.2)

    return failures


def check_behavior_library_file_size_change_updates(
    app: Any, fake_downloads: Path, tmp_path: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 10: Rewriting file content updates track size text in row on rescan."""
    failures: List[Tuple[str, str, str, str]] = []
    import customtkinter as ctk
    app.show_page("library")
    _pump_events(app.root, 0.2)

    target_file = fake_downloads / "size_update_test.mp3"
    assert str(tmp_path).lower() in str(target_file.resolve()).lower()
    target_file.write_bytes(b"X" * 1024)  # 1 KB

    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if any(r._track.name == "size_update_test" for r in app.library_view._row_widgets):
            break

    row_matches = [r for r in app.library_view._row_widgets if r._track.name == "size_update_test"]
    if not row_matches:
        failures.append(("行為檢查", "library", "size_change", "未能載入測試檔案 size_update_test"))
        return failures

    old_meta = row_matches[0]._meta_label.cget("text")
    if "1.0 KB" not in old_meta:
        failures.append(
            (
                "行為檢查",
                "library",
                "size_change_initial",
                f"初始大小文字為 '{old_meta}'，預期包含 '1.0 KB'",
            )
        )

    # Change file size to 2 MB and advance mtime
    target_file.write_bytes(b"Y" * (1024 * 1024 * 2))
    new_mtime = time.time() + 10
    os.utime(target_file, (new_mtime, new_mtime))

    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        row_matches = [r for r in app.library_view._row_widgets if r._track.name == "size_update_test"]
        if row_matches and row_matches[0]._track.size != 1024:
            break

    _pump_events(app.root, 0.2)
    row_matches = [r for r in app.library_view._row_widgets if r._track.name == "size_update_test"]
    if not row_matches:
        failures.append(("行為檢查", "library", "size_change", "重整後找不到 size_update_test 列"))
    else:
        new_meta = row_matches[0]._meta_label.cget("text")
        if "2.0 MB" not in new_meta:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "size_change_updated",
                    f"改寫檔案後列大小文字未更新: 舊='{old_meta}', 新='{new_meta}' (預期包含 2.0 MB)",
                )
            )

    # Clean up
    assert str(tmp_path).lower() in str(target_file.resolve()).lower()
    target_file.unlink()
    app.library_view.refresh_list()
    _pump_events(app.root, 0.3)

    return failures


def check_behavior_library_gate_scan_and_folder_change(
    app: Any, tmp_path: Path, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 11: Gated scan displays loading without prior list; folder change immediately clears old rows."""
    failures: List[Tuple[str, str, str, str]] = []
    from ytdlp_gui.gui.library_model import ScanResult, Track
    import customtkinter as ctk

    app.show_page("library")
    _pump_events(app.root, 0.2)

    gate_dir1 = tmp_path / "gate_scan_dir_1"
    gate_dir2 = tmp_path / "gate_scan_dir_2"
    assert str(tmp_path).lower() in str(gate_dir1.resolve()).lower()
    assert str(tmp_path).lower() in str(gate_dir2.resolve()).lower()
    gate_dir1.mkdir(parents=True, exist_ok=True)
    gate_dir2.mkdir(parents=True, exist_ok=True)

    (gate_dir1 / "gate_song_1.mp3").write_bytes(b"DIR1_SONG")
    (gate_dir2 / "gate_song_2.mp3").write_bytes(b"DIR2_SONG")

    gate = threading.Event()
    orig_scan = app.library_view.controller._scan

    def _gated_scan(f):
        gate.wait(timeout=5.0)
        return orig_scan(f)

    app.library_view.controller._scan = _gated_scan

    # 1. No prior list: shows '正在讀取音樂資料夾...' while scan is blocked
    app.library_view._clear_list_scroll()
    app.library_view._rendered_tracks.clear()
    app.library_view.controller.matches.clear()
    app.library_view.controller._all_tracks.clear()
    app.settings_manager.set("output_directory", str(gate_dir1))

    app.library_view.refresh_list()
    _pump_events(app.root, 0.2)

    status_v = app.library_view._active_status_view
    found_loading_msg = False
    if status_v is not None and status_v.winfo_manager() != "":
        for ch in status_v.winfo_children():
            if isinstance(ch, ctk.CTkLabel) and "正在讀取音樂資料夾" in (ch.cget("text") or ""):
                found_loading_msg = True
                break

    if not found_loading_msg:
        failures.append(
            (
                "行為檢查",
                "library",
                "gate_scan_loading",
                f"無舊清單掃描中未顯示「正在讀取音樂資料夾...」 (active_status={status_v})",
            )
        )

    # Release gate to let dir1 finish loading
    gate.set()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready" and len(app.library_view._row_widgets) == 1:
            break

    if len(app.library_view._row_widgets) != 1 or app.library_view._row_widgets[0]._track.name != "gate_song_1":
        failures.append(
            (
                "行為檢查",
                "library",
                "gate_scan_dir1_loaded",
                f"dir1 未能成功載入 gate_song_1: {[r._track.name for r in app.library_view._row_widgets]}",
            )
        )

    # 2. 同一資料夾重掃（假掃描擋住中）時舊列仍在、沒有讀取提示
    gate.clear()
    app.library_view.refresh_list()
    _pump_events(app.root, 0.2)

    if len(app.library_view._row_widgets) != 1 or app.library_view._row_widgets[0]._track.name != "gate_song_1":
        failures.append(
            (
                "行為檢查",
                "library",
                "same_folder_rescan_retains_rows",
                f"同資料夾重掃中舊列未保留: {[getattr(r, '_raw_title', '') for r in app.library_view._row_widgets]}",
            )
        )

    status_v_rescan = app.library_view._active_status_view
    found_loading_in_rescan = False
    if status_v_rescan is not None and status_v_rescan.winfo_manager() != "":
        for ch in status_v_rescan.winfo_children():
            if isinstance(ch, ctk.CTkLabel) and "正在讀取音樂資料夾" in (ch.cget("text") or ""):
                found_loading_in_rescan = True
                break
    if found_loading_in_rescan:
        failures.append(
            (
                "行為檢查",
                "library",
                "same_folder_rescan_no_loading",
                "同資料夾重掃中誤顯示「正在讀取音樂資料夾...」提示",
            )
        )

    gate.set()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready":
            break

    # 3. 換資料夾：先有已繪出的舊清單，再換資料夾；檢查前先斷言舊列確實存在
    assert len(app.library_view._row_widgets) == 1 and app.library_view._row_widgets[0]._track.name == "gate_song_1"

    gate.clear()
    app.settings_manager.set("output_directory", str(gate_dir2))
    app.library_view.refresh_list()
    _pump_events(app.root, 0.2)

    # 同時斷言 (1): 結果回來前舊列已消失
    if len(app.library_view._row_widgets) != 0:
        failures.append(
            (
                "行為檢查",
                "library",
                "folder_change_immediate_clear",
                f"切換資料夾後舊列未立即清空 (仍有 {len(app.library_view._row_widgets)} 列)",
            )
        )

    # 同時斷言 (2): 畫面文字含「正在讀取音樂資料夾」
    status_v_change = app.library_view._active_status_view
    found_loading_on_change = False
    if status_v_change is not None and status_v_change.winfo_manager() != "":
        for ch in status_v_change.winfo_children():
            if isinstance(ch, ctk.CTkLabel) and "正在讀取音樂資料夾" in (ch.cget("text") or ""):
                found_loading_on_change = True
                break

    if not found_loading_on_change:
        failures.append(
            (
                "行為檢查",
                "library",
                "folder_change_shows_loading",
                f"切換資料夾後未顯示「正在讀取音樂資料夾...」 (active_status={status_v_change})",
            )
        )

    # Release gate to let dir2 finish loading
    gate.set()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready" and len(app.library_view._row_widgets) == 1:
            break

    if len(app.library_view._row_widgets) != 1 or app.library_view._row_widgets[0]._track.name != "gate_song_2":
        failures.append(
            (
                "行為檢查",
                "library",
                "gate_scan_dir2_loaded",
                f"dir2 未能成功載入 gate_song_2: {[r._track.name for r in app.library_view._row_widgets]}",
            )
        )

    # Restore controller scan and settings
    app.library_view.controller._scan = orig_scan
    app.settings_manager.set("output_directory", str(fake_downloads))
    app.library_view.refresh_list()
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if app.library_view.controller.phase == "ready":
            break

    return failures


def check_behavior_library_empty_and_loading_search_state(
    app: Any, tmp_path: Path, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 12: Empty folder and loading state with search input do not show '沒有符合的曲目'."""
    failures: List[Tuple[str, str, str, str]] = []
    import customtkinter as ctk

    app.show_page("library")
    _pump_events(app.root, 0.2)

    def _collect_texts(w: Any) -> List[str]:
        texts: List[str] = []
        if isinstance(w, ctk.CTkLabel):
            t = str(w.cget("text") or "")
            if t:
                texts.append(t)
        for ch in w.winfo_children():
            texts.extend(_collect_texts(ch))
        return texts

    empty_dir = tmp_path / "smoke_empty_music_dir"
    assert str(tmp_path).lower() in str(empty_dir.resolve()).lower()
    empty_dir.mkdir(parents=True, exist_ok=True)
    for p in empty_dir.iterdir():
        if p.is_file():
            p.unlink()

    gated_dir = tmp_path / "smoke_gated_dir"
    assert str(tmp_path).lower() in str(gated_dir.resolve()).lower()
    gated_dir.mkdir(parents=True, exist_ok=True)

    orig_scan = app.library_view.controller._scan
    gate = threading.Event()

    try:
        # (a) 存檔資料夾改成工具暫存目錄內的空資料夾、搜尋框填字並套用
        #     → 畫面文字含「目前尚無已下載的音樂」且不含「沒有符合的曲目」
        app.settings_manager.set("output_directory", str(empty_dir))
        app.library_view.refresh_list()
        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if app.library_view.controller.phase == "ready" and app.library_view.controller.total == 0:
                break

        app.library_view.search_entry.delete(0, "end")
        app.library_view.search_entry.insert(0, "任意搜尋字串")
        app.library_view._apply_search()
        _pump_events(app.root, 0.2)

        view_texts_a = " ".join(_collect_texts(app.library_view))
        if "目前尚無已下載的音樂" not in view_texts_a:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "empty_folder_search_state",
                    f"空資料夾有搜尋字串時未顯示「目前尚無已下載的音樂」: '{view_texts_a}'",
                )
            )
        if "沒有符合的曲目" in view_texts_a:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "empty_folder_search_state",
                    f"空資料夾有搜尋字串時誤顯示「沒有符合的曲目」: '{view_texts_a}'",
                )
            )

        # (b) 用可控制放行的假掃描、沒有舊清單時填字並套用 → 顯示「正在讀取音樂資料夾...」
        def _gated_scan(f):
            gate.wait(timeout=5.0)
            return orig_scan(f)

        app.library_view.controller._scan = _gated_scan

        # 清除舊清單並設定到含有檔案的資料夾
        app.library_view._clear_list_scroll()
        app.library_view._rendered_tracks.clear()
        app.library_view.controller.matches.clear()
        app.library_view.controller._all_tracks.clear()
        app.library_view.controller.total = 0

        (gated_dir / "gated_test.mp3").write_bytes(b"GATED_TEST")

        app.settings_manager.set("output_directory", str(gated_dir))
        app.library_view.refresh_list()
        _pump_events(app.root, 0.1)

        # 掃描進行中填字並套用
        app.library_view.search_entry.delete(0, "end")
        app.library_view.search_entry.insert(0, "掃描中搜尋字串")
        app.library_view._apply_search()
        _pump_events(app.root, 0.1)

        view_texts_b = " ".join(_collect_texts(app.library_view))
        if "正在讀取音樂資料夾" not in view_texts_b:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "loading_search_state",
                    f"無舊清單掃描中填字並套用未顯示「正在讀取音樂資料夾...」: '{view_texts_b}'",
                )
            )
        if "沒有符合的曲目" in view_texts_b:
            failures.append(
                (
                    "行為檢查",
                    "library",
                    "loading_search_state",
                    f"無舊清單掃描中填字並套用誤顯示「沒有符合的曲目」: '{view_texts_b}'",
                )
            )

    finally:
        # 放行 gate、還原掃描函式
        gate.set()
        app.library_view.controller._scan = orig_scan

        test_file = gated_dir / "gated_test.mp3"
        if test_file.exists():
            test_file.unlink()

        # 檢查後把搜尋清空並套用、還原存檔資料夾
        app.library_view.search_entry.delete(0, "end")
        app.library_view._apply_search()
        app.settings_manager.set("output_directory", str(fake_downloads))
        app.library_view.refresh_list()
        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if app.library_view.controller.phase == "ready":
                break
        _pump_events(app.root, 0.2)

    return failures


def check_behavior_library_new_row_truncated_without_resize(
    app: Any, fake_downloads: Path, tmp_path: Path
) -> List[Tuple[str, str, str, str]]:
    """M10 Behavior 13: Newly created track row without window resize has title truncated with ellipsis."""
    failures: List[Tuple[str, str, str, str]] = []
    app.show_page("library")
    _pump_events(app.root, 0.2)

    orig_long_row = next(
        (r for r in app.library_view._row_widgets if getattr(r, "_raw_title", "") == LONG_TRACK_NAME),
        None,
    )
    if orig_long_row is None:
        failures.append(("行為檢查", "library", "new_row_truncated", "初始清單找不到長曲名列"))
        return failures

    long_file = fake_downloads / f"{LONG_TRACK_NAME}.mp3"
    assert str(tmp_path).lower() in str(long_file.resolve()).lower()

    # 改動長曲名檔案的內容（讓清單重建）
    long_file.write_bytes(b"DUMMY_LONG_CONTENT_REBUILD_TRIGGER_EXTRA")
    new_mtime = time.time() + 10
    os.utime(long_file, (new_mtime, new_mtime))

    # 視窗尺寸維持不變，refresh_list()
    app.library_view.refresh_list()

    # 等批次完成
    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if (
            app.library_view.controller.phase == "ready"
            and app.library_view._batch_timer is None
            and bool(app.library_view._row_widgets)
        ):
            cur = next(
                (r for r in app.library_view._row_widgets if getattr(r, "_raw_title", "") == LONG_TRACK_NAME),
                None,
            )
            if cur is not None and cur is not orig_long_row:
                break

    _pump_events(app.root, 0.2)

    new_long_row = next(
        (r for r in app.library_view._row_widgets if getattr(r, "_raw_title", "") == LONG_TRACK_NAME),
        None,
    )
    if new_long_row is None:
        failures.append(("行為檢查", "library", "new_row_truncated", "清單重繪後找不到長曲名列"))
        return failures

    # 檢查前斷言該列是新建立的元件（與重建前不是同一個物件）
    if new_long_row is orig_long_row:
        failures.append(
            (
                "行為檢查",
                "library",
                "new_row_truncated",
                "長曲名列未重建新元件 (物件與重建前相同)",
            )
        )

    # 長曲名列要以省略號結尾且不超出列的右緣
    r_lbl = new_long_row._title_label
    inner_lbl = getattr(r_lbl, "_label", r_lbl)
    req_w = inner_lbl.winfo_reqwidth()
    txt = str(r_lbl.cget("text") or "")
    if not txt.endswith("…"):
        failures.append(
            (
                "行為檢查",
                "library",
                "new_row_truncated",
                f"新建長曲名列未以省略號結尾: '{txt}'",
            )
        )
    if req_w > new_long_row.winfo_width():
        failures.append(
            (
                "行為檢查",
                "library",
                "new_row_truncated",
                f"新建長曲名列文字需求寬度 {req_w}px 超過列寬度 {new_long_row.winfo_width()}px",
            )
        )
    lbl_right = inner_lbl.winfo_rootx() + req_w
    cont_right = new_long_row.winfo_rootx() + new_long_row.winfo_width()
    if lbl_right > cont_right + 3:
        failures.append(
            (
                "行為檢查",
                "library",
                "new_row_truncated",
                f"新建長曲名列標籤右緣超出列右緣: label_right={lbl_right} > row_right={cont_right}",
            )
        )

    return failures


def is_descendant_of(w: Any, ancestor: Any) -> bool:
    """Check if widget w is a descendant of ancestor."""
    curr = getattr(w, "master", None)
    while curr is not None:
        if curr is ancestor:
            return True
        curr = getattr(curr, "master", None)
    return False


def _get_card_for_settings_target(settings_view: Any, widget: Any) -> Optional[Any]:
    """Find the top-level card containing the given settings widget."""
    cards = [
        getattr(settings_view, "preferences_card", None),
        getattr(settings_view, "update_card", None),
        getattr(settings_view, "engine_card", None),
        getattr(settings_view, "folder_card", None),
        getattr(settings_view, "diagnostics_card", None),
    ]
    cards = [c for c in cards if c is not None]
    if widget in cards:
        return widget
    curr = widget
    while curr is not None and curr is not settings_view and curr is not getattr(settings_view, "master", None):
        if curr in cards:
            return curr
        curr = getattr(curr, "master", None)
    return None


def _scroll_settings_card_into_view(settings_view: Any, card: Any) -> None:
    """Scroll the given card to the top of settings_view scrollable viewport."""
    canvas = getattr(settings_view, "_parent_canvas", None)
    if canvas is None:
        return
    settings_view.update_idletasks()
    bbox = canvas.bbox("all")
    if not bbox:
        return
    total_h = bbox[3] - bbox[1]
    if total_h <= 0:
        return
    card_y = card.winfo_y()
    fraction = max(0.0, min(1.0, (card_y - 8) / float(total_h)))
    canvas.yview_moveto(fraction)
    settings_view.update_idletasks()


class FakeUpdateChecker:
    def __init__(self, frozen: bool = True):
        self.frozen_val = frozen
        self.releases_page_url = "https://github.com/example/repo/releases/tag/v9.9.9"
        self.repo = "DreamOver9183/EzMusicDL"
        self.download_calls: List[Any] = []
        self.apply_calls: List[Any] = []
        self.download_result = {"ok": True, "staged_dir": "/tmp/fake_staged"}
        self.apply_result = True
        self.check_result: Optional[dict] = None

    def is_frozen(self) -> bool:
        return self.frozen_val

    def check(self, force: bool = False) -> dict:
        if self.check_result is not None:
            return self.check_result
        return {
            "available": True,
            "latest_version": "9.9.9",
            "release_url": self.releases_page_url,
            "assets": [{"name": "EasyMusicDL.zip", "browser_download_url": "https://example.com/dl.zip"}],
        }

    def download_update(self, info, progress_callback=None) -> dict:
        self.download_calls.append(info)
        if progress_callback:
            progress_callback("下載中 50%", 0.5)
        return self.download_result

    def apply_update(self, prepared) -> bool:
        self.apply_calls.append(prepared)
        return self.apply_result


def fake_normalize_analyze(path: Path, cancel_event: Any = None) -> Any:
    """Deterministic analysis: no FFmpeg, no file content needed."""
    from ytdlp_gui.core import mp3_gain, volume_normalizer
    from ytdlp_gui.core.gain_errors import GainError

    name = path.name.lower()
    if "track_3" in name:
        raise GainError(LONG_STATUS_NOTE)
    stamp = volume_normalizer.read_stamp(path)
    if name.endswith(".m4a"):
        return volume_normalizer.Analysis(
            path=path, stamp=stamp, volume_db=92.0, peak_db=-1.0, note=volume_normalizer.MSG_M4A
        )
    return volume_normalizer.Analysis(
        path=path,
        stamp=stamp,
        volume_db=98.0 if "track_1" in name else 80.0,
        peak_db=-2.0,
        unit_db=mp3_gain.STEP_DB,
        min_units=-100,
        max_units=100,
        undo_units=4 if "track_1" in name else 0,
    )


def check_lazy_pages(app: Any, downloads: Any) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """Hidden pages build nothing; shown pages fill up in steps, keep unchanged rows and show new data."""
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
    from ytdlp_gui.gui.components import my_music_view, queue_panel, queue_view

    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str, why: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(("分批建立", "lazy", what, why))

    dm = app.download_manager
    original = list(dm.download_queue)
    music = app.library_view
    extra = []
    try:
        app.show_page("parse")
        _pump_events(app.root, 0.6)
        many = [
            DownloadItem(
                id=f"lazy{i:04d}", url=f"https://www.youtube.com/watch?v=lazy{i:07d}", title=f"song {i}",
                status=DownloadStatus.COMPLETED, output_path=str(downloads), audio_format="mp3_320",
            )
            for i in range(130)
        ]
        before = len(app.queue_view._cards)
        with dm.queue_lock:
            dm.download_queue[:] = many
        app._on_bridge_events([("added", "lazy0000")])
        panel = app.parse_view.queue_panel
        check(len(panel._cards) == queue_panel.FIRST_CARDS, "panel_first", f"即時佇列一開始建立 {len(panel._cards)} 張")
        check(len(app.queue_view._cards) == before, "queue_hidden", "隱藏的佇列頁建立了卡片")
        check(not panel.overflow_label.winfo_manager(), "panel_note", "還沒建立完就顯示其餘項數")
        _pump_events(app.root, 4.0)
        check(len(panel._cards) == 30, "panel_all", f"即時佇列只建立 {len(panel._cards)} 張")
        check("100" in panel.overflow_label.cget("text"), "panel_note", panel.overflow_label.cget("text"))

        app.show_page("queue")
        check(len(app.queue_view._cards) == queue_view.FIRST_CARDS, "queue_first", f"佇列頁一開始建立 {len(app.queue_view._cards)} 張")
        app.root.after(300, app.root.quit)
        app.root.mainloop()  # root.update() would not return before the last step
        app.show_page("parse")
        partial = len(app.queue_view._cards)
        _pump_events(app.root, 0.6)
        check(queue_view.FIRST_CARDS < partial < 100, "queue_partial", f"離開前建立 {partial} 張")
        check(len(app.queue_view._cards) == partial, "queue_paused", "離開佇列頁後仍在建立卡片")
        # Changes made while the page is hidden are there when it is shown
        with dm.queue_lock:
            dm.download_queue[0].title = "changed while hidden"
            del dm.download_queue[1]
        app._on_bridge_events([("updated", "lazy0000")])
        app.show_page("queue")
        end = time.time() + 20
        while time.time() < end and app.queue_view._fill_timer is not None:
            _pump_events(app.root, 0.2)
        ids = [m.id for m in app.queue_view._last_models]
        check(len(ids) == 100 and "lazy0001" not in ids, "queue_all", f"佇列頁顯示 {len(ids)} 張")
        check(app.queue_view._last_models[0].title == "changed while hidden", "queue_fresh", "顯示到舊內容")
        shown = [w for w in app.queue_view.queue_list.winfo_children() if w in list(app.queue_view._cards.values())]
        order = sorted(shown, key=lambda w: w.winfo_y())
        check(order == app.queue_view.get_cards(), "queue_order", f"卡片順序錯誤: {[(w.winfo_y(), w.winfo_ismapped()) for w in shown][:8]} {len(shown)}")
        check("29" in app.queue_view.overflow_label.cget("text"), "queue_note", app.queue_view.overflow_label.cget("text"))
        app.queue_view.set_filter("failed")
        check(len(app.queue_view._cards) == 0, "queue_filter", "篩選後仍有卡片")
        app.queue_view.set_filter("all")

        app.show_page("parse")
        for i in range(40):
            p = downloads / f"lazy song {i:02d}.mp3"
            p.write_bytes(b"x")
            os.utime(p, (1600000000 + i, 1600000000 + i))
            extra.append(p)
        rows = len(music._row_widgets)
        music.refresh_list()
        _pump_events(app.root, 1.2)
        check(len(music._row_widgets) == rows, "library_hidden", "隱藏的我的音樂建立了列")
        check(app.sidebar._badges["library"].cget("text") == str(music.controller.total), "library_badge", "歌曲數量沒有更新")
        app.show_page("library")
        first = len(music._row_widgets)
        check(first < music.controller.total, "library_first", f"我的音樂一次建立 {first} 列")
        end = time.time() + 10
        while time.time() < end and (music._batch_timer or len(music._row_widgets) < music.controller.total):
            _pump_events(app.root, 0.2)
        check(len(music._row_widgets) == music.controller.total, "library_all", f"{len(music._row_widgets)} / {music.controller.total}")
        kept = {row._track.path: row for row in music._row_widgets}
        new = downloads / "lazy newest.mp3"
        new.write_bytes(b"x")
        extra.append(new)
        music.refresh_list()
        end = time.time() + 5
        while time.time() < end and new not in music._rows_by_path:
            _pump_events(app.root, 0.2)
        check(new in music._rows_by_path, "library_new", "新歌沒有出現")
        check(all(music._rows_by_path.get(p) is row for p, row in kept.items()), "library_kept", "沒有變的列被重建")
        by_y = sorted(music._row_widgets, key=lambda w: w.winfo_y())
        check(by_y == music._row_widgets and by_y[0]._track.path == new, "library_order", "列的順序錯誤")
        removed = extra.pop(0)
        removed.unlink()
        music.refresh_list()
        end = time.time() + 5
        while time.time() < end and removed in music._rows_by_path:
            _pump_events(app.root, 0.2)
        check(removed not in music._rows_by_path, "library_removed", "已刪除的歌還在清單")
    finally:
        with dm.queue_lock:
            dm.download_queue[:] = original
        for p in extra:
            p.unlink()
        app.show_page("queue")
        _pump_events(app.root, 0.4)
        app.show_page("library")
        _pump_events(app.root, 1.0)
        app.show_page("parse")
        _pump_events(app.root, 0.4)
    return checks, failures


def check_engine_wiring(app: Any) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """What the window connects at the start. Each of these lines was once removed without any check failing."""
    import gc
    import threading

    from ytdlp_gui.core import binary_manager
    from ytdlp_gui.core import engine_service as es

    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append(("接線", "engine", what, "主視窗沒有正確連接"))

    dm, wb, engine = app.download_manager, app.workbench_controller, app.engine
    original = engine.snapshot()
    check(binary_manager.on_engine_failure == engine.report_broken, "on_engine_failure")
    check(dm._writer is not None and app.settings_manager._writer is not None, "background_saving")
    check(not gc.isenabled() and app._gc._job is not None, "main_thread_gc")
    check(app.settings_controller._bootstrap is not None, "repair")
    events: List[str] = []
    remove = dm.add_listener(lambda event, i: events.append(event))
    try:
        for can_parse, can_download in ((False, False), (True, False), (True, True)):
            engine._snapshot = es.EngineSnapshot(phase=es.READY, can_parse=can_parse, can_download=can_download, report=original.report)
            check(dm.engine_gate() is can_download, f"engine_gate {can_download}")
            check(dm.parse_gate() is can_parse, f"parse_gate {can_parse}")
            check(wb.engine_ready() is can_parse, f"engine_ready {can_parse}")
        engine._update(message="x")
        check("engine" in events, "on_engine_changed")
        engine._snapshot = es.EngineSnapshot(error="E")
        check(wb.engine_wait_text() == "E", "engine_wait_text")

        # The real thing: an unfinished service, started by the window, must work on another thread
        threads: List[Any] = []
        engine._main = lambda: (threads.append(threading.current_thread()), setattr(engine, "_running", False))
        engine.start()
        end = time.time() + 5
        while time.time() < end and not threads:
            _pump_events(app.root, 0.05)
        check(len(threads) == 1 and threads[0] is not threading.main_thread(), "main_thread_is_free")
    finally:
        remove()
        engine.__dict__.pop("_main", None)
        engine._snapshot = original
        app._sync_engine()
    return checks, failures


def check_start_and_exit(fake_root: Any) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """In a process of its own: the window starts the check itself, stays usable, and ends everything."""
    import subprocess as sp

    code = START_AND_EXIT.replace("@SRC@", str((Path(__file__).resolve().parents[1] / "src")).replace("\\", "/"))
    folder = fake_root / "start_exit"
    folder.mkdir()
    failures: List[Tuple[str, str, str, str]] = []
    for how in ("close", "update"):
        result = sp.run(
            [sys.executable, "-X", "utf8", "-c", code, str(folder / how), how], stdout=sp.PIPE, stderr=sp.STDOUT, timeout=120
        )
        text = result.stdout.decode("utf-8", "replace")
        lines = [l for l in text.splitlines() if l.startswith("CHECK ")]
        failures += [("啟動與結束", how, l.split(" ", 2)[2], "") for l in lines if l.startswith("CHECK FAIL")]
        if len(lines) != 13 or result.returncode != 0:
            failures.append(("啟動與結束", how, "process", f"rc={result.returncode} {len(lines)} 項\n" + text[-1500:]))
    return 26, failures


START_AND_EXIT = r"""
import gc, os, sys, threading, time
from pathlib import Path
sys.path.insert(0, "@SRC@")
root = Path(sys.argv[1])
root.mkdir()
from ytdlp_gui.utils import paths
paths.set_isolated_root(root)
os.chdir(root)
import socket, subprocess, tkinter
def no(*a, **k): raise OSError("blocked")
socket.socket.connect = socket.create_connection = socket.getaddrinfo = no
subprocess.Popen = no
tkinter.Misc.clipboard_get = lambda self, **k: ""
from ytdlp_gui.core import binary_manager, process_tracker
from ytdlp_gui.core.cookie_manager import CookieManager
from ytdlp_gui.core.update_checker import UpdateChecker
CookieManager._get_cookie_file_paths = lambda self: []
UpdateChecker.check = lambda self, force=False: {"available": False}
gate, seen = threading.Event(), []
def check_versions(cancel=None):
    seen.append(threading.current_thread())
    gate.wait(20)
    return binary_manager.Versions({"yt-dlp.exe": "1", "ffmpeg.exe": "ffmpeg version 1", "ffprobe.exe": "1", "deno.exe": "deno 1"})
binary_manager.check_versions = check_versions
binary_manager.fetch_latest_ytdlp_tag = lambda timeout=6: None
from ytdlp_gui.gui.main_window import YTDLPGUIApp
def check(ok, name): print("CHECK", "ok" if ok else "FAIL", name, flush=True)
def spin(condition, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        app.root.update(); time.sleep(0.005)
    return condition()
app = YTDLPGUIApp()
check(seen == [], "window is built before the engines are checked")
app.root.update()
check(spin(lambda: seen, 5), "window starts the check by itself")
check(seen and seen[0] is not threading.main_thread(), "check runs on another thread")
searched = []
class P:
    def search(self, q): searched.append(q); return [], "x"
app.workbench_controller._parsers = P()
app.parse_view.url_entry.insert(0, "song")
app.parse_view.parse_button.invoke()
began = time.monotonic(); app.root.update()
check(time.monotonic() - began < 2, "window reacts while the engines are being checked")
check(searched == [] and app.workbench_controller.waiting_for_engine, "search waits")
check("準備中" in app.status_bar.ytdlp_lbl.cget("text"), "status bar says so")
gate.set()
check(spin(lambda: searched, 5), "search starts by itself")
check(spin(lambda: app.engine.snapshot().can_download and "準備中" not in app.status_bar.ytdlp_lbl.cget("text"), 5), "status bar follows")
app.settings_manager._save_lock.acquire()  # the disk is busy: only the save at the end can still do it
app.settings_manager.set("marker", "last change")
app.settings_manager.save_settings()
time.sleep(0.1)
app.settings_manager._writer.close()
app.settings_manager._save_lock.release()
time.sleep(0.5)
app.settings_manager.settings_file.write_text("{}", encoding="utf-8")
if sys.argv[2] == "update":
    try:
        app._exit_for_update()
    except SystemExit:
        pass
else:
    app.on_closing()
check(app.engine._stop.is_set() and binary_manager.on_engine_failure is None, "engine service is stopped")
check(app.settings_manager._writer._closed and app.download_manager._writer._closed, "writers are closed")
check('"last change"' in app.settings_manager.settings_file.read_text(encoding="utf-8"), "last setting is on disk")
check(gc.isenabled(), "garbage collection is back")
check(process_tracker.tracker.shutting_down, "tracker is shut down")
import logging; logging.shutdown()
os.chdir("/")
"""


def check_names_and_playlists(app: Any, key: str) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """Edit dialog and playlist options on the parse page, with real clicks on the real widgets."""
    from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult
    from ytdlp_gui.gui.components.edit_song_dialog import EditSongDialog
    from ytdlp_gui.gui.theme import COLORS, TEXT_PAIRS

    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str, why: str = "") -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append((key, "names", what, why))

    view, wb, dm = app.parse_view, app.workbench_controller, app.download_manager
    real_parsers, real_add, real_find = wb._parsers, dm.add_entries, dm.find_duplicates
    sent: List[Any] = []
    dm.add_entries = lambda entries, **k: (sent.append((entries, k)), [1] * len(entries))[1]
    dm.find_duplicates = lambda urls, f=None: {}
    songs = [
        {"url": f"https://www.youtube.com/watch?v=names{i:06d}", "title": "Artist - Song (Official Video)" + " 很長" * 20 * (i == 1),
         "uploader": "頻道名稱很長 " * 8, "thumbnail": "", "duration_str": "3:00", "playlist_index": i + 1}
        for i in range(3)
    ]

    class Parsers:
        def search(self, query):
            return [dict(songs[0])], ""

        def playlist(self, url):
            return PlaylistResult(title="我的清單", entries=[dict(s) for s in songs])

    wb._parsers = Parsers()
    root = app.root

    def inside(widget: Any) -> bool:
        return bool(widget.winfo_ismapped()) and widget.winfo_rootx() + widget.winfo_width() <= root.winfo_rootx() + root.winfo_width() and (
            widget.winfo_rooty() + widget.winfo_height() <= root.winfo_rooty() + root.winfo_height()
        )

    def dialog() -> Any:
        found = [w for w in view.winfo_children() if isinstance(w, EditSongDialog)]
        return found[0] if found else None

    try:
        app.show_page("parse")
        wb.submit("https://www.youtube.com/playlist?list=PL123456789012")
        _pump_events(root, 0.8)
        for name, widget in (
            ("playlist_box", view.playlist_box), ("folder_switch", view.folder_switch), ("number_switch", view.number_switch),
            ("edit_button", view.edit_button), ("submit", view.submit_button), ("cover", view.cover_switch),
        ):
            check(inside(widget), f"playlist_{name}", "元件沒有完整顯示")
        check(not view.folder_switch.get() and not view.number_switch.get(), "playlist_off", "選項應預設關閉")
        for name, label in (("folder", view.folder_switch), ("number", view.number_switch)):
            check(label._text_label.winfo_reqwidth() <= label._text_label.winfo_width() + 2, f"playlist_{name}_text", "文字放不下")
        channel = view.preview_channel_lbl
        check(channel._label.winfo_reqwidth() <= view.results_frame.winfo_width(), "channel", "頻道名稱超出版面")
        badge = view.duration_badge
        check(view.edit_button.winfo_rootx() + view.edit_button.winfo_width() <= badge.winfo_rootx(), "edit_badge", "修改按鈕蓋住片長")
        view.folder_switch.toggle()
        view.number_switch.toggle()
        wb.toggle_selected(1)
        wb.toggle_selected(2)
        view.submit_button.invoke()
        _pump_events(root, 0.5)
        check(len(sent) == 1 and [e.get("track_number") for e in sent[0][0]] == [2, 3] and sent[0][1].get("subfolder") == "我的清單", "playlist_sent", f"{sent}")

        wb.submit("song")
        _pump_events(root, 0.6)
        check(not view.playlist_box.winfo_ismapped(), "search_no_playlist", "搜尋結果不應有清單選項")
        del sent[:]
        view.submit_button.invoke()
        _pump_events(root, 0.4)
        check(len(sent) == 1 and "subfolder" not in sent[0][1] and "track_number" not in sent[0][0][0], "search_sent", f"{sent}")
        wb.submit("https://www.youtube.com/playlist?list=PL123456789012")
        _pump_events(root, 0.6)
        check(not view.folder_switch.get() and not view.number_switch.get() or view._playlist_shown == "我的清單", "playlist_again")

        saved: List[Any] = []
        for typed, expected in (("", ("", "")), (" x", ("A B x", ""))):
            spaced = EditSongDialog(view, title="A  B", artist="", original_title="A  B", uploader="", on_save=lambda *a: saved.append(a))
            _pump_events(root, 0.4)
            spaced.title_entry.insert("end", typed)
            spaced._save()
            _pump_events(root, 0.2)
            check(saved[-1:] == [expected], "dialog_spaces", f"{saved}")
        spaced = EditSongDialog(view, title="Changed", artist="", original_title="A  B", uploader="", on_save=lambda *a: saved.append(a))
        _pump_events(root, 0.4)
        spaced.reset_button.invoke()
        spaced._save()
        _pump_events(root, 0.2)
        check(saved[-1:] == [("", "")], "dialog_reset_spaces", f"{saved}")

        wb.submit("song")
        _pump_events(root, 0.5)
        view.edit_button.invoke()
        _pump_events(root, 0.6)
        d = dialog()
        check(d is not None, "dialog")
        if d is not None:
            check(d.title_entry.get() == "Artist - Song (Official Video)" and d.artist_entry.get() == "", "dialog_start", d.title_entry.get())
            for w in (d.title_entry, d.artist_entry, d.suggest_button, d.reset_button, d.cancel_button, d.save_button, d.note):
                right = w.winfo_rootx() + w.winfo_width()
                bottom = w.winfo_rooty() + w.winfo_height()
                check(
                    bool(w.winfo_ismapped()) and right <= d.winfo_rootx() + d.winfo_width() and bottom <= d.winfo_rooty() + d.winfo_height(),
                    "dialog_layout", str(w),
                )
                check(w.winfo_reqwidth() <= w.winfo_width() + 2, "dialog_text", str(w))
            legal = {(COLORS[a], COLORS[b]) for a, b in TEXT_PAIRS}
            check((d.note.cget("text_color"), COLORS["bg_surface"]) in legal, "dialog_colors")
            d.suggest_button.invoke()
            check((d.title_entry.get(), d.artist_entry.get()) == ("Song", "Artist"), "dialog_suggest", d.title_entry.get())
            d.reset_button.invoke()
            check((d.title_entry.get(), d.artist_entry.get()) == ("Artist - Song (Official Video)", ""), "dialog_reset")
            d.title_entry.delete(0, "end")
            d.title_entry.insert(0, "  My   Song ")
            d.artist_entry.insert(0, "Me")
            d.save_button.invoke()
            _pump_events(root, 0.4)
            check(dialog() is None, "dialog_closed")
            check(view.preview_title_lbl.cget("text") == "My Song" and view.preview_channel_lbl.cget("text") == "Me", "dialog_saved", view.preview_title_lbl.cget("text"))
            del sent[:]
            view.submit_button.invoke()
            _pump_events(root, 0.4)
            check(bool(sent) and (sent[0][0][0]["custom_title"], sent[0][0][0]["custom_artist"]) == ("My Song", "Me"), "dialog_sent", f"{sent}")
            view.edit_button.invoke()
            _pump_events(root, 0.4)
            d = dialog()
            check(d is not None and d.title_entry.get() == "My Song", "dialog_again")
            if d is not None:
                d.title_entry.delete(0, "end")
                d.cancel_button.invoke()
                _pump_events(root, 0.3)
            check(view.preview_title_lbl.cget("text") == "My Song", "dialog_cancel")
    finally:
        d = dialog()
        if d is not None:
            d.destroy()
        wb._parsers, dm.add_entries, dm.find_duplicates = real_parsers, real_add, real_find
        wb.submit("smoke candidates query")
        _pump_events(root, 0.5)
        view._show_feedback("")
    return checks, failures


def check_library_actions(app: Any, key: str, downloads: Any) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """Sorting, playlist folders and the recycle bin (replaced: nothing is moved by this tool)."""
    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str, why: str = "") -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append((key, "library", what, why))

    view, controller = app.library_view, app.library_view.controller
    folder = downloads / ("My List " + "很長的清單名稱" * 12)
    folder.mkdir()
    song = folder / "in a list.mp3"
    song.write_bytes(b"x" * 999999)
    calls: List[Any] = []
    asked: List[Any] = []
    answers = {"yes": False, "result": (False, "檔案正在使用中")}
    real_recycle, real_ask, old_sort = controller._recycle, view.ask_yes_no, controller.sort
    controller._recycle = lambda *a: (calls.append(a), answers["result"])[1]
    view.ask_yes_no = lambda t, m: (asked.append((t, m)), answers["yes"])[1]

    def settle(condition: Any) -> bool:
        end = time.time() + 6
        while time.time() < end and not condition():
            _pump_events(app.root, 0.1)
        return bool(condition())

    try:
        app.show_page("library")
        check(settle(lambda: song in view._rows_by_path), "folder_song", "清單資料夾的歌沒有顯示")
        row = view._rows_by_path.get(song)
        check(row is not None and "My List" in row._meta_label.cget("text"), "folder_name", "沒有顯示所在資料夾")
        meta = row._meta_label
        check(meta._label.winfo_reqwidth() + meta.winfo_x() <= row.winfo_width(), "folder_name_fits", "清單名稱超出列寬")
        check(view.sort_menu.winfo_reqwidth() <= view.sort_menu.winfo_width() + 2, "sort_menu", "排序選單放不下")
        view._on_sort("依大小")
        _pump_events(app.root, 0.4)
        check(view._row_widgets and view._row_widgets[0]._track.path == song, "sort_size", "依大小排序錯誤")
        check(app.settings_manager.get("library_sort") == "size", "sort_saved")
        view._on_sort("依歌名")
        _pump_events(app.root, 0.4)
        names = [r._track.name.casefold() for r in sorted(view._row_widgets, key=lambda w: w.winfo_y())]
        check(names == sorted(names), "sort_name", f"{names}")

        controller.select(song)
        view._update_selection_ui()
        _pump_events(app.root, 0.5)
        for name in ("play_button", "reveal_button", "recycle_button", "close_bar_button"):
            w = getattr(view, name)
            right = w.winfo_rootx() + w.winfo_width()
            check(bool(w.winfo_ismapped()) and right <= app.root.winfo_rootx() + app.root.winfo_width(), name, "元件沒有完整顯示")
            check(w.winfo_reqwidth() <= w.winfo_width() + 2, f"{name}_text", "文字放不下")
        title = view.bar_title_label
        check(title.winfo_rootx() + title.winfo_width() <= view.play_button.winfo_rootx() + 2, "bar_title", "歌名蓋住按鈕")
        view.recycle_button.invoke()
        check(len(asked) == 1 and "in a list.mp3" in asked[0][1] and "My List" in asked[0][1], "recycle_question", f"{asked}")
        check(calls == [], "recycle_no", "按「否」之後仍有動作")
        answers["yes"] = True
        view.recycle_button.invoke()
        check(view.recycle_button.cget("state") == "disabled", "recycle_busy")
        check(settle(lambda: view.recycle_button.cget("state") == "normal"), "recycle_done")
        info = os.lstat(song)
        check(len(calls) == 1 and calls[0] == (song, info.st_size, info.st_mtime), "recycle_call", f"{calls}")
        _pump_events(app.root, 0.4)
        check("檔案正在使用中" in view.notice_label.cget("text") and view.notice_label.winfo_ismapped(), "recycle_failed", view.notice_label.cget("text"))
        check(song in view._rows_by_path, "recycle_failed_row", "失敗時不應從清單消失")
        answers["result"] = (True, "")
        song.unlink()
        view.recycle_button.invoke()
        check(settle(lambda: song not in view._rows_by_path), "recycle_moved", "移動後仍在清單")
        check(controller.selected is None and not view.bottom_bar.winfo_ismapped(), "recycle_selection", "移動後仍有選取")
        check(not view.notice_label.winfo_ismapped(), "recycle_notice", "成功後仍顯示錯誤")
    finally:
        controller._recycle, view.ask_yes_no = real_recycle, real_ask
        if song.exists():
            song.unlink()
        folder.rmdir()
        controller.clear_selection()
        view._on_sort(dict(view_sorts())[old_sort])
        view.refresh_list()
        _pump_events(app.root, 0.6)
        app.show_page("parse")
    return checks, failures


def view_sorts() -> Any:
    from ytdlp_gui.gui.library_model import SORTS

    return SORTS


def check_engine_banner(app: Any, key: str) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """Every engine state on the parse page: banner inside the window, text fits, page still usable."""
    from ytdlp_gui.core import engine_service as es

    checks = 0
    failures: List[Tuple[str, str, str, str]] = []
    original = app.engine.snapshot()
    long_folder = "C:\\" + "很長的資料夾名稱" * 12
    states = [
        ("checking", es.EngineSnapshot(), "", False),
        ("downloading", es.EngineSnapshot(phase=es.DOWNLOADING, message="正在下載音樂轉檔元件 FFmpeg（105/206 MB）", progress=0.5, busy=True), "cancel", True),
        ("partial", es.EngineSnapshot(phase=es.PARTIAL, can_parse=True, error=es.ERR_FFMPEG, report=original.report), "retry", False),
        ("unavailable", es.EngineSnapshot(phase=es.UNAVAILABLE, error=es.ERR_YTDLP, report=original.report), "retry", False),
        ("folder", es.EngineSnapshot(phase=es.READY, can_parse=True, can_download=True, folder_problem=f"無法寫入下載資料夾：{long_folder}", report=original.report), "settings", False),
        ("ready", original, "", False),
    ]
    calls: List[str] = []
    banner = app.engine_banner
    actions = dict(banner._actions)
    banner._actions = {name: (lambda n=name: calls.append(n)) for name in actions}
    app.show_page("parse")
    try:
        for name, snap, action, has_bar in states:
            app.engine._snapshot = snap
            app._sync_engine()
            _pump_events(app.root, 0.5)

            def fail(what: str, why: str) -> None:
                failures.append((key, f"engine_{name}", what, why))

            checks += 1
            if bool(banner.winfo_ismapped()) != bool(action):
                fail("banner", f"橫幅顯示狀態錯誤: {banner.winfo_ismapped()}")
                continue
            checks += 1
            if not app.parse_view.url_entry.winfo_ismapped() or not app.parse_view.parse_button.winfo_ismapped():
                fail("parse_bar", "網址列沒有顯示")
            checks += 1
            if str(app.parse_view.url_entry.cget("state")) == "disabled":
                fail("url_entry", "引擎未就緒時不可停用網址列")
            for label in (app.status_bar.ytdlp_lbl, app.status_bar.ffmpeg_lbl):
                checks += 1
                if label.winfo_reqwidth() > label.winfo_width() + 2:
                    fail("status_bar", f"文字放不下: {label.cget('text')}")
            checks += 1
            bar_bottom = app.status_bar.winfo_rooty() + app.status_bar.winfo_height()
            if bar_bottom > app.root.winfo_rooty() + app.root.winfo_height() + 2:
                fail("status_bar", "狀態列被推出視窗")
            if not action:
                continue
            for widget_name, widget in (("label", banner.label), ("button", banner.button), ("icon", banner.icon)):
                checks += 1
                right = widget.winfo_rootx() + widget.winfo_width()
                if not widget.winfo_ismapped() or right > banner.winfo_rootx() + banner.winfo_width():
                    fail(widget_name, "元件沒有完整顯示")
            checks += 1
            shown = banner.label.cget("text")
            if not shown or banner.label._label.winfo_reqwidth() > banner.label.winfo_width() + 2:
                fail("label", f"文字放不下: {shown!r}")
            checks += 1
            if name == "folder" and not shown.endswith("…"):
                fail("label", "過長的路徑應該以省略號截斷")
            checks += 1
            if bool(banner.bar.winfo_ismapped()) != has_bar:
                fail("bar", "進度條顯示狀態錯誤")
            checks += 1
            del calls[:]
            banner.button.invoke()
            if calls != [action]:
                fail("button", f"按鈕動作錯誤: {calls}")
    finally:
        banner._actions = actions
        app.engine._snapshot = original
        app._sync_engine()
        _pump_events(app.root, 0.3)
    return checks, failures


def _wait_normalize(app: Any, condition: Any, timeout: float = 5.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        _pump_events(app.root, 0.1)
        if condition():
            return True
    return False


def _wait_normalize_idle(app: Any) -> bool:
    return _wait_normalize(app, lambda: not app.normalize_controller.operation)


def check_history_page(app: Any, key: str, downloads: Any) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """Table layout, long and empty contents, failure, and that only records are ever removed."""
    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
    from ytdlp_gui.gui.components import history_view as hv

    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str, why: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append((key, "history", what, why))

    view, controller, history = app.history_view, app.history_controller, app.download_manager.history_manager
    files = sorted(p.name for p in downloads.iterdir())
    asked: List[Tuple[str, str]] = []
    answer = [False]
    original_ask, original_again = view.ask_yes_no, view.on_download_again
    again: List[Any] = []
    view.ask_yes_no = lambda title, msg: (asked.append((title, msg)), answer[0])[1]
    view.on_download_again = again.append

    def settle() -> None:
        end = time.time() + 5
        _pump_events(app.root, 0.3)
        while time.time() < end and controller.loading:
            _pump_events(app.root, 0.1)
        _pump_events(app.root, 0.3)

    try:
        history.clear()
        app.show_page("history")
        settle()
        check(view.empty_label.cget("text") == "還沒有下載紀錄", "empty", view.empty_label.cget("text"))
        check(view.again_button.cget("state") == "disabled", "empty_again", "沒有選取時不可按重新下載")
        for i in range(230):
            history.add_download(DownloadItem(
                id=f"h{i:03d}", url=f"https://www.youtube.com/watch?v=hist{i:07d}",
                title=("很長的歌名 Very Long Title " * 8) if i % 3 == 0 else f"song {i}",
                uploader="很長的演出者名稱 " * 6 if i % 4 == 0 else "Band",
                status=DownloadStatus.FAILED if i % 5 == 0 else DownloadStatus.COMPLETED,
                audio_format=("mp3_320", "m4a", "opus")[i % 3], output_path=str(downloads),
            ))
        view.on_show()
        settle()
        check(len(view.table.get_children()) == 200, "page", f"第一頁 {len(view.table.get_children())} 列")
        check(view.more_button.cget("state") == "normal", "more", "還有更多時無法按顯示更多")
        failures.extend(check_table(app, key, "history", view, hv.COLUMNS, "History.Treeview", ("normal", "danger")))
        titles = [str(view.table.set(i, "title")) for i in view.table.get_children()]
        check(any(t.endswith("…") for t in titles), "long_title", "超長歌名沒有以省略號截斷")
        for name, widget in view.get_smoke_targets().items():
            right = widget.winfo_rootx() + widget.winfo_width()
            check(
                bool(widget.winfo_ismapped()) and right <= app.root.winfo_rootx() + app.root.winfo_width(),
                name, "元件沒有完整顯示",
            )
        check(view.footer_label._label.winfo_reqwidth() <= view.footer_label.winfo_width() + 2, "footer", "底部文字放不下")
        view.more_button.invoke()
        settle()
        check(len(view.table.get_children()) == 230, "more_rows", f"共 {len(view.table.get_children())} 列")
        order = [r.id for r in controller.records]
        check(list(view.table.get_children()) == order, "order", "列的順序和資料不同")

        view.search_entry.insert(0, "song 7")
        view._apply_search()
        settle()
        check(0 < len(view.table.get_children()) < 60, "search", f"搜尋後 {len(view.table.get_children())} 列")
        view.search_entry.delete(0, "end")
        view.search_entry.insert(0, "no such song")
        view._apply_search()
        settle()
        check(view.empty_label.cget("text") == "沒有符合的紀錄", "no_match", view.empty_label.cget("text"))
        view.search_entry.delete(0, "end")
        view._apply_search()
        view.filter_buttons["failed"].invoke()
        settle()
        check(all(r.status == "failed" for r in controller.records) and controller.total == 46, "filter", f"{controller.total}")
        view.filter_buttons[""].invoke()
        settle()

        first = view.table.get_children()[0]
        view.table.selection_set(first)
        _pump_events(app.root, 0.2)
        check(view.again_button.cget("state") == "normal", "select", "選取後重新下載仍停用")
        view.again_button.invoke()
        check([r.id for r in again] == [first], "again", f"{again}")
        view.remove_button.invoke()
        settle()
        check(len(asked) == 1 and "不會刪除音樂檔" in asked[0][1], "remove_text", f"{asked}")
        check(controller.total == 230, "remove_no", "按「否」之後仍移除了紀錄")
        answer[0] = True
        view.table.selection_set(first)
        view.remove_button.invoke()
        settle()
        check(controller.total == 229 and first not in view.table.get_children(), "remove_yes", f"{controller.total}")
        check("已移除" in view.footer_label.cget("text"), "remove_message", view.footer_label.cget("text"))
        answer[0] = False
        view.clear_button.invoke()
        settle()
        check(controller.total == 229 and "不會刪除音樂檔" in asked[-1][1], "clear_no", f"{controller.total} {asked[-1]}")
        real_search = history.search
        history.search = lambda *a, **k: None
        view.on_show()
        settle()
        check("無法讀取" in view.empty_label.cget("text"), "unreadable", view.empty_label.cget("text"))
        check(len(view.table.get_children()) == 0, "unreadable_rows", "讀取失敗仍顯示舊內容")
        history.search = real_search
        view.on_show()
        settle()
        answer[0] = True
        view.clear_button.invoke()
        settle()
        check(controller.total == 0 and view.empty_label.winfo_ismapped(), "clear_yes", f"{controller.total}")
        check(sorted(p.name for p in downloads.iterdir()) == files, "files", "音樂檔被動到了")
    finally:
        view.ask_yes_no, view.on_download_again = original_ask, original_again
        history.clear()
        view.search_entry.delete(0, "end")
        controller.text, controller.status = "", ""
        view.on_show()
        settle()
        app.show_page("parse")
        _pump_events(app.root, 0.2)
    return checks, failures


def check_duplicate_prompt(app: Any, key: str) -> Tuple[int, List[Tuple[str, str, str, str]]]:
    """The prompt on the parse page: layout, all three answers, together with the clipboard banner."""
    checks = 0
    failures: List[Tuple[str, str, str, str]] = []

    def check(condition: bool, what: str, why: str) -> None:
        nonlocal checks
        checks += 1
        if not condition:
            failures.append((key, "duplicates", what, why))

    view, controller, dm = app.parse_view, app.workbench_controller, app.download_manager
    real_find = dm.find_duplicates
    added: List[Any] = []
    real_add = dm.add_entries
    dm.add_entries = lambda entries, **k: (added.append([e["url"] for e in entries]), [1] * len(entries))[1]
    reason = {"n": 1}
    dm.find_duplicates = lambda urls, f=None: {i: "曾下載過，無法確認檔案是否還在" for i in range(reason["n"])}
    entries = [{"url": f"https://www.youtube.com/watch?v=dupe{i:07d}", "title": f"t{i}"} for i in range(3)]
    app.show_page("parse")
    try:
        for choice, button, expected in (
            ("skip", view.dup_skip_btn, 2), ("all", view.dup_all_btn, 3), ("cancel", view.dup_cancel_btn, 0),
        ):
            del added[:]
            view._show_clipboard_banner("https://www.youtube.com/watch?v=clipboard00") if choice == "all" else None
            controller.request_entries(entries)
            _pump_events(app.root, 0.6)
            check(bool(view.duplicate_banner.winfo_ismapped()) and added == [], f"{choice}_shown", f"提示沒有顯示或已加入 {added}")
            label = view.dup_label
            check(label.cget("text") != "" and label._label.winfo_reqwidth() <= label.winfo_width() + 2, f"{choice}_text", label.cget("text"))
            for b in (view.dup_skip_btn, view.dup_all_btn, view.dup_cancel_btn):
                right = b.winfo_rootx() + b.winfo_width()
                check(bool(b.winfo_ismapped()) and right <= app.root.winfo_rootx() + app.root.winfo_width(), f"{choice}_button", b.cget("text"))
                check(b.winfo_reqwidth() <= b.winfo_width() + 2, f"{choice}_button_text", b.cget("text"))
            bottom = view.submit_button.winfo_rooty() + view.submit_button.winfo_height()
            check(bottom <= app.root.winfo_rooty() + app.root.winfo_height(), f"{choice}_submit", "主要按鈕被推出視窗")
            if choice == "all":
                check(bool(view.clipboard_banner.winfo_ismapped()), "both", "剪貼簿提示不見了")
                view.clipboard_banner.grid_forget()
            button.invoke()
            _pump_events(app.root, 0.3)
            check(not view.duplicate_banner.winfo_ismapped(), f"{choice}_hidden", "回答後提示還在")
            check([len(a) for a in added] == ([expected] if expected else []), f"{choice}_added", f"{added}")
        reason["n"] = 3
        controller.request_entries(entries)
        _pump_events(app.root, 0.5)
        check(view.dup_skip_btn.cget("text") == "不加入", "all_duplicates", view.dup_skip_btn.cget("text"))
        view.dup_skip_btn.invoke()
        reason["n"] = 0
        del added[:]
        controller.request_entries(entries)
        _pump_events(app.root, 0.5)
        check(len(added) == 1 and not view.duplicate_banner.winfo_ismapped(), "none", "沒有重複時應直接加入")
        check("已加入 3 首" in view.feedback_label.cget("text"), "feedback", view.feedback_label.cget("text"))

        # Two questions in a row: a double click answers only the first one
        reason["n"] = 1
        del added[:]
        controller.request_entries(entries)
        controller.request_entries(entries[:2])
        _pump_events(app.root, 0.6)
        view.dup_all_btn.invoke()
        view.dup_all_btn.invoke()
        check([len(a) for a in added] == [3] and controller.duplicate_prompt is not None, "double_click", f"{added}")
        # Closing now would lose those songs
        import tkinter.messagebox as mb

        asked: List[str] = []
        real_ask = mb.askyesno
        mb.askyesno = lambda title, *a, **k: (asked.append(title), False)[1]
        try:
            app.on_closing()
        finally:
            mb.askyesno = real_ask
        check(asked == ["還有歌曲沒有加入"] and bool(app.root.winfo_exists()), "closing", f"{asked}")
        _pump_events(app.root, 0.8)
        view.dup_cancel_btn.invoke()
        check(controller.duplicate_prompt is None and len(added) == 1, "second_answer", f"{added}")

        # The main button: the text says what is going on until the check has ended
        reason["n"] = 0
        del added[:]
        go_on = threading.Event()
        dm.find_duplicates = lambda urls, f=None: (go_on.wait(10), {})[1]
        controller._candidates, controller._phase = list(entries), "results"
        controller._selected.update((0, 2))
        view._sync_view_state()
        _pump_events(app.root, 0.2)
        view.submit_button.invoke()
        _pump_events(app.root, 0.4)
        check("正在檢查" in view.feedback_label.cget("text") and added == [], "checking", view.feedback_label.cget("text"))
        go_on.set()
        _pump_events(app.root, 0.5)
        check(added == [[entries[0]["url"], entries[2]["url"]]], "submit", f"{added}")
        check("已加入 2 首" in view.feedback_label.cget("text"), "submit_text", view.feedback_label.cget("text"))
        controller._candidates, controller._phase = [], "idle"
        controller.clear_selection()
        view._sync_view_state()
    finally:
        dm.find_duplicates, dm.add_entries = real_find, real_add
        view._show_feedback("")
        _pump_events(app.root, 0.2)
    return checks, failures


def check_normalize_table(app: Any, key: str, expect_analyzed: bool = False) -> List[Tuple[str, str, str, str]]:
    from ytdlp_gui.gui.components.normalize_view import COLUMNS

    return check_table(
        app, key, "normalize", app.normalize_view, COLUMNS, "Normalize.Treeview",
        ("normal", "muted", "success", "warning", "danger"), expect_analyzed,
    )


def check_table(
    app: Any, key: str, page: str, view: Any, COLUMNS: Any, style_name: str, tags: Tuple[str, ...],
    expect_analyzed: bool = False,
) -> List[Tuple[str, str, str, str]]:
    """Every cell must fit its column, the columns must fit the table, colors must be legal pairs."""
    from tkinter import ttk

    from ytdlp_gui.gui.theme import COLORS, TEXT_PAIRS

    failures = []
    table = view.table
    style = ttk.Style(table)
    cell_font = style.lookup(style_name, "font")
    heading_font = style.lookup(f"{style_name}.Heading", "font")

    def measure(text: str, desc: Any) -> int:
        return int(table.tk.call("font", "measure", desc, "-displayof", table._w, text))

    total = sum(table.column(c[0], "width") for c in COLUMNS)
    if total > table.winfo_width() + 2:
        failures.append((key, page, "table", f"欄寬總和 {total} 超過表格寬度 {table.winfo_width()}"))
    for name, title, _, _ in COLUMNS:
        width = table.column(name, "width")
        need = measure(title, heading_font)
        if need + 4 > width:
            failures.append((key, page, name, f"欄標題放不下: 需求 {need}px > 欄寬 {width}px"))
        for iid in table.get_children():
            text = str(table.set(iid, name))
            need = measure(text, cell_font)
            if need + 8 > width:
                failures.append((key, page, name, f"儲存格放不下: 需求 {need}px > 欄寬 {width}px ('{text}')"))

    scaling = view._scaling()
    for label, desc in (("cell", cell_font), ("heading", heading_font)):
        # The description carries the size in pixels ("font actual" would answer in points)
        sizes = [int(part) for part in table.tk.splitlist(desc) if str(part).lstrip("-").isdigit()]
        ok, reason = check_font_size_rule(round(abs(sizes[0]) / scaling)) if sizes else (False, f"讀不到字級: {desc}")
        if not ok:
            failures.append((key, page, f"{label}_font", reason))
    row_height = int(style.lookup(style_name, "rowheight")) / scaling
    if row_height < 37:
        failures.append((key, page, "row_height", f"列高 {row_height:.1f} 小於 38"))

    names = {value.lower(): name for name, value in COLORS.items()}
    pairs = [
        (str(table.tag_configure(tag, "foreground")), str(table.tag_configure(tag, "background")), tag)
        for tag in tags
    ]
    for name_ in (style_name, f"{style_name}.Heading"):
        pairs.append(
            (style.lookup(name_, "foreground"), style.lookup(name_, "background"), name_)
        )
    for state_fg, state_bg in [
        (
            style.lookup(style_name, "foreground", ["selected"]),
            style.lookup(style_name, "background", ["selected"]),
        )
    ]:
        pairs.append((state_fg, state_bg, "selected"))
    legal = {(COLORS[a].lower(), COLORS[b].lower()) for a, b in TEXT_PAIRS}
    for fg, bg, where in pairs:
        if (str(fg).lower(), str(bg).lower()) not in legal:
            failures.append(
                (key, page, where, f"配色不在 TEXT_PAIRS: {names.get(str(fg).lower(), fg)} / {names.get(str(bg).lower(), bg)}")
            )

    if expect_analyzed:
        shown = {str(table.set(i, "name")): i for i in table.get_children()}
        if not any(n.endswith("…") for n in shown):
            failures.append((key, page, "long_name", "超長歌名沒有以省略號截斷"))
        if not any(str(table.set(i, "status")).endswith("…") for i in table.get_children()):
            failures.append((key, page, "long_status", "超長錯誤訊息沒有以省略號截斷"))
    return failures


def check_behavior_normalize(app: Any, downloads: Path, tmp_path: Path) -> List[Tuple[str, str, str, str]]:
    """M13: analyze, confirm, adjust, undo, stop, folder change; all with fake core functions."""
    from dataclasses import replace

    from ytdlp_gui.core import volume_normalizer

    failures: List[Tuple[str, str, str, str]] = []
    controller, view = app.normalize_controller, app.normalize_view
    calls: Dict[str, List[Any]] = {"apply": [], "undo": [], "ask": []}
    answer = {"value": False}

    def fail(name: str, reason: str) -> None:
        failures.append(("行為檢查", "normalize", name, reason))

    def fake_apply(analysis: Any, units: int, cancel_event: Any = None) -> Any:
        calls["apply"].append((analysis.path.name, units))
        return replace(
            analysis,
            volume_db=analysis.volume_db + units * analysis.unit_db,
            peak_db=analysis.peak_db + units * analysis.unit_db,
            undo_units=analysis.undo_units - units,
        )

    def fake_undo(analysis: Any, cancel_event: Any = None) -> Any:
        calls["undo"].append(analysis.path.name)
        return replace(
            analysis, volume_db=analysis.volume_db + analysis.undo_units * analysis.unit_db, undo_units=0
        )

    def fake_ask(title: str, message: str) -> bool:
        calls["ask"].append((title, message))
        return answer["value"]

    for name in ("_apply", "_undo", "_analyze"):
        assert hasattr(controller, name), f"normalize_controller missing '{name}'"
    for name in ("ask_yes_no", "ask_directory"):
        assert hasattr(view, name), f"normalize_view missing '{name}'"
    controller._apply, controller._undo = fake_apply, fake_undo
    view.ask_yes_no = fake_ask
    view.ask_directory = lambda **kw: ""

    app.show_page("normalize")
    if not _wait_normalize_idle(app) or len(controller.rows) != 4:
        fail("scan", f"預期 4 首，實際 {len(controller.rows)}")
        return failures

    # 1. Adjusting without a result yet: "no" in the dialog must not start anything
    view.apply_button.invoke()
    _pump_events(app.root, 0.3)
    if len(calls["ask"]) != 1 or controller.operation or calls["apply"]:
        fail("confirm_no", f"按「否」之後仍有動作: {calls}, operation={controller.operation}")
    if not calls["ask"] or "加入信任的程式" not in calls["ask"][-1][1]:
        fail("confirm_antivirus", f"確認訊息沒有防毒提示: {calls['ask']}")

    # 2. Analyze through the real button
    view.analyze_button.invoke()
    if not _wait_normalize_idle(app):
        fail("analyze", "分析沒有結束")
    statuses = {str(view.table.set(i, "format")): str(view.table.set(i, "status")) for i in view.table.get_children()}
    if statuses.get("M4A") != volume_normalizer.MSG_M4A:
        fail("analyze_m4a", f"M4A 狀態為 '{statuses.get('M4A')}'")
    failures.extend(check_normalize_table(app, "行為檢查", expect_analyzed=True))

    # 3. Clipping prevention: 80 dB with a -2 dB peak may only rise by one step
    view._on_apply()
    answer["value"] = True
    if "2 首" not in calls["ask"][-1][1]:
        fail("confirm_count", f"確認訊息沒有正確首數: {calls['ask'][-1]}")
    view.apply_button.invoke()
    if not _wait_normalize_idle(app):
        fail("apply", "標準化沒有結束")
    units = dict(calls["apply"])
    if units.get("test_track_1.mp3") != -6 or units.get(f"{LONG_TRACK_NAME}.mp3") != 1 or len(units) != 2:
        fail("apply_units", f"調整量不符: {units}")
    if "已標準化 2 首" not in str(view.footer_label.cget("text")):
        fail("apply_message", f"完成訊息為 '{view.footer_label.cget('text')}'")

    # 4. Undo restores only adjusted songs
    view.undo_button.invoke()
    if not _wait_normalize_idle(app):
        fail("undo", "還原沒有結束")
    if sorted(calls["undo"]) != sorted(units):
        fail("undo_files", f"還原對象不符: {calls['undo']}")

    if not calls["ask"] or "還原" not in calls["ask"][-1][0] or "加入信任的程式" not in calls["ask"][-1][1]:
        fail("undo_antivirus", f"還原的確認訊息沒有防毒提示: {calls['ask']}")

    # 5. Stop: a slow analysis must stop, the window must stay responsive, buttons must come back
    gate = threading.Event()
    real_analyze = controller._analyze

    def slow_analyze(path: Any, cancel_event: Any = None) -> Any:
        while not cancel_event.is_set() and not gate.is_set():
            time.sleep(0.02)
        from ytdlp_gui.core.process_tracker import ProcessCancelled

        raise ProcessCancelled("stopped")

    controller._analyze = slow_analyze
    view.analyze_button.invoke()
    if not _wait_normalize(app, lambda: any(r.state == "working" for r in controller.rows)):
        fail("stop_premise", "慢速分析沒有開始")
    for name in ("choose_button", "analyze_button", "apply_button", "undo_button", "target_up"):
        if getattr(view, name).cget("state") != "disabled":
            fail("stop_disabled", f"作業進行中 {name} 沒有停用")
    if view.stop_button.cget("state") != "normal":
        fail("stop_enabled", "作業進行中「停止」無法按")
    view.stop_button.invoke()
    if not _wait_normalize_idle(app):
        fail("stop", "按停止後作業沒有結束")
        gate.set()
    if any(r.state == "working" for r in controller.rows):
        fail("stop_rows", "停止後仍有列顯示處理中")
    if not str(view.footer_label.cget("text")).startswith("已停止"):
        fail("stop_message", f"停止訊息為 '{view.footer_label.cget('text')}'")
    controller._analyze = real_analyze

    # 6. Folder change: many songs, then an empty folder, then back to the download folder
    many = tmp_path / "normalize_many"
    many.mkdir()
    for i in range(400):
        (many / f"song_{i:03d}.mp3").write_bytes(b"X")
    view.ask_directory = lambda **kw: str(many)
    view.choose_button.invoke()
    if not _wait_normalize(app, lambda: len(view.table.get_children()) == 400):
        fail("many", f"表格列數 {len(view.table.get_children())}，預期 400")
    failures.extend(check_normalize_table(app, "行為檢查(400 首)"))
    empty = tmp_path / "normalize_empty"
    empty.mkdir()
    view.ask_directory = lambda **kw: str(empty)
    view.choose_button.invoke()
    if not _wait_normalize(app, lambda: not view.table.get_children() and bool(view.status_label.winfo_manager())):
        fail("empty", "空資料夾沒有顯示說明或仍有舊列")
    if view.apply_button.cget("state") != "disabled":
        fail("empty_disabled", "空資料夾時「標準化」沒有停用")
    view.default_button.invoke()
    if not _wait_normalize(app, lambda: len(view.table.get_children()) == 4):
        fail("default_folder", "沒有回到下載資料夾")
    if str(controller.current_folder()) != str(downloads):
        fail("default_folder", f"目前資料夾為 {controller.current_folder()}")

    # 7. Target buttons
    before = controller.target_db
    view.target_up.invoke()
    if controller.target_db != before + 1 or str(view.target_label.cget("text")) != f"{before + 1:g} dB":
        fail("target", f"目標音量沒有增加: {controller.target_db}")
    view.target_down.invoke()
    return failures


def check_behavior_settings_preferences(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 1: Preference changes update settings_manager and parse view reflects new format and cover."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    # 1. Concurrent downloads: set to 2
    app.settings_view.concurrent_btn_2.invoke()
    _pump_events(app.root, 0.2)
    if app.settings_manager.get("max_concurrent_downloads") != 2:
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_concurrent",
                f"max_concurrent_downloads 為 {app.settings_manager.get('max_concurrent_downloads')}，預期 2",
            )
        )
    if app.download_manager.max_concurrent_downloads != 2:
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_concurrent",
                f"download_manager.max_concurrent_downloads 為 {app.download_manager.max_concurrent_downloads}，預期 2",
            )
        )

    # 2. Default format: set to "M4A"
    app.settings_view.format_btn_m4a.invoke()
    _pump_events(app.root, 0.2)
    if app.settings_manager.get("default_audio_format") != "m4a":
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_format",
                f"default_audio_format 為 {app.settings_manager.get('default_audio_format')}，預期 m4a",
            )
        )

    # 3. Embed cover: toggle value
    orig_embed = app.settings_controller.get_embed_cover()
    target_embed = not orig_embed
    sw = app.settings_view.cover_switch
    if target_embed:
        sw.select()
    else:
        sw.deselect()
    app.settings_view._on_cover_switch_toggled()
    _pump_events(app.root, 0.2)
    if app.settings_controller.get_embed_cover() != target_embed:
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_embed_cover",
                f"embed_cover 為 {app.settings_controller.get_embed_cover()}，預期 {target_embed}",
            )
        )

    # 4. Switch to parse page and verify sync
    app.show_page("parse")
    _pump_events(app.root, 0.3)
    cur_fmt = app.parse_view.get_format_key()
    if cur_fmt != "m4a":
        failures.append(
            (
                "行為檢查",
                "parse",
                "preferences_sync_format",
                f"解析頁格式為 '{cur_fmt}'，預期 m4a",
            )
        )
    parse_sw = app.parse_view.cover_switch
    cur_sw = bool(parse_sw.get())
    if cur_sw != target_embed:
        failures.append(
            (
                "行為檢查",
                "parse",
                "preferences_sync_cover",
                f"解析頁封面開關為 {cur_sw}，預期 {target_embed}",
            )
        )

    # 5. Item 16:
    # (a) 解析頁點另一個格式後 default_audio_format 不變
    app.parse_view._on_format_selected("opus")
    if app.settings_manager.get("default_audio_format") != "m4a":
        failures.append(
            (
                "行為檢查",
                "parse",
                "preferences_parse_format_no_change_default",
                f"解析頁改格式後 default_audio_format 變為 '{app.settings_manager.get('default_audio_format')}'，預期維持 m4a",
            )
        )

    # (b) 切去設定頁再切回解析頁，解析頁仍是剛選的格式 (opus)
    app.show_page("settings")
    _pump_events(app.root, 0.2)
    app.show_page("parse")
    _pump_events(app.root, 0.2)
    if app.parse_view.get_format_key() != "opus":
        failures.append(
            (
                "行為檢查",
                "parse",
                "preferences_parse_format_retained",
                f"切回解析頁後格式為 '{app.parse_view.get_format_key()}'，預期仍為 opus",
            )
        )

    # (c) 在設定頁改預設格式後切回解析頁，解析頁套用新預設 (mp3_320)
    app.show_page("settings")
    _pump_events(app.root, 0.2)
    app.settings_view.format_btn_mp3.invoke()
    _pump_events(app.root, 0.2)
    app.show_page("parse")
    _pump_events(app.root, 0.2)
    if app.parse_view.get_format_key() != "mp3_320":
        failures.append(
            (
                "行為檢查",
                "parse",
                "preferences_parse_format_adopts_new_default",
                f"設定頁改預設後切回解析頁格式為 '{app.parse_view.get_format_key()}'，預期套用新預設 mp3_320",
            )
        )

    # (d) 封面開關維持雙向檢查：在解析頁切換封面開關，設定頁反映
    rev_cover = not bool(app.parse_view.cover_switch.get())
    if rev_cover:
        app.parse_view.cover_switch.select()
    else:
        app.parse_view.cover_switch.deselect()
    app.parse_view._on_cover_switch_toggled()

    app.show_page("settings")
    _pump_events(app.root, 0.2)
    if app.settings_controller.get_embed_cover() != rev_cover:
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_cover_reverse_sync",
                f"解析頁改封面後設定頁 controller 為 {app.settings_controller.get_embed_cover()}，預期 {rev_cover}",
            )
        )
    if bool(app.settings_view.cover_switch.get()) != rev_cover:
        failures.append(
            (
                "行為檢查",
                "settings",
                "preferences_cover_reverse_sync_view",
                f"解析頁改封面後設定頁 switch 為 {bool(app.settings_view.cover_switch.get())}，預期 {rev_cover}",
            )
        )

    return failures


def check_behavior_settings_update(
    app: Any, fake_root: Path
) -> List[Tuple[str, str, str, str]]:
    """Behavior 2: Update check & apply: confirmation, cancel, apply flow, failure retry, and source mode."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    orig_uc = app.settings_controller.update_checker
    fake_uc = FakeUpdateChecker(frozen=True)
    app.settings_controller.update_checker = fake_uc

    exit_calls: List[Any] = []
    app.settings_view.on_exit_for_update = lambda: exit_calls.append(True)

    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
    dummy_item = DownloadItem(
        id="update_check_dummy_0001",
        status=DownloadStatus.DOWNLOADING,
        title="Active Downloading Item",
        url="https://youtube.com/watch?v=upd001",
    )
    with app.download_manager.queue_lock:
        app.download_manager.download_queue.append(dummy_item)

    try:
        new_info = {
            "available": True,
            "latest_version": "9.9.9",
            "release_url": fake_uc.releases_page_url,
            "assets": [{"name": "EasyMusicDL.zip", "browser_download_url": "https://example.com/dl.zip"}],
        }
        app.settings_controller.set_update_info(new_info)
        _pump_events(app.root, 0.3)

        confirm_msgs: List[str] = []
        app.settings_view.ask_yes_no = lambda title, msg: (
            confirm_msgs.append(msg),
            False,
        )[1]

        app.settings_view.apply_app_update_btn.invoke()
        _pump_events(app.root, 0.3)

        if not confirm_msgs:
            failures.append(("行為檢查", "settings", "update_confirm", "未跳出確認訊息框"))
        else:
            msg = confirm_msgs[-1]
            if "9.9.9" not in msg:
                failures.append(
                    ("行為檢查", "settings", "update_confirm_version", f"確認訊息未含目標版本: '{msg}'")
                )
            if "1 首" not in msg or "更新時將會先中止下載" not in msg:
                failures.append(
                    ("行為檢查", "settings", "update_confirm_active", f"確認訊息未含下載中數量(1 首)或中止提示(更新時將會先中止下載): '{msg}'")
                )

        if len(fake_uc.download_calls) != 0:
            failures.append(
                ("行為檢查", "settings", "update_reject_download", f"使用者拒絕但仍呼叫了 download_update ({len(fake_uc.download_calls)} 次)")
            )

        app.settings_view.ask_yes_no = lambda title, msg: True
        app.settings_view.apply_app_update_btn.invoke()

        start_t = time.time()
        while time.time() - start_t < 2.5:
            _pump_events(app.root, 0.05)
            if len(fake_uc.apply_calls) > 0 and len(exit_calls) > 0:
                break

        if len(fake_uc.download_calls) != 1:
            failures.append(
                ("行為檢查", "settings", "update_accept_download", f"download_update 被呼叫 {len(fake_uc.download_calls)} 次，預期 1 次")
            )
        if len(fake_uc.apply_calls) != 1:
            failures.append(
                ("行為檢查", "settings", "update_accept_apply", f"apply_update 被呼叫 {len(fake_uc.apply_calls)} 次，預期 1 次")
            )
        if len(exit_calls) != 1:
            failures.append(
                ("行為檢查", "settings", "update_accept_exit", f"on_exit_for_update 被呼叫 {len(exit_calls)} 次，預期 1 次")
            )

        # 模擬更新套用成功後的退出：真實程式此時已結束，工具中需手動重設 _updating，避免阻擋後續情境
        app.settings_controller._updating = False

        # Download failure
        fake_uc.download_result = {"ok": False, "error": "假下載失敗訊息"}
        app.settings_controller.set_update_info(new_info)
        _pump_events(app.root, 0.2)

        app.settings_view.apply_app_update_btn.invoke()
        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if not app.settings_controller.is_updating:
                break

        _pump_events(app.root, 0.2)
        err_txt = app.settings_view.update_msg_lbl.cget("text")
        if "假下載失敗訊息" not in err_txt:
            failures.append(
                ("行為檢查", "settings", "update_fail_msg", f"下載失敗訊息為 '{err_txt}'，預期包含 '假下載失敗訊息'")
            )
        btn_txt = app.settings_view.apply_app_update_btn.cget("text")
        if "重試" not in btn_txt and "下載並更新" not in btn_txt:
            failures.append(
                ("行為檢查", "settings", "update_fail_retry", f"下載失敗後按鈕文字為 '{btn_txt}'，預期可重試")
            )

        # Source mode
        fake_uc.frozen_val = False
        open_url_calls: List[str] = []
        app.settings_view.open_url = lambda url: open_url_calls.append(url)
        app.settings_controller.set_update_info(new_info)
        _pump_events(app.root, 0.2)

        app.settings_view.apply_app_update_btn.invoke()
        _pump_events(app.root, 0.2)

        if not open_url_calls or open_url_calls[-1] != new_info["release_url"]:
            failures.append(
                ("行為檢查", "settings", "update_source_open_url", f"原始碼模式未開啟發佈頁面: {open_url_calls}")
            )

    finally:
        app.settings_controller.update_checker = orig_uc
        with app.download_manager.queue_lock:
            if dummy_item in app.download_manager.download_queue:
                app.download_manager.download_queue.remove(dummy_item)

    return failures


def check_behavior_settings_repair_order(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 3: Engine repair: prompt when busy; rejection skips pause; acceptance executes order correctly."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    from ytdlp_gui.core.download_manager import DownloadItem, DownloadStatus
    busy_item = DownloadItem(
        id="repair_order_dummy_0001",
        status=DownloadStatus.DOWNLOADING,
        title="Busy Repair Item",
        url="https://youtube.com/watch?v=rep001",
    )
    with app.download_manager.queue_lock:
        app.download_manager.download_queue.append(busy_item)

    busy_cnt, _ = app.settings_controller.busy_summary()
    if busy_cnt == 0:
        failures.append(("行為檢查", "settings", "repair_busy_premise", "前提失敗: busy_summary 下載數為 0"))

    call_order: List[str] = []
    ask_msgs: List[str] = []
    app.settings_view.ask_yes_no = lambda title, msg: (
        ask_msgs.append(msg),
        False,
    )[1]

    orig_pause = app.download_manager.pause_for_maintenance
    orig_resume = app.download_manager.resume_after_maintenance
    orig_blocked = app.workbench_controller.set_blocked
    orig_bootstrap = app.settings_controller._bootstrap

    app.download_manager.pause_for_maintenance = lambda: (
        call_order.append("paused"),
        orig_pause(),
    )[1]
    app.download_manager.resume_after_maintenance = lambda: (
        call_order.append("resumed"),
        orig_resume(),
    )[1]
    app.workbench_controller.set_blocked = lambda reason: (
        call_order.append("blocked" if reason is not None else "unblocked"),
        orig_blocked(reason),
    )[1]

    def _mock_bootstrap(progress_callback=None, force_update=True, downloads_dir=None):
        call_order.append("bootstrap")
        from ytdlp_gui.core.binary_manager import BootstrapReport
        return BootstrapReport(ok=True, error_message="")

    app.settings_controller._bootstrap = _mock_bootstrap

    try:
        app.settings_view.repair_btn.invoke()
        _pump_events(app.root, 0.3)

        if not ask_msgs:
            failures.append(("行為檢查", "settings", "repair_busy_ask", "忙碌時按修復未彈出確認對話框"))
        else:
            if "暫停" not in ask_msgs[-1]:
                failures.append(
                    ("行為檢查", "settings", "repair_busy_ask_msg", f"確認對話框未提及暫停: '{ask_msgs[-1]}'")
                )

        if "paused" in call_order or "bootstrap" in call_order:
            failures.append(
                ("行為檢查", "settings", "repair_reject_pause", f"拒絕修復但仍執行了暫停或修復: {call_order}")
            )

        call_order.clear()
        app.settings_view.ask_yes_no = lambda title, msg: True

        app.settings_view.repair_btn.invoke()

        start_t = time.time()
        while time.time() - start_t < 3.0:
            _pump_events(app.root, 0.05)
            if app.settings_controller.repair_state != "repairing" and "unblocked" in call_order:
                break

        _pump_events(app.root, 0.2)

        if "bootstrap" not in call_order:
            failures.append(("行為檢查", "settings", "repair_order", f"bootstrap 未被呼叫: {call_order}"))
        else:
            b_idx = call_order.index("bootstrap")
            blocked_indices = [i for i, x in enumerate(call_order) if x == "blocked"]
            paused_indices = [i for i, x in enumerate(call_order) if x == "paused"]
            resumed_indices = [i for i, x in enumerate(call_order) if x == "resumed"]
            unblocked_indices = [i for i, x in enumerate(call_order) if x == "unblocked"]

            if not blocked_indices or blocked_indices[0] > b_idx:
                failures.append(
                    ("行為檢查", "settings", "repair_order_blocked", f"封鎖解析未在 bootstrap 之前呼叫: {call_order}")
                )
            if not paused_indices or paused_indices[0] > b_idx:
                failures.append(
                    ("行為檢查", "settings", "repair_order_paused", f"暫停下載未在 bootstrap 之前呼叫: {call_order}")
                )
            if not resumed_indices or resumed_indices[-1] < b_idx:
                failures.append(
                    ("行為檢查", "settings", "repair_order_resumed", f"恢復下載未在 bootstrap 之後呼叫: {call_order}")
                )
            if not unblocked_indices or unblocked_indices[-1] < b_idx:
                failures.append(
                    ("行為檢查", "settings", "repair_order_unblocked", f"解除封鎖未在 bootstrap 之後呼叫: {call_order}")
                )

    finally:
        app.download_manager.pause_for_maintenance = orig_pause
        app.download_manager.resume_after_maintenance = orig_resume
        app.workbench_controller.set_blocked = orig_blocked
        app.settings_controller._bootstrap = orig_bootstrap
        with app.download_manager.queue_lock:
            if busy_item in app.download_manager.download_queue:
                app.download_manager.download_queue.remove(busy_item)

    return failures


def check_behavior_settings_save_folder(
    app: Any, tmp_path: Path, fake_downloads: Path
) -> List[Tuple[str, str, str, str]]:
    """Behavior 4: Save folder change: unwritable keeps setting with error; writable updates setting and invokes callback."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    orig_dir = app.settings_manager.get("output_directory")

    unwritable_path = str(tmp_path / "unwritable_folder_test")
    app.settings_view.ask_directory = lambda **kwargs: unwritable_path

    orig_check = app.settings_controller._writable_check
    app.settings_controller._writable_check = lambda p: (
        False if "unwritable" in str(p) else orig_check(p)
    )

    app.settings_view.change_folder_btn.invoke()
    _pump_events(app.root, 0.2)

    cur_dir = app.settings_manager.get("output_directory")
    if cur_dir != orig_dir:
        failures.append(
            ("行為檢查", "settings", "folder_unwritable_setting", f"不可寫資料夾修改了原設定: {cur_dir} != {orig_dir}")
        )

    msg = app.settings_view.folder_msg_lbl.cget("text")
    if not msg or "沒有寫入權限" not in msg:
        failures.append(
            ("行為檢查", "settings", "folder_unwritable_msg", f"不可寫資料夾訊息為 '{msg}'，預期包含 '沒有寫入權限'")
        )

    writable_dir = tmp_path / "valid_new_downloads"
    writable_dir.mkdir(parents=True, exist_ok=True)
    writable_path = str(writable_dir)

    path_changed_calls: List[str] = []
    orig_on_path_changed = app.settings_view.on_path_changed
    app.settings_view.on_path_changed = lambda p: (
        path_changed_calls.append(p),
        orig_on_path_changed(p) if orig_on_path_changed else None,
    )

    app.settings_view.ask_directory = lambda **kwargs: writable_path
    app.settings_view.change_folder_btn.invoke()
    _pump_events(app.root, 0.3)

    cur_dir2 = app.settings_manager.get("output_directory")
    if cur_dir2 != writable_path:
        failures.append(
            ("行為檢查", "settings", "folder_writable_setting", f"可寫資料夾設定未更新: {cur_dir2} != {writable_path}")
        )

    if not path_changed_calls or path_changed_calls[-1] != writable_path:
        failures.append(
            ("行為檢查", "settings", "folder_writable_callback", f"on_path_changed 未被呼叫或路徑不符: {path_changed_calls}")
        )

    app.settings_manager.set("output_directory", str(fake_downloads))
    app.settings_view.on_path_changed = orig_on_path_changed
    app.settings_controller._writable_check = orig_check
    app.settings_view.on_show()
    _pump_events(app.root, 0.2)

    return failures


def check_behavior_settings_diagnostics(
    app: Any, shell_calls: Dict[str, List[Any]]
) -> List[Tuple[str, str, str, str]]:
    """Behavior 5: Diagnostics: fake clipboard receives text with Cookie; open logs calls open_folder."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    clipboard_texts: List[str] = []
    app.settings_view.write_clipboard = lambda txt: clipboard_texts.append(txt)

    app.settings_view.copy_diag_btn.invoke()

    start_t = time.time()
    while time.time() - start_t < 2.0:
        _pump_events(app.root, 0.05)
        if clipboard_texts:
            break

    if not clipboard_texts:
        failures.append(("行為檢查", "settings", "copy_report_clipboard", "點擊複製診斷紀錄後剪貼簿未收到文字"))
    else:
        text = clipboard_texts[-1]
        if "Cookie" not in text:
            failures.append(
                ("行為檢查", "settings", "copy_report_cookie", f"診斷紀錄文字未包含 'Cookie': '{text[:200]}'")
            )

    msg = app.settings_view.diag_msg_lbl.cget("text")
    if "已複製診斷紀錄至剪貼簿" not in msg:
        failures.append(
            ("行為檢查", "settings", "copy_report_msg", f"診斷卡訊息為 '{msg}'，預期包含 '已複製診斷紀錄至剪貼簿'")
        )

    shell_calls["open_folder"].clear()
    app.settings_view.open_logs_btn.invoke()
    _pump_events(app.root, 0.2)

    if not shell_calls["open_folder"]:
        failures.append(("行為檢查", "settings", "open_logs_action", "開啟紀錄資料夾按鈕未呼叫 open_folder"))

    return failures


def check_behavior_settings_delay_no_freeze(
    app: Any, fake_root: Path
) -> List[Tuple[str, str, str, str]]:
    """Behavior 6: 3-second delayed engine query does not block 100ms after timers."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    ticks: List[float] = []
    last_tick = [time.time()]
    running = [True]

    def _tick():
        now = time.time()
        ticks.append(now - last_tick[0])
        last_tick[0] = now
        if running[0]:
            try:
                app.root.after(100, _tick)
            except Exception:
                pass

    app.root.after(100, _tick)

    orig_status = app.settings_controller._engine_status
    delayed_called = [False]

    def _delayed_engine():
        delayed_called[0] = True
        time.sleep(3.0)
        return {
            "bin_dir": str(fake_root / "bin"),
            "ytdlp": "2024.03.10",
            "ffmpeg": "6.0",
            "deno": "1.40.0",
        }

    app.settings_controller._engine_status = _delayed_engine

    try:
        app.show_page("settings")
        _pump_events(app.root, 0.1)
        app.settings_controller.refresh_engine_status()

        if app.settings_controller.engine_status_state != "checking":
            failures.append(
                (
                    "行為檢查",
                    "settings",
                    "delay_checking_state",
                    f"進入量測迴圈前狀態為 '{app.settings_controller.engine_status_state}'，預期 checking",
                )
            )

        start_t = time.time()
        while time.time() - start_t < 3.8:
            _pump_events(app.root, 0.05)
            if app.settings_controller.engine_status_state != "checking":
                break

        running[0] = False

        if not delayed_called[0]:
            failures.append(
                ("行為檢查", "settings", "delay_engine_called", "假查詢函式並未被呼叫")
            )
        if app.settings_controller.engine_status_state != "ready":
            failures.append(
                (
                    "行為檢查",
                    "settings",
                    "delay_ready_state",
                    f"延遲查詢結束後狀態為 '{app.settings_controller.engine_status_state}'，預期 ready",
                )
            )

        if len(ticks) < 20:
            failures.append(
                ("行為檢查", "settings", "delay_ticks_count", f"查詢期間計時器執行次數 {len(ticks)} < 20")
            )
        intervals = ticks[1:]
        max_interval = max(intervals) if intervals else 0.0
        if max_interval > 0.5:
            failures.append(
                ("行為檢查", "settings", "delay_no_freeze", f"計時器最大間隔 {max_interval:.3f}s > 0.5s")
            )

    finally:
        running[0] = False
        app.settings_controller._engine_status = orig_status

    return failures


def check_behavior_settings_banner_navigation(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 7: Update banner '前往更新' navigates to settings view."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.show_page("parse")
    _pump_events(app.root, 0.2)

    app._on_manual_update_checked({"available": True, "latest_version": "9.9.9"})
    _pump_events(app.root, 0.3)

    if not app.update_banner.winfo_ismapped():
        failures.append(("行為檢查", "banner", "banner_mapped", "手動更新檢測後橫幅未顯示"))
        return failures

    app.action_btn.invoke()
    _pump_events(app.root, 0.4)

    if app.current_page != "settings":
        failures.append(
            ("行為檢查", "banner", "banner_navigation", f"點擊前往更新後頁面為 {app.current_page}，預期 settings")
        )

    if not app.settings_view.winfo_ismapped():
        failures.append(
            ("行為檢查", "banner", "banner_navigation_view", "點擊前往更新後 settings_view 未顯示")
        )

    app._dismiss_update_banner()
    _pump_events(app.root, 0.2)

    return failures


def check_behavior_settings_scrolling(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 8: Settings view scrollable height in 1020x660, moveto(1.0) and focus_update_card."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    app.root.geometry("1020x660")
    app.show_page("settings")
    _pump_events(app.root, 0.6)

    canvas = getattr(app.settings_view, "_parent_canvas", None)
    if canvas is None:
        failures.append(("行為檢查", "settings", "scroll_canvas", "settings_view 找不到 _parent_canvas"))
        return failures

    bbox = canvas.bbox("all")
    scroll_h = (bbox[3] - bbox[1]) if bbox else 0
    vis_h = canvas.winfo_height()

    # 1. 捲動範圍高度大於可視高度
    if scroll_h <= vis_h:
        failures.append(
            (
                "行為檢查",
                "settings",
                "scrollable_height",
                f"設定頁捲動範圍高度 {scroll_h} 未大於可視高度 {vis_h}",
            )
        )

    # 2. _parent_canvas.yview_moveto(1.0) 後 yview() 的起點大於 0、終點約為 1
    canvas.yview_moveto(1.0)
    _pump_events(app.root, 0.4)
    y_start, y_end = canvas.yview()
    if y_start <= 0:
        failures.append(
            (
                "行為檢查",
                "settings",
                "scroll_yview_start",
                f"yview 起點 {y_start} <= 0",
            )
        )
    if abs(y_end - 1.0) >= 0.05:
        failures.append(
            (
                "行為檢查",
                "settings",
                "scroll_yview_end",
                f"yview 終點 {y_end} 未接近 1.0",
            )
        )

    # 診斷卡完整落在可視範圍內
    diag_card = app.settings_view.diagnostics_card
    cy_top = diag_card.winfo_rooty() - canvas.winfo_rooty()
    cy_bottom = cy_top + diag_card.winfo_height()
    if cy_top < -2 or cy_bottom > vis_h + 4:
        failures.append(
            (
                "行為檢查",
                "settings",
                "diag_card_in_view",
                f"捲到底部後診斷卡未完整落在可視範圍內: top={cy_top}, bottom={cy_bottom}, vis_h={vis_h}",
            )
        )

    # 3. 「前往更新」後更新卡落在可視範圍內
    app.settings_view.focus_update_card()
    _pump_events(app.root, 0.4)
    update_card = app.settings_view.update_card
    uy_top = update_card.winfo_rooty() - canvas.winfo_rooty()
    uy_bottom = uy_top + update_card.winfo_height()
    if uy_top < -2 or uy_top >= vis_h:
        failures.append(
            (
                "行為檢查",
                "settings",
                "update_card_in_view",
                f"focus_update_card 後更新卡未落在可視範圍內: top={uy_top}, vis_h={vis_h}",
            )
        )

    return failures


def check_behavior_settings_manual_update_check(app: Any) -> List[Tuple[str, str, str, str]]:
    """Behavior 9: Manual update check button toggles update banner visibility via on_update_checked callback."""
    failures: List[Tuple[str, str, str, str]] = []
    if app.settings_controller.is_updating or app.settings_controller.repair_state == "repairing":
        failures.append(
            (
                "行為檢查",
                "settings",
                "premise_state",
                f"前提失敗: is_updating={app.settings_controller.is_updating}, repair_state={app.settings_controller.repair_state}",
            )
        )
        return failures

    # 檢查前斷言橫幅是收起的
    if app.update_banner.winfo_manager() != "":
        failures.append(
            (
                "行為檢查",
                "banner",
                "manual_check_banner_premise",
                f"檢查前前提失敗: 更新橫幅未收起 (winfo_manager={app.update_banner.winfo_manager()!r})",
            )
        )
        return failures

    app.show_page("settings")
    _pump_events(app.root, 0.2)

    orig_uc = app.settings_controller.update_checker
    fake_uc = FakeUpdateChecker(frozen=True)
    app.settings_controller.update_checker = fake_uc

    try:
        # 1. 假 UpdateChecker.check 回傳有新版 -> 更新橫幅出現
        fake_uc.check_result = {
            "available": True,
            "latest_version": "9.9.9",
            "release_url": fake_uc.releases_page_url,
            "assets": [{"name": "EasyMusicDL.zip", "browser_download_url": "https://example.com/dl.zip"}],
        }
        app.settings_view.check_app_update_btn.invoke()

        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if not app.settings_controller.is_checking_update:
                break

        _pump_events(app.root, 0.3)
        if app.update_banner.winfo_manager() == "":
            failures.append(
                (
                    "行為檢查",
                    "banner",
                    "manual_check_banner_show",
                    "手動檢查有新版時更新橫幅未出現",
                )
            )

        # 2. 再次檢查回傳沒有新版 -> 橫幅收起
        fake_uc.check_result = {
            "available": False,
            "latest_version": "1.0.0",
        }
        app.settings_view.check_app_update_btn.invoke()

        start_t = time.time()
        while time.time() - start_t < 2.0:
            _pump_events(app.root, 0.05)
            if not app.settings_controller.is_checking_update:
                break

        _pump_events(app.root, 0.3)
        if app.update_banner.winfo_manager() != "":
            failures.append(
                (
                    "行為檢查",
                    "banner",
                    "manual_check_banner_hide",
                    "手動檢查無新版時更新橫幅未收起",
                )
            )

    finally:
        app.settings_controller.update_checker = orig_uc
        app._dismiss_update_banner()
        _pump_events(app.root, 0.1)

    return failures


def run_smoke_tests(
    screenshots_dir: Optional[Path] = None,
    scale: Optional[float] = None,
) -> int:
    """Execute full offline smoke verification suite."""
    _start_watchdog(360)

    # 1. Ensure repo src is at front of sys.path before any ytdlp_gui imports
    repo_src = (Path(__file__).resolve().parents[1] / "src").resolve()
    repo_src_str = str(repo_src)
    if repo_src_str not in sys.path:
        sys.path.insert(0, repo_src_str)

    import ytdlp_gui
    ytdlp_gui_file = Path(ytdlp_gui.__file__).resolve()
    assert str(repo_src).lower() in str(ytdlp_gui_file).lower(), (
        f"ytdlp_gui.__file__ ({ytdlp_gui_file}) is not inside repo src ({repo_src})"
    )

    orig_cwd = os.getcwd()
    temp_dir_obj = tempfile.TemporaryDirectory()
    try:
        tmp_path = Path(temp_dir_obj.name).resolve()
        fake_root = (tmp_path / "app_root").resolve()
        fake_downloads = (tmp_path / "downloads").resolve()
        fake_data = fake_root / "data"

        fake_root.mkdir(parents=True, exist_ok=True)
        fake_downloads.mkdir(parents=True, exist_ok=True)
        fake_data.mkdir(parents=True, exist_ok=True)

        # Before subprocesses are forbidden below
        start_exit_result = check_start_and_exit(tmp_path)

        # 2. Isolate paths module
        fake_paths_file = fake_root / "src" / "ytdlp_gui" / "utils" / "paths.py"
        fake_paths_file.parent.mkdir(parents=True, exist_ok=True)
        fake_paths_file.touch()

        import ytdlp_gui.utils.paths as paths_mod
        paths_mod.__file__ = str(fake_paths_file)
        if hasattr(sys, "frozen"):
            delattr(sys, "frozen")

        downloads_getter = lambda: fake_downloads
        paths_mod.get_default_downloads_dir = downloads_getter

        import ytdlp_gui.core.settings_manager as sm_mod
        sm_mod.get_default_downloads_dir = downloads_getter

        import ytdlp_gui.utils.logger as logger_mod
        logger_mod.get_default_downloads_dir = downloads_getter

        import ytdlp_gui.core.binary_manager as bm_mod
        bm_mod.get_default_downloads_dir = downloads_getter

        os.chdir(tmp_path)

        # Assert path isolation
        app_root_dir = paths_mod.get_app_root().resolve()
        cur_downloads_dir = paths_mod.get_default_downloads_dir().resolve()
        assert str(tmp_path).lower() in str(app_root_dir).lower(), (
            f"app_root {app_root_dir} is not inside tmp_path {tmp_path}"
        )
        assert str(tmp_path).lower() in str(cur_downloads_dir).lower(), (
            f"downloads_dir {cur_downloads_dir} is not inside tmp_path {tmp_path}"
        )

        # 3. Mock external dependencies to forbid network/subprocesses
        forbidden_calls: List[Tuple[str, Any, Any]] = []
        subprocesses_started: List[Tuple[str, Any, Any]] = []

        def _make_forbidden_guard(name: str):
            def _guard(*args, **kwargs):
                call_info = (name, args, kwargs)
                forbidden_calls.append(call_info)
                raise RuntimeError(f"ui_smoke: Forbidden call detected: {name}")
            return _guard

        import tkinter.messagebox as mb
        mb.askyesno = _make_forbidden_guard("messagebox.askyesno")
        mb.showerror = _make_forbidden_guard("messagebox.showerror")
        mb.showinfo = _make_forbidden_guard("messagebox.showinfo")
        mb.showwarning = _make_forbidden_guard("messagebox.showwarning")

        import tkinter.filedialog as fd
        fd.askdirectory = _make_forbidden_guard("filedialog.askdirectory")

        import webbrowser
        webbrowser.open = _make_forbidden_guard("webbrowser.open")

        import tkinter as tk
        tk.Misc.clipboard_clear = _make_forbidden_guard("tkinter.Misc.clipboard_clear")
        tk.Misc.clipboard_append = _make_forbidden_guard("tkinter.Misc.clipboard_append")
        orig_clipboard_get = getattr(tk.Misc, "clipboard_get", None)
        tk.Misc.clipboard_get = lambda self: ""

        import socket
        socket_calls: List[Tuple[str, Any, Any]] = []

        def _make_socket_guard(name: str):
            def _guard(*args, **kwargs):
                call_info = (name, args, kwargs)
                socket_calls.append(call_info)
                raise RuntimeError(f"ui_smoke: Forbidden socket call detected: {name}")
            return _guard

        orig_socket_connect = socket.socket.connect
        orig_socket_connect_ex = socket.socket.connect_ex
        orig_create_connection = socket.create_connection
        orig_getaddrinfo = socket.getaddrinfo

        socket.socket.connect = _make_socket_guard("socket.connect")
        socket.socket.connect_ex = _make_socket_guard("socket.connect_ex")
        socket.create_connection = _make_socket_guard("socket.create_connection")
        socket.getaddrinfo = _make_socket_guard("socket.getaddrinfo")

        if hasattr(os, "startfile"):
            os.startfile = _make_forbidden_guard("os.startfile")

        import subprocess
        def _mock_subp_run(*args, **kwargs):
            subprocesses_started.append(("run", args, kwargs))
            raise RuntimeError(f"ui_smoke: Forbidden subprocess.run: {args}")

        def _mock_subp_popen(*args, **kwargs):
            subprocesses_started.append(("Popen", args, kwargs))
            raise RuntimeError(f"ui_smoke: Forbidden subprocess.Popen: {args}")

        subprocess.run = _mock_subp_run
        subprocess.Popen = _mock_subp_popen

        from ytdlp_gui.core import process_tracker
        def _mock_tracker_spawn(*args, **kwargs):
            subprocesses_started.append(("tracker.spawn", args, kwargs))
            raise RuntimeError(f"ui_smoke: Forbidden process_tracker.spawn: {args}")
        process_tracker.tracker.spawn = _mock_tracker_spawn

        from ytdlp_gui.core.update_checker import UpdateChecker
        UpdateChecker.check = lambda self, force=False: {"available": False}

        from ytdlp_gui.core import ytdlp_wrapper

        def _mock_forbidden(*args, **kwargs):
            raise RuntimeError("ui_smoke: ytdlp_wrapper operation forbidden")

        ytdlp_wrapper.download = _mock_forbidden
        ytdlp_wrapper.extract_info = _mock_forbidden
        ytdlp_wrapper.search_youtube = _mock_forbidden
        ytdlp_wrapper.extract_playlist_entries = _mock_forbidden

        from ytdlp_gui.core.binary_manager import BootstrapReport
        bm_mod.get_engine_status = lambda: {
            "bin_dir": str(fake_root / "bin"),
            "ytdlp": "2024.03.10",
            "ffmpeg": "6.0 (正常)",
            "deno": "1.40.0",
        }
        bm_mod.run_environment_bootstrap = (
            lambda progress_callback=None, force_update=True, downloads_dir=None: BootstrapReport(
                ok=True, ytdlp_ok=True, ffmpeg_ok=True, deno_ok=True
            )
        )

        from ytdlp_gui.core.download_manager import DownloadManager
        DownloadManager.start = lambda self: None
        DownloadManager._process_queue = lambda self: None
        worker_call_count = 0

        def _mock_download_worker(self, item):
            nonlocal worker_call_count
            worker_call_count += 1

        DownloadManager._download_worker = _mock_download_worker

        from ytdlp_gui.gui.thumbnail_loader import ThumbnailLoader

        def _mock_fetch_forbidden(*args, **kwargs):
            raise RuntimeError("ui_smoke: thumbnail fetch forbidden")

        ThumbnailLoader._default_fetch = staticmethod(_mock_fetch_forbidden)

        import ytdlp_gui.utils.shell_actions as s_actions

        shell_calls: Dict[str, List[Any]] = {
            "open_file": [],
            "reveal_file": [],
            "open_folder": [],
        }

        def _mock_open_file(p):
            shell_calls["open_file"].append(p)
            return (True, "")

        def _mock_reveal_file(p):
            shell_calls["reveal_file"].append(p)
            return (True, "")

        def _mock_open_folder(p):
            shell_calls["open_folder"].append(p)
            return (True, "")

        s_actions.open_file = _mock_open_file
        s_actions.reveal_file = _mock_reveal_file
        s_actions.open_folder = _mock_open_folder

        # 4. Create fake data
        (fake_downloads / f"{LONG_TRACK_NAME}.mp3").write_bytes(b"DUMMY_LONG")
        (fake_downloads / "test_track_1.mp3").write_bytes(b"DUMMY_1")
        (fake_downloads / "test_track_2.M4A").write_bytes(b"DUMMY_2")
        (fake_downloads / "test_track_3.OPUS").write_bytes(b"DUMMY_3")
        (fake_downloads / "notes.txt").write_bytes(b"NOT_AUDIO")
        temp_ezdl = fake_downloads / ".ezdl-0000000000000000"
        temp_ezdl.mkdir(parents=True, exist_ok=True)
        (temp_ezdl / "hidden.mp3").write_bytes(b"TEMP_AUDIO")

        t_base = 1700000000.0
        os.utime(fake_downloads / f"{LONG_TRACK_NAME}.mp3", (t_base + 40, t_base + 40))
        os.utime(fake_downloads / "test_track_1.mp3", (t_base + 30, t_base + 30))
        os.utime(fake_downloads / "test_track_2.M4A", (t_base + 20, t_base + 20))
        os.utime(fake_downloads / "test_track_3.OPUS", (t_base + 10, t_base + 10))

        long_output_path = str(fake_downloads / f"{LONG_TRACK_NAME}.mp3")
        queue_file = fake_data / "download_queue.json"
        fake_items = [
            {
                "id": "11111111222222223333333344444441",
                "url": "https://www.youtube.com/watch?v=smoke000001",
                "title": LONG_QUEUE_TITLE,
                "status": "pending",
                "output_path": str(fake_downloads / "smoke1.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "preparing",
                "progress": 0.0,
            },
            {
                "id": "22222222333333334444444455555552",
                "url": "https://www.youtube.com/watch?v=smoke000002",
                "title": f"Smoke Completed Track - {LONG_QUEUE_TITLE}",
                "status": "completed",
                "output_path": long_output_path,
                "saved_filepath": long_output_path,
                "format_info": {"format_id": "mp3_320"},
                "stage": "finished",
                "progress": 100.0,
                "status_note": LONG_STATUS_NOTE,
            },
            {
                "id": "33333333444444445555555566666663",
                "url": "https://www.youtube.com/watch?v=smoke000003",
                "title": f"Smoke Failed Track - {LONG_QUEUE_TITLE}",
                "status": "failed",
                "output_path": str(fake_downloads / "smoke3.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "failed",
                "progress": 0.0,
                "error_title": "下載失敗",
            },
        ]
        with open(queue_file, "w", encoding="utf-8") as f:
            json.dump(fake_items, f)

        fake_5_candidates = [
            {
                "id": f"smoke00000{i}",
                "title": f"Smoke Candidate Track {i}",
                "uploader": f"Smoke Artist {i}",
                "duration": 180 + i * 20,
                "duration_str": f"3:{20+i*20:02d}",
                "thumbnail": "",
                "url": f"https://www.youtube.com/watch?v=smoke00000{i}",
            }
            for i in range(1, 6)
        ]

        class FakeSmokeParsers:
            def search(self, query):
                return fake_5_candidates, ""

            def playlist(self, url):
                from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult

                return PlaylistResult(title="Smoke Playlist", entries=fake_5_candidates)

        # 5. Instantiate application
        import customtkinter as ctk
        from ytdlp_gui.gui.main_window import YTDLPGUIApp
        from ytdlp_gui.gui.window_geometry import compute_window_geometry, get_logical_work_area

        app = YTDLPGUIApp(
            bootstrap_report=BootstrapReport(
                ok=True,
                ytdlp_ok=True,
                ytdlp_version="2024.03.10",
                ffmpeg_ok=True,
                ffmpeg_version="6.0",
                ffprobe_ok=True,
                deno_ok=True,
                deno_version="deno 1.40.0",
            )
        )

        system_dpi_scaling = 1.0
        try:
            system_dpi_scaling = ctk.ScalingTracker.get_window_dpi_scaling(app.root) or 1.0
        except Exception:
            system_dpi_scaling = 1.0

        total_checks = 0
        failures: List[Tuple[str, str, str, str]] = []
        skipped: List[str] = []

        if scale is not None:
            target_scale = float(scale)
            factor = target_scale / (system_dpi_scaling or 1.0)
            print(f"模擬縮放，未更改系統設定（目標縮放: {target_scale}，系統實際縮放: {system_dpi_scaling}）")
            ctk.set_widget_scaling(factor)
            ctk.set_window_scaling(factor)
            app._apply_initial_geometry()
            _pump_events(app.root, 0.4)
        else:
            print(f"系統實際縮放: {system_dpi_scaling}")
            _pump_events(app.root, 0.4)

        # Initial window geometry & position verification within work area
        if platform.system() == "Windows":
            import ctypes
            from ctypes import wintypes

            class _SMOKE_RECT(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG),
                    ("top", wintypes.LONG),
                    ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG),
                ]

            user32 = ctypes.windll.user32
            work_rect = _SMOKE_RECT()
            # SPI_GETWORKAREA = 0x0030
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work_rect), 0):
                w_left = int(work_rect.left)
                w_top = int(work_rect.top)
                w_right = int(work_rect.right)
                w_bottom = int(work_rect.bottom)
                work_w = w_right - w_left
                work_h = w_bottom - w_top

                cur_win_scaling = 1.0
                try:
                    cur_win_scaling = ctk.ScalingTracker.get_window_scaling(app.root) or 1.0
                except Exception:
                    cur_win_scaling = 1.0

                min_w_phys = round(1020 * cur_win_scaling)
                min_h_phys = round(660 * cur_win_scaling)

                if work_w < min_w_phys or work_h < min_h_phys:
                    reason = (
                        f"工作區 ({work_w}x{work_h}) 小於視窗最小尺寸 "
                        f"({min_w_phys}x{min_h_phys})，略過起始視窗位置檢查"
                    )
                    skipped.append(reason)
                    print(f"[SKIPPED] {reason}")
                else:
                    total_checks += 1
                    hwnd = app.root.winfo_id()
                    top_hwnd = user32.GetAncestor(hwnd, 2) or hwnd
                    win_rect = _SMOKE_RECT()
                    if user32.GetWindowRect(top_hwnd, ctypes.byref(win_rect)):
                        w_t = int(win_rect.top)
                        w_b = int(win_rect.bottom)
                        w_l = int(win_rect.left)
                        w_r = int(win_rect.right)

                        if w_t < w_top - 1:
                            failures.append((
                                "起始幾何",
                                "全域",
                                "window_position_top",
                                f"視窗頂端 {w_t} 小於工作區頂端 {w_top} - 1",
                            ))
                        if w_b > w_bottom + 1:
                            failures.append((
                                "起始幾何",
                                "全域",
                                "window_position_bottom",
                                f"視窗底端 {w_b} 大於工作區底端 {w_bottom} + 1",
                            ))
                        if w_l < w_left - 8:
                            failures.append((
                                "起始幾何",
                                "全域",
                                "window_position_left",
                                f"視窗左緣 {w_l} 超出工作區左緣 {w_left} 超過 8px",
                            ))
                        if w_r > w_right + 8:
                            failures.append((
                                "起始幾何",
                                "全域",
                                "window_position_right",
                                f"視窗右緣 {w_r} 超出工作區右緣 {w_right} 超過 8px",
                            ))

        # Item 20: Verify and inject mocks for all settings_view injected points
        for attr_name in [
            "ask_yes_no",
            "ask_directory",
            "open_url",
            "write_clipboard",
            "on_path_changed",
            "on_exit_for_update",
        ]:
            assert hasattr(app.settings_view, attr_name), f"settings_view missing attribute '{attr_name}'"

        mock_dialogs: Dict[str, Any] = {
            "ask_yes_no_response": True,
            "ask_directory_response": str(fake_downloads),
            "clipboard": [],
            "open_url": [],
            "path_changed": [],
            "exit_for_update": [],
        }
        app.settings_view.ask_yes_no = lambda title, msg: mock_dialogs["ask_yes_no_response"]
        app.settings_view.ask_directory = lambda **kw: mock_dialogs["ask_directory_response"]
        app.settings_view.open_url = lambda url: (mock_dialogs["open_url"].append(url), True)[1]
        app.settings_view.write_clipboard = lambda txt: mock_dialogs["clipboard"].append(txt)
        app.settings_view.on_path_changed = lambda p: mock_dialogs["path_changed"].append(p)
        app.settings_view.on_exit_for_update = lambda: mock_dialogs["exit_for_update"].append(True)

        # Normalize page: never reach FFmpeg, real files, or real dialogs
        for attr_name in ("_analyze", "_apply", "_undo"):
            assert hasattr(app.normalize_controller, attr_name), f"normalize_controller missing '{attr_name}'"
        app.normalize_controller._analyze = fake_normalize_analyze
        app.normalize_controller._apply = _make_forbidden_guard("normalize.apply")
        app.normalize_controller._undo = _make_forbidden_guard("normalize.undo")

        app.workbench_controller._parsers = FakeSmokeParsers()
        app.workbench_controller.submit("smoke candidates query")
        _pump_events(app.root, 0.4)

        fake_engine_status_dict = {
            "bin_dir": str(fake_root / "bin"),
            "ytdlp": "2024.03.10",
            "ffmpeg": "6.0 (正常)",
            "deno": "1.40.0",
        }
        app.settings_controller._engine_status = lambda: fake_engine_status_dict

        assert app.settings_controller._bootstrap == app.engine.repair, "the repair button must use the service"
        assert app.settings_controller._engine_status == app.engine.status_dict or callable(
            app.settings_controller._engine_status
        )
        app.settings_controller._bootstrap = (
            lambda progress_callback=None, force_update=True, downloads_dir=None: BootstrapReport(
                ok=True, error_message=""
            )
        )
        app.settings_controller._writable_check = (
            lambda p: bool(p) and "unwritable" not in str(p).lower()
        )

        scaling = 1.0
        try:
            scaling = ctk.ScalingTracker.get_window_scaling(app.root) or 1.0
        except Exception:
            scaling = 1.0

        work_area = get_logical_work_area(scaling)
        if work_area:
            geom = compute_window_geometry(work_area[0], work_area[1])
        else:
            geom = compute_window_geometry(0, 0)

        large_dim = (geom.width, geom.height)
        small_dim = (geom.min_width, geom.min_height)
        test_dimensions = [large_dim, small_dim]

        for target_w, target_h in test_dimensions:
            if work_area is not None:
                max_w, max_h = work_area
                available_h = max_h - 40
                if target_w > max_w or target_h > available_h:
                    skipped.append(
                        f"尺寸 {target_w}x{target_h} 超出工作區限制 (可用: {max_w}x{available_h})"
                    )
                    continue

            dim_key = f"{target_w}x{target_h}"
            app.root.geometry(f"{target_w}x{target_h}")
            _pump_events(app.root, 0.6)

            if (target_w, target_h) == test_dimensions[0]:
                lazy_checks, lazy_failures = check_lazy_pages(app, fake_downloads)
                total_checks += lazy_checks
                failures.extend(lazy_failures)

            if (target_w, target_h) == test_dimensions[0]:
                for extra_checks, extra_failures in (check_engine_wiring(app), start_exit_result):
                    total_checks += extra_checks
                    failures.extend(extra_failures)

            for extra_checks, extra_failures in (
                check_history_page(app, dim_key, fake_downloads),
                check_duplicate_prompt(app, dim_key),
                check_names_and_playlists(app, dim_key),
                check_library_actions(app, dim_key, fake_downloads),
            ):
                total_checks += extra_checks
                failures.extend(extra_failures)

            banner_checks, banner_failures = check_engine_banner(app, dim_key)
            total_checks += banner_checks
            failures.extend(banner_failures)

            for page in app.PAGE_KEYS:
                app.show_page(page)
                _pump_events(app.root, 0.6)

                if page == "normalize":
                    total_checks += 1
                    app.normalize_view.analyze_button.invoke()
                    if not _wait_normalize_idle(app):
                        failures.append((dim_key, page, "analyze", "分析沒有結束"))
                    _pump_events(app.root, 0.3)
                    failures.extend(check_normalize_table(app, dim_key, expect_analyzed=True))

                if screenshots_dir:
                    try:
                        screenshots_dir.mkdir(parents=True, exist_ok=True)
                        import ctypes
                        from PIL import ImageGrab

                        hwnd = app.root.winfo_id()
                        top_hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd
                        img = ImageGrab.grab(window=top_hwnd)
                        img.save(screenshots_dir / f"{dim_key}_{page}.png")
                    except Exception as e:
                        print(f"擷圖警告 ({dim_key}_{page}): {e}", file=sys.stderr)

                # Check named targets
                targets = app.get_smoke_targets(page)
                root_w = app.root.winfo_width()
                root_h = app.root.winfo_height()

                for target_name, widget in targets.items():
                    total_checks += 1
                    if not widget.winfo_ismapped():
                        failures.append((dim_key, page, target_name, "元件未顯示 (not mapped)"))
                        continue

                    total_checks += 1
                    if target_name.startswith("queue_card_"):
                        scroll_container = app.parse_view.queue_panel.scroll_frame
                        sc_w = scroll_container.winfo_width()
                        sc_h = scroll_container.winfo_height()
                        cx = widget.winfo_rootx() - scroll_container.winfo_rootx()
                        cy = widget.winfo_rooty() - scroll_container.winfo_rooty()
                        cw = widget.winfo_width()
                        ch = widget.winfo_height()
                        ok_b, b_reason = check_widget_in_bounds(
                            cx, cy, cx + cw, cy + ch, sc_w, sc_h
                        )
                        if not ok_b:
                            failures.append((dim_key, page, target_name, f"卡片不在捲動區可視範圍內: {b_reason}"))
                    elif target_name.startswith("queue_row_"):
                        scroll_container = app.queue_view.queue_list
                        sc_w = scroll_container.winfo_width()
                        sc_h = scroll_container.winfo_height()
                        cx = widget.winfo_rootx() - scroll_container.winfo_rootx()
                        cy = widget.winfo_rooty() - scroll_container.winfo_rooty()
                        cw = widget.winfo_width()
                        ch = widget.winfo_height()
                        ok_b, b_reason = check_widget_in_bounds(
                            cx, cy, cx + cw, cy + ch, sc_w, sc_h
                        )
                        if not ok_b:
                            failures.append((dim_key, page, target_name, f"佇列列不在捲動區可視範圍內: {b_reason}"))
                    elif target_name.startswith("track_row_"):
                        scroll_container = app.library_view.list_scroll
                        sc_w = scroll_container.winfo_width()
                        sc_h = scroll_container.winfo_height()
                        cx = widget.winfo_rootx() - scroll_container.winfo_rootx()
                        cy = widget.winfo_rooty() - scroll_container.winfo_rooty()
                        cw = widget.winfo_width()
                        ch = widget.winfo_height()
                        ok_b, b_reason = check_widget_in_bounds(
                            cx, cy, cx + cw, cy + ch, sc_w, sc_h
                        )
                        if not ok_b:
                            failures.append((dim_key, page, target_name, f"音樂列不在捲動區可視範圍內: {b_reason}"))
                    elif page == "settings" and (widget is app.settings_view or is_descendant_of(widget, app.settings_view)):
                        card = _get_card_for_settings_target(app.settings_view, widget)
                        if card is not None:
                            _scroll_settings_card_into_view(app.settings_view, card)
                            _pump_events(app.root, 0.05)
                        scroll_container = getattr(
                            app.settings_view, "_parent_canvas", app.settings_view
                        )
                        sc_w = scroll_container.winfo_width()
                        sc_h = scroll_container.winfo_height()
                        cx = widget.winfo_rootx() - scroll_container.winfo_rootx()
                        cy = widget.winfo_rooty() - scroll_container.winfo_rooty()
                        cw = widget.winfo_width()
                        ch = widget.winfo_height()
                        ok_b, b_reason = check_widget_in_bounds(
                            cx, cy, cx + cw, cy + ch, sc_w, sc_h
                        )
                        if not ok_b:
                            failures.append((dim_key, page, target_name, f"設定元件不在捲動區可視範圍內: {b_reason}"))
                    else:
                        wx = widget.winfo_rootx() - app.root.winfo_rootx()
                        wy = widget.winfo_rooty() - app.root.winfo_rooty()
                        ww = widget.winfo_width()
                        wh = widget.winfo_height()

                        ok_b, b_reason = check_widget_in_bounds(
                            wx, wy, wx + ww, wy + wh, root_w, root_h
                        )
                        if not ok_b:
                            failures.append((dim_key, page, target_name, b_reason))

                    if isinstance(widget, (ctk.CTkLabel, ctk.CTkButton)):
                        try:
                            txt = widget.cget("text")
                            if txt:
                                total_checks += 1
                                reqw = widget.winfo_reqwidth()
                                actual_w = widget.winfo_width()
                                ok_w, w_reason = check_text_width_rule(reqw, actual_w)
                                if not ok_w:
                                    failures.append((dim_key, page, target_name, w_reason))
                        except Exception:
                            pass

                # Walk all visible descendants (skipping legacy subtrees)
                for vis_widget in walk_visible_subtrees(app.root):
                    # Check font size
                    if isinstance(vis_widget, (ctk.CTkLabel, ctk.CTkButton, ctk.CTkEntry)):
                        sz = extract_widget_font_size(vis_widget)
                        if sz is not None:
                            total_checks += 1
                            ok_f, f_reason = check_font_size_rule(sz)
                            if not ok_f:
                                w_name = (
                                    getattr(vis_widget, "_text", "")
                                    or vis_widget.__class__.__name__
                                )
                                failures.append((dim_key, page, str(w_name), f_reason))

                    # Check control height
                    if isinstance(vis_widget, (ctk.CTkButton, ctk.CTkEntry)):
                        total_checks += 1
                        w_scaling = (
                            ctk.ScalingTracker.get_widget_scaling(vis_widget) or 1.0
                        )
                        log_h = vis_widget.winfo_height() / w_scaling
                        is_prim = getattr(vis_widget, "is_primary_action", False)
                        ok_h, h_reason = check_widget_height_rule(
                            log_h, is_primary=is_prim
                        )
                        if not ok_h:
                            w_name = (
                                getattr(vis_widget, "_text", "")
                                or vis_widget.__class__.__name__
                            )
                            failures.append((dim_key, page, str(w_name), h_reason))

                    # Check text truncation for visible CTkLabel
                    if isinstance(vis_widget, ctk.CTkLabel):
                        try:
                            txt = str(vis_widget.cget("text") or "").strip()
                        except Exception:
                            txt = ""
                        if txt:
                            in_viewport = True
                            parent_w = vis_widget.master
                            while parent_w is not None and parent_w is not app.root:
                                if isinstance(parent_w, ctk.CTkScrollableFrame):
                                    sc_top = parent_w.winfo_rooty()
                                    sc_bottom = sc_top + parent_w.winfo_height()
                                    w_top = vis_widget.winfo_rooty()
                                    w_bottom = w_top + vis_widget.winfo_height()
                                    if w_bottom <= sc_top or w_top >= sc_bottom:
                                        in_viewport = False
                                        break
                                parent_w = getattr(parent_w, "master", None)

                            if in_viewport:
                                total_checks += 1
                                actual_w = vis_widget.winfo_width()
                                req_w = vis_widget.winfo_reqwidth()
                                actual_h = vis_widget.winfo_height()
                                req_h = vis_widget.winfo_reqheight()

                                if actual_w + 2 < req_w:
                                    failures.append((
                                        dim_key,
                                        page,
                                        f"CTkLabel('{txt}')",
                                        f"文字寬度截斷: 需求 {req_w}px > 實際 {actual_w}px (內容: '{txt}')",
                                    ))
                                if actual_h + 2 < req_h:
                                    failures.append((
                                        dim_key,
                                        page,
                                        f"CTkLabel('{txt}')",
                                        f"文字高度截斷: 需求 {req_h}px > 實際 {actual_h}px (內容: '{txt}')",
                                    ))

                if page == "parse":
                    cards = app.parse_view.queue_panel.get_cards()
                    if cards:
                        total_checks += 1
                        if app.parse_view.queue_panel.empty_label.winfo_manager() != "":
                            failures.append((dim_key, page, "empty_label", "有卡片時空佇列說明仍顯示"))

                    for card in cards:
                        if getattr(card, "_raw_title", "") == LONG_QUEUE_TITLE:
                            total_checks += 1
                            inner_qt = getattr(card.title_label, "_label", card.title_label)
                            qt_req_w = inner_qt.winfo_reqwidth()
                            qt_txt = str(card.title_label.cget("text") or "")
                            if not qt_txt.endswith("…"):
                                failures.append((
                                    dim_key,
                                    page,
                                    "parse_queue_card_title",
                                    f"解析頁即時佇列卡長標題未以省略號結尾: '{qt_txt}'",
                                ))
                            card_scaling = ctk.ScalingTracker.get_widget_scaling(card) or 1.0
                            avail_qt = max(40, card.winfo_width() - int(86 * card_scaling) - int(12 * card_scaling))
                            if qt_req_w > card.winfo_width():
                                failures.append((
                                    dim_key,
                                    page,
                                    "parse_queue_card_title",
                                    f"即時佇列卡需求寬度 {qt_req_w}px 超過卡片寬度 {card.winfo_width()}px",
                                ))
                            lbl_right = inner_qt.winfo_rootx() + qt_req_w
                            cont_right = card.winfo_rootx() + card.winfo_width()
                            if lbl_right > cont_right + 3:
                                failures.append((
                                    dim_key,
                                    page,
                                    "parse_queue_card_title",
                                    f"即時佇列卡標題右緣超出卡片右緣: label_right={lbl_right} > card_right={cont_right}",
                                ))
                            if avail_qt > 50:
                                ratio = qt_req_w / avail_qt
                                if ratio < 0.70:
                                    failures.append((
                                        dim_key,
                                        page,
                                        "parse_queue_card_title",
                                        f"即時佇列卡空間使用率過低 ({ratio:.1%}) < 70%: req={qt_req_w}px, avail={avail_qt}px",
                                    ))

                    # Check that with 5 candidates, at least 3 rows are fully within visible scroll viewport
                    cand_scroll = app.parse_view.candidates_scroll
                    cand_rows = app.parse_view._candidate_rows
                    if cand_scroll.winfo_ismapped() and len(cand_rows) >= 5:
                        total_checks += 1
                        sc_top = cand_scroll.winfo_rooty()
                        sc_bottom = sc_top + cand_scroll.winfo_height()
                        fully_visible_rows = 0
                        for row in cand_rows:
                            if not row.winfo_ismapped():
                                continue
                            r_top = row.winfo_rooty()
                            r_bottom = r_top + row.winfo_height()
                            if r_top >= sc_top - 2 and r_bottom <= sc_bottom + 2:
                                fully_visible_rows += 1
                        if fully_visible_rows < 3:
                            failures.append((
                                dim_key,
                                page,
                                "candidates_scroll",
                                f"5 筆候選時完整位於清單可視範圍內的列僅 {fully_visible_rows} 列，預期至少 3 列",
                            ))

                if page == "queue":
                    cards = app.queue_view.get_cards()
                    if cards:
                        total_checks += 1
                        if app.queue_view.empty_label.winfo_manager() != "":
                            failures.append((dim_key, page, "empty_label", "有卡片時空佇列說明仍顯示"))

                    for idx, card in enumerate(cards, start=1):
                        card_scaling = ctk.ScalingTracker.get_widget_scaling(card) or 1.0
                        card_log_h = card.winfo_height() / card_scaling
                        if card.model.status_key == "completed":
                            total_checks += 1
                            if card_log_h > 145:
                                failures.append((
                                    dim_key,
                                    page,
                                    f"queue_card_{card.model.id}",
                                    f"完成列高度 {card_log_h:.1f} 超過上限 145 (內容: {card.model.title})",
                                ))
                        elif card.model.status_key == "failed":
                            total_checks += 1
                            if card_log_h > 180:
                                failures.append((
                                    dim_key,
                                    page,
                                    f"queue_card_{card.model.id}",
                                    f"失敗列高度 {card_log_h:.1f} 超過上限 180 (內容: {card.model.title})",
                                ))

                        # Check long title truncation and bounds in queue card
                        if getattr(card, "_raw_title", "") == LONG_QUEUE_TITLE:
                            total_checks += 1
                            inner_qt = getattr(card.title_label, "_label", card.title_label)
                            qt_req_w = inner_qt.winfo_reqwidth()
                            qt_txt = str(card.title_label.cget("text") or "")
                            if not qt_txt.endswith("…"):
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_title",
                                    f"佇列卡長標題未以省略號結尾: '{qt_txt}'",
                                ))
                            avail_qt = max(40, card.winfo_width() - int(86 * card_scaling) - int(12 * card_scaling))
                            if qt_req_w > card.winfo_width():
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_title",
                                    f"佇列卡需求寬度 {qt_req_w}px 超過卡片寬度 {card.winfo_width()}px",
                                ))
                            lbl_right = inner_qt.winfo_rootx() + qt_req_w
                            cont_right = card.winfo_rootx() + card.winfo_width()
                            if lbl_right > cont_right + 3:
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_title",
                                    f"佇列卡標題右緣超出卡片右緣: label_right={lbl_right} > card_right={cont_right}",
                                ))
                            if avail_qt > 50:
                                ratio = qt_req_w / avail_qt
                                if ratio < 0.70:
                                    failures.append((
                                        dim_key,
                                        page,
                                        "queue_card_title",
                                        f"佇列卡空間使用率過低 ({ratio:.1%}) < 70%: req={qt_req_w}px, avail={avail_qt}px",
                                    ))

                        # Check long output path detail line in completed queue card
                        if (
                            getattr(card, "detailed", False)
                            and card.model.status_key == "completed"
                            and (card.model.saved_filepath or card.model.output_path) == long_output_path
                        ):
                            total_checks += 1
                            inner_dt = getattr(card.detail_line1_lbl, "_label", card.detail_line1_lbl)
                            dt_req_w = inner_dt.winfo_reqwidth()
                            dt_txt = str(card.detail_line1_lbl.cget("text") or "")
                            if not dt_txt.endswith("…"):
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_detail_path",
                                    f"完成佇列卡長路徑未以省略號結尾: '{dt_txt}'",
                                ))
                            action_w = max(card.action_frame.winfo_width(), card.action_frame.winfo_reqwidth())
                            if action_w <= 1:
                                action_w = int(94 * card_scaling)
                            avail_detail = max(20, card.winfo_width() - int(110 * card_scaling) - action_w)
                            if dt_req_w > card.winfo_width():
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_detail_path",
                                    f"完成佇列卡詳細列需求寬度 {dt_req_w}px 超過卡片寬度 {card.winfo_width()}px",
                                ))
                            lbl_right = inner_dt.winfo_rootx() + dt_req_w
                            cont_right = card.winfo_rootx() + card.winfo_width()
                            if lbl_right > cont_right + 3:
                                failures.append((
                                    dim_key,
                                    page,
                                    "queue_card_detail_path",
                                    f"完成佇列卡詳細列右緣超出卡片右緣: label_right={lbl_right} > card_right={cont_right}",
                                ))
                            if avail_detail > 50:
                                ratio = dt_req_w / avail_detail
                                if ratio < 0.70:
                                    failures.append((
                                        dim_key,
                                        page,
                                        "queue_card_detail_path",
                                        f"完成佇列卡詳細列空間使用率過低 ({ratio:.1%}) < 70%: req={dt_req_w}px, avail={avail_detail}px",
                                    ))

                    if (target_w, target_h) == large_dim and len(cards) >= 3:
                        sc = app.queue_view.queue_list
                        sc_top = sc.winfo_rooty()
                        sc_bottom = sc_top + sc.winfo_height()
                        for idx, card in enumerate(cards[:3], start=1):
                            total_checks += 1
                            c_top = card.winfo_rooty()
                            c_bottom = c_top + card.winfo_height()
                            if not (c_top >= sc_top - 2 and c_bottom <= sc_bottom + 2):
                                failures.append((
                                    dim_key,
                                    page,
                                    f"queue_row_{idx}",
                                    f"{dim_key} 下前三列未完整可見 (第 {idx} 列 頂 {c_top}, 底 {c_bottom}, 捲動區 [{sc_top}, {sc_bottom}])",
                                ))

                if page == "library":
                    rows = app.library_view._row_widgets
                    # Check first 3 rows in list viewport on large_dim
                    if (target_w, target_h) == large_dim and len(rows) >= 3:
                        sc = app.library_view.list_scroll
                        sc_top = sc.winfo_rooty()
                        sc_bottom = sc_top + sc.winfo_height()
                        for idx, row in enumerate(rows[:3], start=1):
                            total_checks += 1
                            r_top = row.winfo_rooty()
                            r_bottom = r_top + row.winfo_height()
                            if not (r_top >= sc_top - 2 and r_bottom <= sc_bottom + 2):
                                failures.append((
                                    dim_key,
                                    page,
                                    f"track_row_{idx}",
                                    f"{dim_key} 下前三列未完整可見 (第 {idx} 列 頂 {r_top}, 底 {r_bottom}, 捲動區 [{sc_top}, {sc_bottom}])",
                                ))

                    # Check truncation for long title track row
                    long_row = next(
                        (r for r in rows if getattr(r, "_raw_title", "") == LONG_TRACK_NAME),
                        None,
                    )
                    if long_row is not None:
                        total_checks += 1
                        r_lbl = long_row._title_label
                        inner_lbl = getattr(r_lbl, "_label", r_lbl)
                        req_w = inner_lbl.winfo_reqwidth()
                        txt = str(r_lbl.cget("text") or "")
                        if not txt.endswith("…"):
                            failures.append((
                                dim_key,
                                page,
                                "long_title_row",
                                f"長曲名未以省略號結尾: '{txt}'",
                            ))
                        if req_w > long_row.winfo_width():
                            failures.append((
                                dim_key,
                                page,
                                "long_title_row",
                                f"長曲名需求寬度 {req_w}px 超過列寬度 {long_row.winfo_width()}px",
                            ))
                        lbl_right = inner_lbl.winfo_rootx() + req_w
                        cont_right = long_row.winfo_rootx() + long_row.winfo_width()
                        if lbl_right > cont_right + 3:
                            failures.append((
                                dim_key,
                                page,
                                "long_title_row",
                                f"長曲名標籤右緣超出列右緣: label_right={lbl_right} > container_right={cont_right}",
                            ))
                        w_scaling = app.library_view._get_scaling()
                        avail_row_title = max(40, long_row.winfo_width() - int(92 * w_scaling))
                        if avail_row_title > 50:
                            ratio = req_w / avail_row_title
                            if ratio < 0.70:
                                failures.append((
                                    dim_key,
                                    page,
                                    "long_title_row",
                                    f"長曲名可用空間使用率過低 ({ratio:.1%}) < 70%: req={req_w}px, avail={avail_row_title}px",
                                ))

                    # Check header path label bounds
                    path_lbl = app.library_view.path_label
                    inner_path = getattr(path_lbl, "_label", path_lbl)
                    card = app.library_view.header_card
                    p_req_w = inner_path.winfo_reqwidth()
                    p_right = inner_path.winfo_rootx() + p_req_w
                    card_right = card.winfo_rootx() + card.winfo_width()
                    if p_right > card_right + 3:
                        failures.append((
                            dim_key,
                            page,
                            "path_label",
                            f"路徑標籤右緣超出頂部卡片: right={p_right} > card_right={card_right}",
                        ))

                    # Check selected state (bottom bar visible) across both dimensions
                    if rows:
                        first_row = rows[0]
                        app.library_view._on_row_clicked(first_row._track.path)
                        _pump_events(app.root, 0.4)

                        bar = app.library_view.bottom_bar
                        if bar.winfo_manager() != "":
                            bt_lbl = app.library_view.bar_title_label
                            inner_bt = getattr(bt_lbl, "_label", bt_lbl)
                            bt_req_w = inner_bt.winfo_reqwidth()
                            bt_txt = str(bt_lbl.cget("text") or "")
                            if first_row._track.name == LONG_TRACK_NAME:
                                total_checks += 1
                                if not bt_txt.endswith("…"):
                                    failures.append((
                                        dim_key,
                                        page,
                                        "long_title_bar",
                                        f"底部列長曲名未以省略號結尾: '{bt_txt}'",
                                    ))
                                if bt_req_w > bar.winfo_width():
                                    failures.append((
                                        dim_key,
                                        page,
                                        "long_title_bar",
                                        f"底部列需求寬度 {bt_req_w}px 超過底部列寬度 {bar.winfo_width()}px",
                                    ))
                                bt_right = inner_bt.winfo_rootx() + bt_req_w
                                bar_right_bound = bar.winfo_rootx() + bar.winfo_width()
                                if bt_right > bar_right_bound + 3:
                                    failures.append((
                                        dim_key,
                                        page,
                                        "long_title_bar",
                                        f"底部列標籤右緣超出底部列右緣: label_right={bt_right} > bar_right={bar_right_bound}",
                                    ))
                                w_scaling = app.library_view._get_scaling()
                                avail_bar_title = max(40, bar.winfo_width() - int(528 * w_scaling))
                                if avail_bar_title > 50:
                                    ratio = bt_req_w / avail_bar_title
                                    if ratio < 0.70:
                                        failures.append((
                                            dim_key,
                                            page,
                                            "long_title_bar",
                                            f"底部列可用空間使用率過低 ({ratio:.1%}) < 70%: req={bt_req_w}px, avail={avail_bar_title}px",
                                        ))

                        sel_targets = app.get_smoke_targets("library")
                        for sel_name in ("track_bar", "play_button", "reveal_button", "close_bar_button"):
                            total_checks += 1
                            sel_w = sel_targets.get(sel_name)
                            if not sel_w or not sel_w.winfo_ismapped():
                                failures.append((dim_key, page, sel_name, "選取時底部列元件未顯示"))
                                continue

                            wx = sel_w.winfo_rootx() - app.root.winfo_rootx()
                            wy = sel_w.winfo_rooty() - app.root.winfo_rooty()
                            ww = sel_w.winfo_width()
                            wh = sel_w.winfo_height()
                            ok_b, b_reason = check_widget_in_bounds(wx, wy, wx + ww, wy + wh, root_w, root_h)
                            if not ok_b:
                                failures.append((dim_key, page, sel_name, b_reason))

                            if isinstance(sel_w, ctk.CTkButton):
                                total_checks += 1
                                w_scaling = ctk.ScalingTracker.get_widget_scaling(sel_w) or 1.0
                                log_h = sel_w.winfo_height() / w_scaling
                                is_prim = getattr(sel_w, "is_primary_action", False)
                                ok_h, h_reason = check_widget_height_rule(log_h, is_primary=is_prim)
                                if not ok_h:
                                    failures.append((dim_key, page, sel_name, h_reason))

                        # Clear selection after check
                        app.library_view._on_close_bar()
                        _pump_events(app.root, 0.3)

                if page == "settings":
                    scroll_container = getattr(
                        app.settings_view, "_parent_canvas", app.settings_view
                    )
                    sc_w = scroll_container.winfo_width()
                    sc_h = scroll_container.winfo_height()
                    cards = [
                        app.settings_view.preferences_card,
                        app.settings_view.update_card,
                        app.settings_view.engine_card,
                        app.settings_view.folder_card,
                        app.settings_view.diagnostics_card,
                    ]
                    for idx, card in enumerate(cards, start=1):
                        total_checks += 1
                        _scroll_settings_card_into_view(app.settings_view, card)
                        _pump_events(app.root, 0.2)

                        cx = card.winfo_rootx() - scroll_container.winfo_rootx()
                        cy = card.winfo_rooty() - scroll_container.winfo_rooty()
                        cw = card.winfo_width()
                        ch = card.winfo_height()

                        ok_b, b_reason = check_widget_in_bounds(
                            cx, cy, cx + cw, cy + ch, sc_w, sc_h
                        )
                        if not ok_b:
                            failures.append((
                                dim_key,
                                page,
                                f"settings_card_{idx}",
                                f"第 {idx} 張設定卡不在捲動區可視範圍內: {b_reason}",
                            ))

                        if card is app.settings_view.folder_card:
                            total_checks += 1
                            orig_path_txt = app.settings_view.path_lbl.cget("text")
                            app.settings_view.path_lbl.configure(text=long_output_path)
                            app.settings_view._on_configure()
                            _pump_events(app.root, 0.1)

                            inner_p = getattr(
                                app.settings_view.path_lbl,
                                "_label",
                                app.settings_view.path_lbl,
                            )
                            p_req_w = inner_p.winfo_reqwidth()
                            card_w = card.winfo_width()
                            if p_req_w > card_w:
                                failures.append((
                                    dim_key,
                                    page,
                                    "folder_card_long_path",
                                    f"長存檔路徑需求寬度 {p_req_w}px 超過卡片寬度 {card_w}px",
                                ))
                            app.settings_view.path_lbl.configure(text=orig_path_txt)
                            app.settings_view._on_configure()

                        if card is app.settings_view.engine_card:
                            total_checks += 1
                            orig_msg = app.settings_view.repair_msg_lbl.cget("text")
                            app.settings_view.repair_msg_lbl.configure(text=LONG_STATUS_NOTE)
                            app.settings_view._on_configure()
                            _pump_events(app.root, 0.1)

                            inner_m = getattr(
                                app.settings_view.repair_msg_lbl,
                                "_label",
                                app.settings_view.repair_msg_lbl,
                            )
                            m_req_w = inner_m.winfo_reqwidth()
                            card_w = card.winfo_width()
                            if m_req_w > card_w:
                                failures.append((
                                    dim_key,
                                    page,
                                    "engine_card_long_error",
                                    f"長錯誤訊息需求寬度 {m_req_w}px 超過卡片寬度 {card_w}px",
                                ))
                            app.settings_view.repair_msg_lbl.configure(text=orig_msg)
                            app.settings_view._on_configure()

                        if card is app.settings_view.update_card:
                            total_checks += 1
                            orig_msg = app.settings_view.update_msg_lbl.cget("text")
                            app.settings_view.update_msg_lbl.configure(text=LONG_STATUS_NOTE)
                            app.settings_view._on_configure()
                            _pump_events(app.root, 0.1)

                            inner_u = getattr(
                                app.settings_view.update_msg_lbl,
                                "_label",
                                app.settings_view.update_msg_lbl,
                            )
                            u_req_w = inner_u.winfo_reqwidth()
                            card_w = card.winfo_width()
                            if u_req_w > card_w:
                                failures.append((
                                    dim_key,
                                    page,
                                    "update_card_long_error",
                                    f"更新長錯誤訊息需求寬度 {u_req_w}px 超過卡片寬度 {card_w}px",
                                ))
                            app.settings_view.update_msg_lbl.configure(text=orig_msg)
                            app.settings_view._on_configure()

                    _scroll_settings_card_into_view(
                        app.settings_view, app.settings_view.preferences_card
                    )
                    _pump_events(app.root, 0.1)

        # 6. Behavior checks
        # Behavior Check 1: Update banner notification and dismiss
        total_checks += 1
        app._on_manual_update_checked({"available": True, "latest_version": "9.9.9"})
        _pump_events(app.root, 0.3)
        if not app.update_banner.winfo_ismapped():
            failures.append(("行為檢查", "全域", "update_banner", "手動更新檢測後橫幅未顯示"))

        total_checks += 1
        app.dismiss_btn.invoke()
        _pump_events(app.root, 0.3)
        if app.update_banner.winfo_ismapped():
            failures.append(("行為檢查", "全域", "update_banner", "點擊稍後提醒後橫幅仍可見"))

        # (a) Background update check after dismissal should NOT show banner
        total_checks += 1
        app._on_background_update_checked({"available": True, "latest_version": "9.9.9"})
        _pump_events(app.root, 0.3)
        if app.update_banner.winfo_ismapped():
            failures.append(("行為檢查", "全域", "update_banner", "稍後提醒後背景自動檢查不應顯示橫幅"))

        # (b) Manual update check after dismissal SHOULD re-show banner
        total_checks += 1
        app._on_manual_update_checked({"available": True, "latest_version": "9.9.9"})
        _pump_events(app.root, 0.3)
        if not app.update_banner.winfo_ismapped():
            failures.append(("行為檢查", "全域", "update_banner", "手動檢查更新應能重新顯示已關閉的橫幅"))

        # Behavior Check 2: Cookie lamp click navigates to settings
        total_checks += 1
        app.show_page("parse")
        _pump_events(app.root, 0.3)
        app.cookie_lamp.invoke()
        _pump_events(app.root, 0.3)
        if app.current_page != "settings":
            failures.append(
                (
                    "行為檢查",
                    "全域",
                    "cookie_lamp",
                    f"點擊燈號後目前頁面是 {app.current_page}，非 settings",
                )
            )

        total_checks += 1
        if not app.settings_view.winfo_ismapped():
            failures.append(
                ("行為檢查", "settings", "settings_view", "點擊燈號後系統設定頁未顯示")
            )

        # M8 Behavior Check 1: Parse failure card and settings navigation
        total_checks += 1
        m8_f1 = check_behavior_parse_failure(app)
        failures.extend(m8_f1)

        # M8 Behavior Check 2: 3-second parse does not freeze timers
        total_checks += 1
        m8_f2 = check_behavior_parse_no_freeze(app, fake_5_candidates)
        failures.extend(m8_f2)

        # M8 Behavior Check 3: Outdated result discarded
        total_checks += 1
        m8_f3 = check_behavior_outdated_results(app)
        failures.extend(m8_f3)

        # M8 Behavior Check 4: In-place update retains card widget
        total_checks += 1
        m8_f4 = check_behavior_inplace_update(app)
        failures.extend(m8_f4)

        # M8 Behavior Check 5: Throttling 50 events in 1s
        total_checks += 1
        m8_f5 = check_behavior_throttling(app)
        failures.extend(m8_f5)

        # M8 Behavior Check: Candidate rebuild optimization (index switch does not rebuild)
        total_checks += 1
        m8_f_rebuild = check_behavior_candidate_rebuild_optimization(app)
        failures.extend(m8_f_rebuild)

        # M8 Behavior Check: Hidden page item update does not leave ghost buttons
        total_checks += 1
        m8_f_hidden = check_behavior_hidden_page_update(app)
        failures.extend(m8_f_hidden)

        # M8 Behavior Check 6: Cancel calls remove_download once and card disappears
        total_checks += 1
        m8_f6 = check_behavior_cancel(app)
        failures.extend(m8_f6)

        # M8 Behavior Check 7: Completed note shown and empty note hidden
        total_checks += 1
        m8_f7 = check_behavior_completed_note(app)
        failures.extend(m8_f7)

        # M8 Behavior Check: Candidate list shows >= 3 rows on window resize
        total_checks += 2
        m8_f_rows = check_behavior_candidate_rows_visible(app, fake_5_candidates, test_dimensions=test_dimensions)
        failures.extend(m8_f_rows)

        # M9 Behavior Check 1: Filter capsules counts and filtering
        total_checks += 1
        m9_f1 = check_behavior_queue_filters(app)
        failures.extend(m9_f1)

        # M9 Behavior Check 2: Queue cancel calls remove_download once and syncs
        total_checks += 1
        m9_f2 = check_behavior_queue_cancel_sync(app)
        failures.extend(m9_f2)

        # M9 Behavior Check 3: Retry all failed syncs waiting state
        total_checks += 1
        m9_f3 = check_behavior_queue_retry_all(app)
        failures.extend(m9_f3)

        # M9 Behavior Check 4: Clear completed and clear failed with button disabling
        total_checks += 1
        m9_f4 = check_behavior_queue_clear_buttons_and_disabled(app)
        failures.extend(m9_f4)

        # M9 Behavior Check 5: Detailed card display for completed and failed
        total_checks += 1
        m9_f5 = check_behavior_queue_detailed_card_display(app, fake_downloads)
        failures.extend(m9_f5)

        # M9 Behavior Check 6: Hidden queue view throttles render_count
        total_checks += 1
        m9_f6 = check_behavior_queue_hidden_throttling(app)
        failures.extend(m9_f6)

        # M9 Behavior Check 7: Clear and retry preserve output files
        total_checks += 1
        m9_f7 = check_behavior_queue_preserves_files(app, fake_downloads)
        failures.extend(m9_f7)

        # M10 Behavior Check 1: 3 extensions (incl uppercase), ignore .txt and temp subfolder, badge equals total
        total_checks += 1
        m10_f1 = check_behavior_library_files_and_badge(app, fake_downloads)
        failures.extend(m10_f1)

        # M10 Behavior Check 2: Search filters matches, count text format, clear restores
        total_checks += 1
        m10_f2 = check_behavior_library_search(app)
        failures.extend(m10_f2)

        # M10 Behavior Check 3: Click row text generates selection, bottom bar shown, play/reveal/close
        total_checks += 1
        m10_f3 = check_behavior_library_row_click_and_actions(app, shell_calls)
        failures.extend(m10_f3)

        # M10 Behavior Check 4: Open file failure shows message, reveal still works
        total_checks += 1
        m10_f4 = check_behavior_library_open_fail_msg(app, s_actions, shell_calls)
        failures.extend(m10_f4)

        # M10 Behavior Check 5: File deleted then play shows message, refreshed, no exception
        total_checks += 1
        m10_f5 = check_behavior_library_file_deleted_on_play(app, fake_downloads, tmp_path)
        failures.extend(m10_f5)

        # M10 Behavior Check 6: 105 files shows 100 rows + note (另有 5 首), badge 105, search beyond 100
        total_checks += 1
        m10_f6 = check_behavior_library_105_files(app, tmp_path, fake_downloads)
        failures.extend(m10_f6)

        # M10 Behavior Check 7: Non-existent folder shows reason, badge 0, no rows
        total_checks += 1
        m10_f7 = check_behavior_library_invalid_folder(app, tmp_path, fake_downloads)
        failures.extend(m10_f7)

        # M10 Behavior Check 8: 3s scan does not freeze 100ms timer, outdated slow scan does not overwrite fast scan
        total_checks += 1
        m10_f8 = check_behavior_library_delay_and_outdated(app, fake_downloads)
        failures.extend(m10_f8)

        # M10 Behavior Check 9: Open fail msg in bar_msg_label remains after refresh_list() and search for same selected track
        total_checks += 1
        m10_f9 = check_behavior_library_open_fail_preserved(app, s_actions)
        failures.extend(m10_f9)

        # M10 Behavior Check 10: Rewriting file content updates track size text in row on rescan
        total_checks += 1
        m10_f10 = check_behavior_library_file_size_change_updates(app, fake_downloads, tmp_path)
        failures.extend(m10_f10)

        # M10 Behavior Check 11: Gated scan displays loading without prior list; folder change immediately clears old rows
        total_checks += 1
        m10_f11 = check_behavior_library_gate_scan_and_folder_change(app, tmp_path, fake_downloads)
        failures.extend(m10_f11)

        # M10 Behavior Check 12: Empty folder and loading state with search input do not show '沒有符合的曲目'
        total_checks += 1
        m10_f12 = check_behavior_library_empty_and_loading_search_state(app, tmp_path, fake_downloads)
        failures.extend(m10_f12)

        # M10 Behavior Check 13: Newly created track row without window resize has truncated title
        total_checks += 1
        m10_f13 = check_behavior_library_new_row_truncated_without_resize(app, fake_downloads, tmp_path)
        failures.extend(m10_f13)

        # M11a Settings Behavior Checks 1 to 7
        total_checks += 1
        m11a_f1 = check_behavior_settings_preferences(app)
        failures.extend(m11a_f1)

        total_checks += 1
        m11a_f2 = check_behavior_settings_update(app, fake_root)
        failures.extend(m11a_f2)

        total_checks += 1
        m11a_f3 = check_behavior_settings_repair_order(app)
        failures.extend(m11a_f3)

        total_checks += 1
        m11a_f4 = check_behavior_settings_save_folder(app, tmp_path, fake_downloads)
        failures.extend(m11a_f4)

        total_checks += 1
        m11a_f5 = check_behavior_settings_diagnostics(app, shell_calls)
        failures.extend(m11a_f5)

        total_checks += 1
        m11a_f6 = check_behavior_settings_delay_no_freeze(app, fake_root)
        failures.extend(m11a_f6)

        total_checks += 1
        m11a_f7 = check_behavior_settings_banner_navigation(app)
        failures.extend(m11a_f7)

        total_checks += 1
        m11a_f8 = check_behavior_settings_scrolling(app)
        failures.extend(m11a_f8)

        total_checks += 1
        m11a_f9 = check_behavior_settings_manual_update_check(app)
        failures.extend(m11a_f9)

        # M13 Volume normalization
        total_checks += 1
        m13_f1 = check_behavior_normalize(app, fake_downloads, tmp_path)
        failures.extend(m13_f1)

        # Download worker check: assert 0 workers were started during smoke checks
        total_checks += 1
        if worker_call_count != 0:
            failures.append(
                (
                    "行為檢查",
                    "全域",
                    "download_worker",
                    f"檢查期間有下載 worker 被啟動: {worker_call_count} 次，預期為 0",
                )
            )
        assert worker_call_count == 0, f"檢查期間有下載 worker 被啟動: {worker_call_count} 次，預期為 0"

        # Item 20 & 22 assertions: no forbidden calls and no subprocesses started
        total_checks += 1
        if forbidden_calls:
            failures.append(
                (
                    "安全性檢查",
                    "全域",
                    "forbidden_calls",
                    f"檢查期間有禁止的 UI/系統呼叫被觸發: {forbidden_calls}",
                )
            )
        assert len(forbidden_calls) == 0, f"檢查期間有禁止的 UI/系統呼叫被觸發: {forbidden_calls}"

        total_checks += 1
        if subprocesses_started:
            failures.append(
                (
                    "安全性檢查",
                    "全域",
                    "subprocesses_started",
                    f"檢查期間有子行程被啟動: {subprocesses_started}",
                )
            )
        assert len(subprocesses_started) == 0, f"檢查期間有子行程被啟動: {subprocesses_started}"

        total_checks += 1
        if socket_calls:
            failures.append(
                (
                    "安全性檢查",
                    "全域",
                    "socket_calls",
                    f"檢查期間有網路 socket 呼叫被觸發: {socket_calls}",
                )
            )
        assert len(socket_calls) == 0, f"檢查期間有網路 socket 呼叫被觸發: {socket_calls}"

        try:
            app.root.destroy()
        except Exception:
            pass

        # 7. Report and exit codes
        if failures:
            for sz, pg, w, r in failures:
                print(f"[FAIL] [{sz}] [{pg}] [{w}]: {r}")
            print(f"檢查完成: 共 {total_checks} 項檢查，{len(failures)} 項失敗")
            return 1

        if total_checks == 0:
            print("錯誤: 檢查數為 0，視為失敗")
            return 1

        if skipped:
            for s in skipped:
                print(f"[SKIPPED] {s}")
            print(f"檢查完成: 共 {total_checks} 項檢查通過，但有尺寸被跳過 (SKIPPED)")
            return 2

        print(f"檢查完成: 共 {total_checks} 項檢查，全部通過")
        return 0

    finally:
        try:
            socket.socket.connect = orig_socket_connect
            socket.socket.connect_ex = orig_socket_connect_ex
            socket.create_connection = orig_create_connection
            socket.getaddrinfo = orig_getaddrinfo
            if orig_clipboard_get:
                tk.Misc.clipboard_get = orig_clipboard_get
        except Exception:
            pass
        try:
            _cleanup_logging_handlers()
        except Exception as e:
            print(f"清理 logging 警告: {e}", file=sys.stderr)
        try:
            os.chdir(orig_cwd)
        except Exception as e:
            print(f"還原工作目錄警告: {e}", file=sys.stderr)
        try:
            temp_dir_obj.cleanup()
        except Exception as e:
            print(f"清理暫存目錄警告: {e}", file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser(description="EasyMusicDL UI Smoke Verification Tool")
    parser.add_argument(
        "--screenshots",
        type=str,
        default=None,
        help="Optional directory to save captured window screenshots",
    )
    parser.add_argument(
        "--scale",
        type=float,
        choices=[1.0, 1.25, 1.5],
        default=None,
        help="Simulate DPI scaling (1.0, 1.25, 1.5) without changing system settings",
    )
    args = parser.parse_args()

    shots_dir = Path(args.screenshots).resolve() if args.screenshots else None
    return run_smoke_tests(shots_dir, scale=args.scale)


if __name__ == "__main__":
    sys.exit(main())
