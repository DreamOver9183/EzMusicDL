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


def _start_watchdog(timeout_seconds: int = 240) -> None:
    """Set 240-second fail-safe watchdog timer."""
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
    app: Any, fake_5_candidates: Optional[List[dict]] = None
) -> List[Tuple[str, str, str, str]]:
    """Behavior Check: Candidate list shows >= 3 rows on window resize (1200x760 and 1020x660)."""
    failures: List[Tuple[str, str, str, str]] = []

    # 1. Premise: On 1200x760, obtain 5 candidates with fake parsers and confirm 5 rows in list
    app.show_page("parse")
    app.root.geometry("1200x760")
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

    # 2. Sequentially in 1200x760 and 1020x660:
    # Only change window geometry, do NOT resubmit query, do NOT call any internal recalculation method, pump >= 1.0s.
    test_dimensions = [(1200, 760), (1020, 660)]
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


def run_smoke_tests(screenshots_dir: Optional[Path] = None) -> int:
    """Execute full offline smoke verification suite."""
    _start_watchdog(240)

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
        from ytdlp_gui.core.update_checker import UpdateChecker
        UpdateChecker.check = lambda self, force=False: {"available": False}

        from ytdlp_gui.core import ytdlp_wrapper

        def _mock_forbidden(*args, **kwargs):
            raise RuntimeError("ui_smoke: ytdlp_wrapper operation forbidden")

        ytdlp_wrapper.download = _mock_forbidden
        ytdlp_wrapper.extract_info = _mock_forbidden
        ytdlp_wrapper.search_youtube = _mock_forbidden
        ytdlp_wrapper.extract_playlist_entries = _mock_forbidden

        bm_mod.get_engine_status = lambda: {
            "bin_dir": str(fake_root / "bin"),
            "ytdlp": "2024.03.10",
            "ffmpeg": "6.0 (正常)",
            "deno": "1.40.0",
        }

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
        from ytdlp_gui.gui.window_geometry import get_logical_work_area

        app = YTDLPGUIApp()
        app.workbench_controller._parsers = FakeSmokeParsers()
        app.workbench_controller.submit("smoke candidates query")
        _pump_events(app.root, 0.4)

        scaling = 1.0
        try:
            scaling = ctk.ScalingTracker.get_window_scaling(app.root) or 1.0
        except Exception:
            scaling = 1.0

        work_area = get_logical_work_area(scaling)

        total_checks = 0
        failures: List[Tuple[str, str, str, str]] = []
        skipped: List[str] = []

        test_dimensions = [(1200, 760), (1020, 660)]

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

            for page in app.PAGE_KEYS:
                app.show_page(page)
                _pump_events(app.root, 0.6)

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

                    if target_w == 1200 and target_h == 760 and len(cards) >= 3:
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
                                    f"1200x760 下前三列未完整可見 (第 {idx} 列 頂 {c_top}, 底 {c_bottom}, 捲動區 [{sc_top}, {sc_bottom}])",
                                ))

                if page == "library":
                    rows = app.library_view._row_widgets
                    # Check first 3 rows in list viewport on 1200x760
                    if target_w == 1200 and target_h == 760 and len(rows) >= 3:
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
                                    f"1200x760 下前三列未完整可見 (第 {idx} 列 頂 {r_top}, 底 {r_bottom}, 捲動區 [{sc_top}, {sc_bottom}])",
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
        if not app.settings_placeholder.winfo_ismapped():
            failures.append(
                ("行為檢查", "settings", "settings_placeholder", "點擊燈號後系統設定頁未顯示")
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
        m8_f_rows = check_behavior_candidate_rows_visible(app, fake_5_candidates)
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
    args = parser.parse_args()

    shots_dir = Path(args.screenshots).resolve() if args.screenshots else None
    return run_smoke_tests(shots_dir)


if __name__ == "__main__":
    sys.exit(main())
