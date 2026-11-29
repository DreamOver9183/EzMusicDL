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


def _start_watchdog(timeout_seconds: int = 90) -> None:
    """Set 90-second fail-safe watchdog timer."""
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
    elif comp_card.note_label.cget("text") != "封面未嵌入":
        failures.append(
            (
                "行為檢查",
                "queue_panel",
                "completed_note",
                f"完成卡 note 為 '{comp_card.note_label.cget('text')}'，預期 封面未嵌入",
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

    return failures


def run_smoke_tests(screenshots_dir: Optional[Path] = None) -> int:
    """Execute full offline smoke verification suite."""
    _start_watchdog(90)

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

        # 4. Create fake data
        (fake_downloads / "test_track_1.mp3").write_bytes(b"DUMMY_1")
        (fake_downloads / "test_track_2.mp3").write_bytes(b"DUMMY_2")
        (fake_downloads / "test_track_3.mp3").write_bytes(b"DUMMY_3")

        queue_file = fake_data / "download_queue.json"
        fake_items = [
            {
                "id": "11111111222222223333333344444441",
                "url": "https://www.youtube.com/watch?v=smoke000001",
                "title": "Smoke Pending Track",
                "status": "pending",
                "output_path": str(fake_downloads / "smoke1.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "preparing",
                "progress": 0.0,
            },
            {
                "id": "22222222333333334444444455555552",
                "url": "https://www.youtube.com/watch?v=smoke000002",
                "title": "Smoke Completed Track",
                "status": "completed",
                "output_path": str(fake_downloads / "test_track_1.mp3"),
                "saved_filepath": str(fake_downloads / "test_track_1.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "finished",
                "progress": 100.0,
                "status_note": "封面未嵌入",
            },
            {
                "id": "33333333444444445555555566666663",
                "url": "https://www.youtube.com/watch?v=smoke000003",
                "title": "Smoke Failed Track",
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
