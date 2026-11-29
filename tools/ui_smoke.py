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

        # 4. Create fake data
        (fake_downloads / "test_track_1.mp3").write_bytes(b"DUMMY_1")
        (fake_downloads / "test_track_2.mp3").write_bytes(b"DUMMY_2")
        (fake_downloads / "test_track_3.mp3").write_bytes(b"DUMMY_3")

        queue_file = fake_data / "download_queue.json"
        fake_items = [
            {
                "id": "smoke-item-1",
                "url": "https://www.youtube.com/watch?v=smoke000001",
                "title": "Smoke Pending Track",
                "status": "pending",
                "output_path": str(fake_downloads / "smoke1.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "preparing",
                "progress": 0.0,
            },
            {
                "id": "smoke-item-2",
                "url": "https://www.youtube.com/watch?v=smoke000002",
                "title": "Smoke Completed Track",
                "status": "completed",
                "output_path": str(fake_downloads / "test_track_1.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "finished",
                "progress": 100.0,
            },
            {
                "id": "smoke-item-3",
                "url": "https://www.youtube.com/watch?v=smoke000003",
                "title": "Smoke Failed Track",
                "status": "failed",
                "output_path": str(fake_downloads / "smoke3.mp3"),
                "format_info": {"format_id": "mp3_320"},
                "stage": "failed",
                "progress": 0.0,
            },
        ]
        with open(queue_file, "w", encoding="utf-8") as f:
            json.dump(fake_items, f)

        # 5. Instantiate application
        import customtkinter as ctk
        from ytdlp_gui.gui.main_window import YTDLPGUIApp
        from ytdlp_gui.gui.window_geometry import get_logical_work_area

        app = YTDLPGUIApp()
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
