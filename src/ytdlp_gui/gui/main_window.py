# -*- coding: utf-8 -*-
"""
Main GUI window - Native Windows 11 Fluent Dark Shell for Music Downloading.
Refactored for Milestone M7: Sidebar navigation, 5-page workspace, top banner, and bottom status bar.
"""

import sys
from tkinter import messagebox
from typing import Any, Dict, List, Optional, Tuple

import customtkinter as ctk

from ytdlp_gui import __version__
from ytdlp_gui.core import binary_manager
from ytdlp_gui.core.download_manager import DownloadManager, DownloadStatus
from ytdlp_gui.core.engine_service import CHECKING, DOWNLOADING, MSG_WAIT, EngineService
from ytdlp_gui.core.history_manager import HistoryRecord
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.update_checker import UpdateChecker
from ytdlp_gui.gui.components.engine_banner import EngineBanner
from ytdlp_gui.gui.components.history_view import HistoryView
from ytdlp_gui.gui.components.my_music_view import MyMusicView
from ytdlp_gui.gui.components.normalize_view import NormalizeView
from ytdlp_gui.gui.components.parser_workbench_view import ParserWorkbenchView
from ytdlp_gui.gui.components.queue_view import QueueView
from ytdlp_gui.gui.components.settings_view import SettingsView
from ytdlp_gui.gui.components.sidebar_nav import SidebarNav
from ytdlp_gui.gui.components.status_bar import StatusBar
from ytdlp_gui.gui.history_controller import HistoryController
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.main_thread_gc import MainThreadGC
from ytdlp_gui.gui.normalize_controller import NormalizeController
from ytdlp_gui.gui.settings_controller import SettingsController
from ytdlp_gui.gui.theme import COLORS, RADIUS, apply_windows_titlebar, font
from ytdlp_gui.gui.thumbnail_loader import ThumbnailLoader
from ytdlp_gui.gui.ui_event_bridge import UiEventBridge
from ytdlp_gui.gui.window_geometry import (
    compute_window_geometry,
    compute_window_position,
    get_logical_work_area,
    get_work_area_rect,
)
from ytdlp_gui.gui.workbench_controller import WorkbenchController
from ytdlp_gui.utils.logger import flush_logs, get_logger, init_logging
from ytdlp_gui.utils.notifications import init_notifications
from ytdlp_gui.utils.paths import get_resource_path


class YTDLPGUIApp:
    """Main music downloader application shell."""

    PAGE_KEYS: Tuple[str, ...] = ("parse", "queue", "library", "normalize", "history", "settings")

    def __init__(
        self,
        bootstrap_report: Optional[binary_manager.BootstrapReport] = None,
        engine: Optional[EngineService] = None,
    ):
        """With a report the engines are taken as they are and never checked (tests, self-check)."""
        init_logging()
        self.logger = get_logger(__name__)
        self._check_engines = bootstrap_report is None

        self.settings_manager = SettingsManager()
        self.engine = engine or EngineService(
            downloads_dir=lambda: self.settings_manager.get("output_directory") or ""
        )
        self._shown_engine_report: Optional[binary_manager.BootstrapReport] = None
        ctk.set_appearance_mode("dark")
        # The theme is fixed, so looking for a theme change 33 times a second is wasted work
        ctk.AppearanceModeTracker.update_loop_interval = 5000
        self.settings_manager.enable_background_saving()

        self.download_manager = DownloadManager(self.settings_manager)
        self.download_manager.enable_background_saving()
        self.update_checker = UpdateChecker(self.settings_manager)
        self.thumbnail_loader = ThumbnailLoader(
            proxies_provider=self._get_proxies,
        )
        self.workbench_controller = WorkbenchController(
            download_manager=self.download_manager,
            settings_manager=self.settings_manager,
        )
        self.settings_controller = SettingsController(
            settings_manager=self.settings_manager,
            download_manager=self.download_manager,
            update_checker=self.update_checker,
            workbench_controller=self.workbench_controller,
            bootstrap=self.engine.repair,
            engine_status=self.engine.status_dict,
        )
        self.download_manager.engine_gate = lambda: self.engine.can_download
        self.download_manager.parse_gate = lambda: self.engine.can_parse
        self.workbench_controller.engine_ready = lambda: self.engine.can_parse
        self.workbench_controller.engine_wait_text = self._engine_wait_text
        binary_manager.on_engine_failure = self.engine.report_broken
        if bootstrap_report is not None:
            self.engine.adopt(bootstrap_report)
        self.engine.add_listener(self.download_manager.on_engine_changed)
        self._latest_update_info: Optional[dict] = None
        self._update_banner_dismissed = False
        self._last_completed_count = 0
        self._last_finished_count = 0
        self.current_page = "parse"

        self.root = ctk.CTk()
        self._gc = MainThreadGC(self.root)
        self.root.title("音樂下載工具")
        self.root.configure(fg_color=COLORS["bg_canvas"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # Apply geometry clamped to logical work area
        self._apply_initial_geometry()

        # Build UI layout
        self._setup_ui()

        # Connect UI event bridge before starting download manager
        self.bridge = UiEventBridge(self.root, self.download_manager, interval_ms=250)
        self._unsub_bridge = self.bridge.subscribe(self._on_bridge_events)

        # Proactively read initial counts and statuses
        self._update_all_states()

        # Window lifecycle and scheduled tasks
        self.root.bind("<FocusIn>", self._on_window_focus)
        self.root.after(0, self.download_manager.start)
        self.root.after(50, lambda: apply_windows_titlebar(self.root))
        self.root.after(200, self._set_window_icon)
        if self._check_engines:
            # The window is drawn first; the check itself never runs on this thread
            self.root.after(100, self.engine.start)
        self.root.after(1500, self._start_background_update_check)

        self.notification_manager = init_notifications(self.root)
        self.notification_manager.enable_notifications(
            self.settings_manager.get("notification_enabled", True)
        )

    def _apply_initial_geometry(self) -> None:
        scaling = 1.0
        try:
            scaling = ctk.ScalingTracker.get_window_scaling(self.root)
        except Exception:
            scaling = 1.0
        if not scaling or scaling <= 0:
            scaling = 1.0

        work_rect = get_work_area_rect()
        work_area = get_logical_work_area(scaling)
        if work_area and work_rect:
            geom = compute_window_geometry(work_area[0], work_area[1])
            x, y = compute_window_position(work_rect, geom.width, geom.height, scaling)
            self.root.geometry(f"{geom.width}x{geom.height}+{x}+{y}")
        else:
            geom = compute_window_geometry(0, 0)
            self.root.geometry(f"{geom.width}x{geom.height}")

        self.root.minsize(geom.min_width, geom.min_height)

    def _setup_ui(self) -> None:
        # Layout: Row 0 is workspace (sidebar + content), Row 1 is status bar (full width)
        self.root.grid_columnconfigure(0, weight=0)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        self.root.grid_rowconfigure(1, weight=0)

        # 1. Left sidebar
        self.sidebar = SidebarNav(self.root, on_select=self.show_page)
        self.sidebar.grid(row=0, column=0, sticky="nsew")

        # 2. Main content container
        self.content_frame = ctk.CTkFrame(self.root, fg_color="transparent")
        self.content_frame.grid(row=0, column=1, sticky="nsew", padx=20, pady=16)
        self.content_frame.grid_columnconfigure(0, weight=1)
        self.content_frame.grid_rowconfigure(0, weight=0)  # Engine and update banners
        self.content_frame.grid_rowconfigure(1, weight=1)  # Active page view

        self.banner_box = ctk.CTkFrame(self.content_frame, fg_color="transparent", height=0)
        self.banner_box.grid_columnconfigure(0, weight=1)
        self.engine_banner = EngineBanner(
            self.banner_box,
            on_retry=self.engine.retry,
            on_cancel=self.engine.cancel_download,
            on_open_settings=lambda: self.show_page("settings"),
        )

        # App update banner (hidden initially)
        self.update_banner = ctk.CTkFrame(
            self.banner_box,
            fg_color=COLORS["brand_subtle"],
            border_width=1,
            border_color=COLORS["brand_accent"],
            corner_radius=RADIUS["panel"],
        )
        self.update_banner.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            self.update_banner,
            text="",
            image=get_icon("info", size=18, variant="brand"),
        ).grid(row=0, column=0, padx=(16, 10), pady=12)

        self.update_banner_lbl = ctk.CTkLabel(
            self.update_banner,
            text="",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.update_banner_lbl.grid(row=0, column=1, pady=12, sticky="w")

        banner_buttons = ctk.CTkFrame(self.update_banner, fg_color="transparent")
        banner_buttons.grid(row=0, column=2, padx=14, pady=10, sticky="e")

        self.update_action_btn = ctk.CTkButton(
            banner_buttons,
            text="前往更新",
            height=44,
            width=108,
            font=font(15, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._open_update_settings,
        )
        self.update_action_btn.is_primary_action = True
        self.update_action_btn.pack(side="left", padx=(0, 8))

        self.update_banner_dismiss_btn = ctk.CTkButton(
            banner_buttons,
            text="稍後提醒",
            height=38,
            width=92,
            font=font(15),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._dismiss_update_banner,
        )
        self.update_banner_dismiss_btn.pack(side="left")

        # 3. Page views (only one gridded at a time)
        self.library_view = MyMusicView(
            self.content_frame,
            settings_manager=self.settings_manager,
            on_count_changed=self._update_library_badge,
        )

        self.normalize_controller = NormalizeController(
            settings_manager=self.settings_manager,
            default_folder=self.library_view.get_current_folder,
        )
        self.settings_controller.extra_update_warning = lambda: (
            "注意：正在調整音樂的音量，更新時會停止，已調整的歌曲會保留結果。"
            if self.normalize_controller.is_writing
            else ""
        )
        self.normalize_view = NormalizeView(
            self.content_frame,
            controller=self.normalize_controller,
        )

        self.history_controller = HistoryController(self.download_manager.history_manager)
        self.history_view = HistoryView(
            self.content_frame,
            controller=self.history_controller,
            on_download_again=self._download_again,
        )

        self.parse_view = ParserWorkbenchView(
            self.content_frame,
            controller=self.workbench_controller,
            thumbnail_loader=self.thumbnail_loader,
            settings_manager=self.settings_manager,
            download_manager=self.download_manager,
            on_open_settings=lambda: self.show_page("settings"),
            on_show_queue_page=lambda: self.show_page("queue"),
        )

        self.queue_view = QueueView(
            self.content_frame,
            download_manager=self.download_manager,
            thumbnail_loader=self.thumbnail_loader,
            on_go_to_parse=lambda: self.show_page("parse"),
        )

        self.settings_view = SettingsView(
            self.content_frame,
            controller=self.settings_controller,
            settings_manager=self.settings_manager,
            download_manager=self.download_manager,
            on_path_changed=self._on_save_path_changed,
            on_engine_repaired=self._on_engine_repaired,
            on_exit_for_update=self._exit_for_update,
            on_update_checked=self._on_manual_update_checked,
        )

        # 4. Bottom status bar
        self.status_bar = StatusBar(
            self.root,
            on_cookie_click=lambda: self.show_page("settings"),
        )
        self.status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")

        # Setup convenience references for smoke tests
        self.nav_parse = self.sidebar.nav_buttons["parse"]
        self.nav_queue = self.sidebar.nav_buttons["queue"]
        self.nav_library = self.sidebar.nav_buttons["library"]
        self.nav_normalize = self.sidebar.nav_buttons["normalize"]
        self.nav_history = self.sidebar.nav_buttons["history"]
        self.nav_settings = self.sidebar.nav_buttons["settings"]
        self.cookie_lamp = self.status_bar.cookie_lamp
        self.dismiss_btn = self.update_banner_dismiss_btn
        self.action_btn = self.update_action_btn

        # Initial page display
        self.show_page("parse")

    def show_page(self, key: str) -> None:
        """Switch active view to one of the primary destinations."""
        if key not in self.PAGE_KEYS:
            return
        self.logger.info("[UI] 切換分頁: %s", key)
        self.current_page = key

        pages: Dict[str, Any] = {
            "parse": self.parse_view,
            "queue": self.queue_view,
            "library": self.library_view,
            "normalize": self.normalize_view,
            "history": self.history_view,
            "settings": self.settings_view,
        }

        for page_k, page_widget in pages.items():
            page_widget.set_shown(page_k == key)
            if page_k == key:
                page_widget.grid(row=1, column=0, sticky="nsew")
            else:
                page_widget.grid_remove()

        self.sidebar.select(key)

        if key == "queue":
            snapshot = self.download_manager.get_snapshot()
            self.queue_view.refresh(snapshot)
        elif key == "parse":
            self.parse_view.sync_preferences()
            snapshot = self.download_manager.get_snapshot()
            self.parse_view.refresh_queue(snapshot)
        elif key == "library":
            self.library_view.refresh_list()
        elif key == "normalize":
            self.normalize_view.on_show()
        elif key == "history":
            self.history_view.on_show()
        elif key == "settings":
            self.download_manager.refresh_cookie_status()
            self.status_bar.set_cookie(self.download_manager.get_cookie_status())
            self.settings_view.on_show()

    def get_smoke_targets(self, page_key: str) -> Dict[str, Any]:
        """
        Return dictionary of named widgets that must be mapped and inside bounds
        for layout smoke verification.
        """
        targets: Dict[str, Any] = {
            "sidebar": self.sidebar,
            "status_bar": self.status_bar,
            "cookie_lamp": self.status_bar.cookie_lamp,
            "nav_parse": self.sidebar.nav_buttons["parse"],
            "nav_queue": self.sidebar.nav_buttons["queue"],
            "nav_library": self.sidebar.nav_buttons["library"],
            "nav_normalize": self.sidebar.nav_buttons["normalize"],
            "nav_history": self.sidebar.nav_buttons["history"],
            "nav_settings": self.sidebar.nav_buttons["settings"],
        }
        if page_key == "parse":
            targets.update(self.parse_view.get_smoke_targets())
        elif page_key == "queue":
            targets.update(self.queue_view.get_smoke_targets())
        elif page_key == "library":
            targets.update(self.library_view.get_smoke_targets())
        elif page_key == "normalize":
            targets.update(self.normalize_view.get_smoke_targets())
        elif page_key == "history":
            targets.update(self.history_view.get_smoke_targets())
        elif page_key == "settings":
            targets.update(self.settings_view.get_smoke_targets())
        return targets

    def _get_proxies(self) -> Optional[dict]:
        if self.settings_manager.get("proxy_enabled", False):
            url = str(self.settings_manager.get("proxy_url", "") or "").strip()
            if url:
                return {"http": url, "https": url}
        return None

    def _update_library_badge(self, count: int) -> None:
        try:
            self.sidebar.set_badge("library", count)
        except Exception:
            pass

    def _update_all_states(self) -> None:
        """Synchronously query and refresh queue stats, cookie lamp, and engine state."""
        try:
            snapshot = self.download_manager.get_snapshot()
            pending_active = sum(
                1
                for item in snapshot
                if item.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING)
            )
            completed = sum(
                1 for item in snapshot if item.status == DownloadStatus.COMPLETED
            )
            failed = sum(
                1 for item in snapshot if item.status == DownloadStatus.FAILED
            )

            self.sidebar.set_badge("queue", pending_active)
            self._last_completed_count = completed

            # Update live queue panel in parse workbench and full queue view
            self.parse_view.refresh_queue(snapshot)
            self.queue_view.refresh(snapshot)

            # Update engine status
            self._sync_engine()

            # Update cookie lamp
            self.status_bar.set_cookie(self.download_manager.get_cookie_status())
        except Exception as exc:
            self.logger.warning("初始狀態讀取失敗: %s", exc)

    def _on_bridge_events(self, events: List[Tuple[str, str]]) -> None:
        """Periodic batch handler invoked on Tk main thread via UiEventBridge."""
        try:
            snapshot = self.download_manager.get_snapshot()
            pending_active = sum(
                1
                for item in snapshot
                if item.status in (DownloadStatus.PENDING, DownloadStatus.DOWNLOADING)
            )
            completed = sum(
                1 for item in snapshot if item.status == DownloadStatus.COMPLETED
            )
            failed = sum(
                1 for item in snapshot if item.status == DownloadStatus.FAILED
            )

            self.sidebar.set_badge("queue", pending_active)

            # Update live queue panel in parse workbench when parse page is visible
            if self.current_page == "parse":
                self.parse_view.refresh_queue(snapshot)

            # Update full queue view only when queue page is visible
            if self.current_page == "queue":
                self.queue_view.refresh(snapshot)

            # If completed tasks increased, refresh library so resumed songs show up
            if completed > self._last_completed_count:
                self.library_view.refresh_list()
            if self.current_page == "history" and completed + failed != self._last_finished_count:
                self.history_controller.refresh()
            self._last_completed_count = completed
            self._last_finished_count = completed + failed

            if any(evt == "engine" for evt, _ in events):
                self._sync_engine()

            # Check if any event is cookie_status
            for evt, _ in events:
                if evt == "cookie_status":
                    self.status_bar.set_cookie(
                        self.download_manager.get_cookie_status()
                    )
                    break
        except Exception as exc:
            self.logger.error("處理 UI 事件批次發生錯誤: %s", exc)

    def _on_window_focus(self, event=None) -> None:
        if event and event.widget is self.root:
            self.parse_view.check_clipboard()
            self.download_manager.refresh_cookie_status()
            self.status_bar.set_cookie(self.download_manager.get_cookie_status())

    def _engine_wait_text(self) -> str:
        snap = self.engine.snapshot()
        return snap.error or MSG_WAIT

    def _sync_engine(self) -> None:
        """Show the engine state in the status bar and the banner. Main thread only."""
        snap = self.engine.snapshot()
        if snap.report is None or (not snap.can_download and snap.phase in (CHECKING, DOWNLOADING)):
            if snap.report is not None and snap.can_parse:
                self.status_bar.set_engine(snap.report)
            self.status_bar.set_engine_busy(ytdlp_ready=snap.can_parse)
        else:
            self.status_bar.set_engine(snap.report)
        self.engine_banner.show(snap)
        self._place_banners()
        if self.current_page == "settings" and snap.report is not self._shown_engine_report:
            self.settings_controller.refresh_engine_status()
        self._shown_engine_report = snap.report

    def _place_banners(self) -> None:
        if self.engine_banner.winfo_manager() or self.update_banner.winfo_manager():
            self.banner_box.grid(row=0, column=0, sticky="ew")
        else:
            self.banner_box.grid_remove()

    def _start_background_update_check(self) -> None:
        import threading

        def _worker():
            info = self.update_checker.check(force=False)
            try:
                self.root.after(0, lambda: self._on_background_update_checked(info))
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _show_update_banner(self, info: dict) -> None:
        latest = info.get("latest_version", "")
        self.update_banner_lbl.configure(
            text=f"發現應用程式新版本 v{latest}（目前 v{__version__}），可立即更新"
        )
        self.update_banner.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        self._place_banners()

    def _on_background_update_checked(self, info: Optional[dict]) -> None:
        if not info:
            return
        self._latest_update_info = info
        self.settings_controller.set_update_info(info)
        if info.get("available") and not self._update_banner_dismissed:
            self._show_update_banner(info)

    def _on_manual_update_checked(self, info: Optional[dict]) -> None:
        if not info:
            return
        self._latest_update_info = info
        self.settings_controller.set_update_info(info)
        if info.get("available"):
            self._update_banner_dismissed = False
            self._show_update_banner(info)
        else:
            self.update_banner.grid_remove()
            self._place_banners()

    def _dismiss_update_banner(self) -> None:
        self._update_banner_dismissed = True
        self.update_banner.grid_remove()
        self._place_banners()

    def _open_update_settings(self) -> None:
        self.show_page("settings")
        self.settings_view.focus_update_card()

    def _exit_for_update(self) -> None:
        self.logger.info("[UPDATE] 結束主程式以套用免安裝版更新")
        if hasattr(self, "bridge") and self.bridge:
            try:
                self.bridge.stop()
            except Exception:
                pass
        self._shutdown_engine()
        try:
            self.settings_view.shutdown()
        except Exception:
            pass
        try:
            self.settings_controller.shutdown()
        except Exception:
            pass
        try:
            self.notification_manager.stop()
        except Exception:
            pass
        try:
            self.workbench_controller.shutdown()
        except Exception:
            pass
        try:
            self.thumbnail_loader.shutdown()
        except Exception:
            pass
        try:
            self.parse_view.shutdown()
        except Exception:
            pass
        try:
            self.queue_view.destroy()
        except Exception:
            pass
        try:
            self.library_view.shutdown()
        except Exception:
            pass
        self._shutdown_normalize()
        try:
            self.download_manager.stop_all_downloads()
            self.settings_manager.finish_saving()
        except Exception as e:
            self.logger.warning("[UPDATE] 結束前儲存設定發生警告: %s", e)
        flush_logs()
        try:
            self._gc.stop()
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass
        sys.exit(0)

    def _shutdown_engine(self) -> None:
        try:
            binary_manager.on_engine_failure = None
            self.engine.shutdown()
        except Exception:
            pass

    def _download_again(self, record: HistoryRecord) -> None:
        """Goes through the duplicate check like every other addition; the answer is given on the first page."""
        entry = {"url": record.url, "title": record.title, "uploader": record.uploader}
        self.workbench_controller.request_entries([entry], audio_format=record.audio_format or None)
        self.show_page("parse")

    def _shutdown_normalize(self) -> None:
        try:
            self.history_view.shutdown()
        except Exception:
            pass
        try:
            self.normalize_view.shutdown()
        except Exception:
            pass
        try:
            self.normalize_controller.shutdown()
        except Exception:
            pass

    def _on_save_path_changed(self, new_path: str) -> None:
        # The settings page only accepts a folder it could write to
        self.engine.set_folder_problem("")
        self.library_view.refresh_list()

    def _on_engine_repaired(self, report: binary_manager.BootstrapReport) -> None:
        # The service already holds this report; it arrives here when the repair has finished
        self._sync_engine()

    def _set_window_icon(self) -> None:
        ico_path = get_resource_path("assets/icon.ico")
        if not ico_path.exists():
            return
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            win_large = user32.LoadImageW(None, str(ico_path), 1, 48, 48, 0x10)
            win_small = user32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x10)
            if win_large:
                user32.SendMessageW(hwnd, 0x0080, 1, win_large)
            if win_small:
                user32.SendMessageW(hwnd, 0x0080, 0, win_small)
        except Exception:
            pass

    def on_closing(self) -> None:
        try:
            active_downloads = len(
                [
                    item
                    for item in self.download_manager.get_queue()
                    if item.status.value == "downloading"
                ]
            )
            if active_downloads > 0:
                confirm = messagebox.askyesno(
                    "仍有歌曲正在下載",
                    f"目前還有 {active_downloads} 首歌曲正在下載中。\n確定要停止下載並關閉視窗嗎？未完成的下載會在下次開啟時繼續。",
                    parent=self.root,
                )
                if not confirm:
                    return
            if self.workbench_controller.unanswered_count:
                confirm = messagebox.askyesno(
                    "還有歌曲沒有加入",
                    "有歌曲正在檢查是否重複，或等您選擇要不要加入。\n確定要關閉視窗嗎？這些歌曲不會加入佇列。",
                    parent=self.root,
                )
                if not confirm:
                    return
            if self.normalize_controller.is_writing:
                confirm = messagebox.askyesno(
                    "正在調整音量",
                    "音量標準化還沒完成。\n確定要停止並關閉視窗嗎？已調整的歌曲會保留結果，其餘不受影響。",
                    parent=self.root,
                )
                if not confirm:
                    return

            if hasattr(self, "bridge") and self.bridge:
                try:
                    self.bridge.stop()
                except Exception:
                    pass

            self._shutdown_engine()
            try:
                self.settings_view.shutdown()
            except Exception:
                pass
            try:
                self.settings_controller.shutdown()
            except Exception:
                pass
            try:
                self.notification_manager.stop()
            except Exception:
                pass
            try:
                self.workbench_controller.shutdown()
            except Exception:
                pass
            try:
                self.thumbnail_loader.shutdown()
            except Exception:
                pass
            try:
                self.parse_view.shutdown()
            except Exception:
                pass
            try:
                self.queue_view.destroy()
            except Exception:
                pass
            try:
                self.library_view.shutdown()
            except Exception:
                pass
            self._shutdown_normalize()

            self.download_manager.stop_all_downloads()
            self.settings_manager.finish_saving()
            self._gc.stop()
            self.root.destroy()
        except Exception as e:
            self.logger.error("關閉視窗時發生錯誤: %s", e)
            self.root.destroy()

    def run(self) -> None:
        flush_logs()
        self.logger.info("進入主畫面 mainloop")
        self.root.mainloop()
