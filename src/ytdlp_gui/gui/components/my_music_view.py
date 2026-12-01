# -*- coding: utf-8 -*-
"""
My Music View - Windows 11 Fluent dark file list for downloaded audio (Milestone M10).
Zero emoji, background scanning, debounce search, batch rendering, and bottom action bar.
"""

import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from tkinter import messagebox

import customtkinter as ctk

from ytdlp_gui.gui.components.queue_card import fit_text, scaled_measure
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.library_controller import LibraryController
from ytdlp_gui.gui.library_model import SORTS, Track, describe_track
from ytdlp_gui.gui.theme import COLORS, font, mono_font
from ytdlp_gui.utils import shell_actions

FIRST_ROWS = 8
MORE_ROWS = 2


class MyMusicView(ctk.CTkFrame):
    """
    My Music workspace page: browse, filter, and inspect downloaded music files.
    """

    def __init__(
        self,
        parent: Any,
        settings_manager: Any,
        on_count_changed: Optional[Callable[[int], None]] = None,
        ask_yes_no: Optional[Callable[[str, str], bool]] = None,
        **kwargs,
    ):
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.logger = logging.getLogger(__name__)
        self.settings_manager = settings_manager
        self.on_count_changed = on_count_changed

        self.ask_yes_no = ask_yes_no or (lambda title, msg: messagebox.askyesno(title, msg, parent=self))

        self.controller = LibraryController(
            folder_provider=self.get_current_folder,
            sort=str(settings_manager.get("library_sort", "") or ""),
        )

        self.render_count: int = 0
        self._poll_timer: Optional[str] = None
        self._search_timer: Optional[str] = None
        self._batch_timer: Optional[str] = None
        # A hidden page knows its songs (the sidebar shows their number) but builds no rows
        self._shown = False
        self._rows_by_path: Dict[Path, Any] = {}
        self._more_note: Optional[Any] = None
        self._resize_timer: Optional[str] = None
        self._last_view_width: int = 0

        self._row_widgets: List[ctk.CTkFrame] = []
        self._rendered_tracks: List[Track] = []
        self._rendered_hidden_count: int = 0
        self._active_status_view: Optional[ctk.CTkFrame] = None
        self._last_folder_path: str = ""
        self._last_selected_path: Optional[Path] = None

        self._raw_notice: str = ""
        self._raw_bar_title: str = ""
        self._raw_bar_msg: str = ""

        # Font definitions
        self._title_font = font(17, bold=True)
        self._path_font = font(13)
        self._entry_font = font(14)
        self._btn_font = font(14)
        self._btn_bold_font = font(14, bold=True)
        self._row_title_font = font(15, bold=True)
        self._badge_font = mono_font(12, bold=True)
        self._meta_font = mono_font(13)
        self._note_font = font(13)
        self._empty_title_font = font(17, bold=True)
        self._empty_sub_font = font(14)

        self._setup_ui()
        self.bind("<Configure>", self._on_configure)
        self._poll_timer = self.after(100, self._poll_controller)
        self.refresh_list()

    def get_current_folder(self) -> str:
        """Read current download folder without side-effects (does not mkdir or alter settings)."""
        raw = self.settings_manager.get("output_directory")
        if raw:
            return str(raw).strip()
        return str(self.settings_manager.get_output_directory() or "").strip()

    def _get_scaling(self) -> float:
        if hasattr(self, "_get_widget_scaling"):
            try:
                return self._get_widget_scaling()
            except Exception:
                pass
        return 1.0

    def _setup_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=0)  # Top header card
        self.grid_rowconfigure(1, weight=1)  # Scrollable list
        self.grid_rowconfigure(2, weight=0)  # Bottom action bar

        # -------------------------------------------------------------------
        # 1. Top Header Card
        # -------------------------------------------------------------------
        self.header_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.header_card.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.header_card.grid_columnconfigure(0, weight=1)

        header_inner = ctk.CTkFrame(self.header_card, fg_color="transparent")
        header_inner.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        header_inner.grid_columnconfigure(0, weight=1)

        # Top row: title & path on left, action buttons on right
        top_row = ctk.CTkFrame(header_inner, fg_color="transparent")
        top_row.grid(row=0, column=0, sticky="ew")
        top_row.grid_columnconfigure(0, weight=1)

        left_info = ctk.CTkFrame(top_row, fg_color="transparent")
        left_info.grid(row=0, column=0, sticky="w")

        ctk.CTkLabel(
            left_info,
            text="我的音樂",
            font=self._title_font,
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(anchor="w")

        self.path_label = ctk.CTkLabel(
            left_info,
            text="",
            font=self._path_font,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.path_label.pack(anchor="w", pady=(2, 0))

        btns_box = ctk.CTkFrame(top_row, fg_color="transparent")
        btns_box.grid(row=0, column=1, sticky="e")

        self.open_folder_button = ctk.CTkButton(
            btns_box,
            text="開啟資料夾",
            image=get_icon("folder_open", size=16, variant="default"),
            compound="left",
            height=38,
            width=120,
            font=self._btn_bold_font,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self.open_downloads_folder,
        )
        self.open_folder_button.pack(side="left", padx=(0, 8))

        self.refresh_button = ctk.CTkButton(
            btns_box,
            text="重新整理",
            image=get_icon("refresh", size=16, variant="default"),
            compound="left",
            height=38,
            width=110,
            font=self._btn_bold_font,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_user_refresh,
        )
        self.refresh_button.pack(side="left")

        # Second row: search input and item count
        sub_row = ctk.CTkFrame(header_inner, fg_color="transparent")
        sub_row.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        sub_row.grid_columnconfigure(0, weight=1)

        search_box = ctk.CTkFrame(sub_row, fg_color="transparent")
        search_box.grid(row=0, column=0, sticky="w")

        self.search_entry = ctk.CTkEntry(
            search_box,
            placeholder_text="搜尋曲名",
            height=38,
            width=240,
            font=self._entry_font,
            fg_color=COLORS["bg_input"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
        )
        self.search_entry.pack(side="left")
        self.search_entry.bind("<KeyRelease>", self._on_search_key)

        self.sort_menu = ctk.CTkOptionMenu(
            search_box,
            values=[label for _, label in SORTS],
            height=38,
            width=124,
            font=self._btn_font,
            dropdown_font=self._btn_font,
            fg_color=COLORS["bg_elevated"],
            button_color=COLORS["bg_elevated"],
            button_hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            dropdown_fg_color=COLORS["bg_elevated"],
            dropdown_hover_color=COLORS["bg_control_hover"],
            dropdown_text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self._on_sort,
        )
        self.sort_menu.set(dict(SORTS)[self.controller.sort])
        self.sort_menu.pack(side="left", padx=(10, 0))

        self.count_label = ctk.CTkLabel(
            sub_row,
            text="",
            font=self._note_font,
            text_color=COLORS["text_secondary"],
            anchor="e",
        )
        self.count_label.grid(row=0, column=1, sticky="e")

        # Third row: notice label (hidden when empty)
        self.notice_label = ctk.CTkLabel(
            header_inner,
            text="",
            font=self._note_font,
            text_color=COLORS["danger_text"],
            anchor="w",
        )
        # Initially not gridded

        # -------------------------------------------------------------------
        # 2. Scrollable File List Container
        # -------------------------------------------------------------------
        self.list_scroll = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=COLORS["border_input"],
            scrollbar_button_hover_color=COLORS["border_hairline"],
            corner_radius=0,
        )
        self.list_scroll.grid(row=1, column=0, sticky="nsew")
        self.list_scroll.grid_columnconfigure(0, weight=1)

        # -------------------------------------------------------------------
        # 3. Bottom Action Bar (visible only when an item is selected)
        # -------------------------------------------------------------------
        self.bottom_bar = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.bottom_bar.grid_columnconfigure(0, weight=1)

        bar_inner = ctk.CTkFrame(self.bottom_bar, fg_color="transparent")
        bar_inner.grid(row=0, column=0, sticky="ew", padx=16, pady=10)
        bar_inner.grid_columnconfigure(0, weight=1)

        # Left side: title, format badge, message
        bar_left = ctk.CTkFrame(bar_inner, fg_color="transparent")
        bar_left.grid(row=0, column=0, sticky="w")

        info_line = ctk.CTkFrame(bar_left, fg_color="transparent")
        info_line.pack(anchor="w")

        self.bar_format_label = ctk.CTkLabel(
            info_line,
            text="",
            font=self._badge_font,
            text_color=COLORS["text_secondary"],
            fg_color=COLORS["bg_elevated"],
            corner_radius=4,
            width=52,
            padx=0,
            pady=2,
        )
        self.bar_format_label.pack(side="left", padx=(0, 8))

        self.bar_title_label = ctk.CTkLabel(
            info_line,
            text="",
            font=self._row_title_font,
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.bar_title_label.pack(side="left")

        self.bar_msg_label = ctk.CTkLabel(
            bar_left,
            text="",
            font=self._note_font,
            text_color=COLORS["danger_text"],
            anchor="w",
        )
        # Initially not packed

        # Right side: buttons
        self.bar_right = ctk.CTkFrame(bar_inner, fg_color="transparent")
        self.bar_right.grid(row=0, column=1, sticky="e")

        self.play_button = ctk.CTkButton(
            self.bar_right,
            text="用系統播放器開啟",
            image=get_icon("play", size=16, variant="on_accent"),
            compound="left",
            height=44,
            width=170,
            font=self._btn_bold_font,
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._on_play,
        )
        self.play_button.is_primary_action = True
        self.play_button.pack(side="left", padx=(0, 8))

        self.reveal_button = ctk.CTkButton(
            self.bar_right,
            text="開啟資料夾",
            image=get_icon("folder_open", size=16, variant="default"),
            compound="left",
            height=38,
            width=116,
            font=self._btn_font,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_reveal,
        )
        self.reveal_button.pack(side="left", padx=(0, 8))

        self.recycle_button = ctk.CTkButton(
            self.bar_right,
            text="移到回收筒",
            height=38,
            width=104,
            font=self._btn_font,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            text_color_disabled=COLORS["text_muted"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_recycle,
        )
        self.recycle_button.pack(side="left", padx=(0, 8))

        self.close_bar_button = ctk.CTkButton(
            self.bar_right,
            text="關閉",
            height=38,
            width=72,
            font=self._btn_font,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_close_bar,
        )
        self.close_bar_button.pack(side="left")

        # Initially hidden
        self.bottom_bar.grid_remove()

    def _on_configure(self, event=None) -> None:
        """Handle view resizing with debounced re-fitting of all dynamic text labels."""
        w = self.winfo_width()
        if w > 20 and w != self._last_view_width:
            self._last_view_width = w
            if self._resize_timer:
                try:
                    self.after_cancel(self._resize_timer)
                except Exception:
                    pass
            self._resize_timer = self.after(50, self._refit_all_texts)

    def _refit_all_texts(self) -> None:
        """Re-fit path, notice, bottom bar, and track rows to current pixel bounds."""
        self._resize_timer = None
        self._update_path_display()
        if self.notice_label.winfo_manager() != "":
            self._refit_notice()
        if self.controller.selected is not None:
            self._refit_bar_title()
            if self._raw_bar_msg:
                self._refit_bar_msg()

        scaling = self._get_scaling()
        for row in self._row_widgets:
            raw_t = getattr(row, "_raw_title", "")
            if raw_t and hasattr(row, "_title_label"):
                row_w = row.winfo_width()
                if row_w <= 20:
                    row_w = max(100, self.list_scroll.winfo_width() - int(24 * scaling))
                avail = max(40, row_w - int(92 * scaling))
                # Showing the page again also ends up here; nothing to measure for the same width
                if getattr(row, "_fitted_for", None) == (avail, scaling):
                    continue
                row._fitted_for = (avail, scaling)
                fitted = fit_text(raw_t, avail, scaled_measure(row, self._row_title_font))
                if row._title_label.cget("text") != fitted:
                    row._title_label.configure(text=fitted)
                # The name of a playlist folder can be long
                meta = fit_text(row._raw_meta, avail, scaled_measure(row, self._meta_font))
                if row._meta_label.cget("text") != meta:
                    row._meta_label.configure(text=meta)

    def _update_path_display(self) -> None:
        """Update and truncate path display text according to available width."""
        raw_path = self.get_current_folder()
        if raw_path != self._last_folder_path:
            self._last_folder_path = raw_path
            self._clear_notice()

        if not raw_path:
            self.path_label.configure(text="")
            return

        scaling = self._get_scaling()
        card_w = self.header_card.winfo_width()
        if card_w <= 20:
            card_w = max(100, self.winfo_width() - int(40 * scaling))
        avail_px = max(50, card_w - int(290 * scaling))
        measure_fn = scaled_measure(self.header_card, self._path_font)
        truncated = fit_text(raw_path, avail_px, measure_fn)
        self.path_label.configure(text=truncated or raw_path)

    def _show_notice(self, text: str) -> None:
        """Display single-line error notice in header card."""
        self._raw_notice = text
        self._refit_notice()
        self.notice_label.grid(row=2, column=0, sticky="ew", pady=(6, 0))

    def _clear_notice(self) -> None:
        """Clear notice message and collapse its vertical space."""
        self._raw_notice = ""
        self.notice_label.configure(text="")
        if self.notice_label.winfo_manager() != "":
            self.notice_label.grid_remove()

    def _refit_notice(self) -> None:
        if not self._raw_notice:
            return
        scaling = self._get_scaling()
        card_w = self.header_card.winfo_width()
        if card_w <= 20:
            card_w = max(100, self.winfo_width() - int(40 * scaling))
        avail = max(40, card_w - int(40 * scaling))
        measure_fn = scaled_measure(self.header_card, self._note_font)
        fitted = fit_text(self._raw_notice, avail, measure_fn)
        self.notice_label.configure(text=fitted)

    def _bar_reserved(self, scaling: float) -> int:
        """Width of everything in the bottom bar except title and message."""
        return self.bar_right.winfo_reqwidth() + int(106 * scaling)

    def _refit_bar_title(self) -> None:
        if not self._raw_bar_title:
            return
        scaling = self._get_scaling()
        bar_w = self.bottom_bar.winfo_width()
        if bar_w <= 20:
            bar_w = max(100, self.winfo_width() - int(40 * scaling))
        avail = max(40, bar_w - self._bar_reserved(scaling))
        measure_fn = scaled_measure(self.bottom_bar, self._row_title_font)
        fitted = fit_text(self._raw_bar_title, avail, measure_fn)
        self.bar_title_label.configure(text=fitted)

    def _show_bar_msg(self, text: str) -> None:
        self._raw_bar_msg = text
        self._refit_bar_msg()
        if not self.bar_msg_label.winfo_manager():
            self.bar_msg_label.pack(anchor="w", pady=(2, 0))

    def _clear_bar_msg(self) -> None:
        self._raw_bar_msg = ""
        self.bar_msg_label.configure(text="")
        if self.bar_msg_label.winfo_manager():
            self.bar_msg_label.pack_forget()

    def _refit_bar_msg(self) -> None:
        if not self._raw_bar_msg:
            return
        scaling = self._get_scaling()
        bar_w = self.bottom_bar.winfo_width()
        if bar_w <= 20:
            bar_w = max(100, self.winfo_width() - int(40 * scaling))
        avail = max(40, bar_w - self._bar_reserved(scaling))
        measure_fn = scaled_measure(self.bottom_bar, self._note_font)
        fitted = fit_text(self._raw_bar_msg, avail, measure_fn)
        self.bar_msg_label.configure(text=fitted)

    def _poll_controller(self) -> None:
        """Periodic timer polling background scan results from controller on main thread."""
        if getattr(self.controller, "_is_shutdown", False):
            return

        changed = self.controller.poll()
        if changed:
            self._finish_recycle()
            self.render_count += 1
            self._sync_view()
            if self.on_count_changed:
                count = self.controller.total if self.controller.phase != "error" else 0
                self.on_count_changed(count)

        self._poll_timer = self.after(100 if self._shown else 500, self._poll_controller)

    def _on_user_refresh(self) -> None:
        """Handle user clicking the Refresh button: clear notice and trigger scan."""
        self._clear_notice()
        self.refresh_list()

    def _on_search_key(self, event=None) -> None:
        """Debounce search query input by ~200ms and clear notice."""
        self._clear_notice()
        if self._search_timer:
            self.after_cancel(self._search_timer)
        self._search_timer = self.after(200, self._apply_search)

    def _apply_search(self) -> None:
        """Apply query filter to all scanned tracks and update view."""
        self._search_timer = None
        query = self.search_entry.get().strip()
        self.controller.set_query(query)
        self.render_count += 1
        self._sync_view()

    def set_shown(self, shown: bool) -> None:
        """Called by the main window when the page is switched to or away from."""
        self._shown = shown
        if shown and self._poll_timer:
            # Not only after the slow interval of a hidden page
            self.after_cancel(self._poll_timer)
            self._poll_timer = self.after(1, self._poll_controller)
        if not shown:
            # Unfinished rows are built when the page is shown again
            self._cancel_batch()

    def _cancel_batch(self) -> None:
        if self._batch_timer:
            try:
                self.after_cancel(self._batch_timer)
            except Exception:
                pass
            self._batch_timer = None

    def _sync_view(self) -> None:
        """Synchronize UI with controller state (phase, counts, rows, selection)."""
        if not self._shown:
            return
        self._update_path_display()

        # Update count label
        if self.controller.query.strip():
            self.count_label.configure(
                text=f"符合 {len(self.controller.matches)} / 共 {self.controller.total} 首"
            )
        else:
            self.count_label.configure(text=f"共 {self.controller.total} 首")

        # Mutually exclusive status display
        phase = self.controller.phase

        # 1. Error state
        if phase == "error":
            self._clear_list_scroll()
            self._show_status_box(
                title=self.controller.error or "無法讀取存檔資料夾",
                subtitle=self.controller.folder,
                is_error=True,
            )
            self._update_selection_ui()
            return

        # 2. Search has no matches (shows when folder has tracks, but query matches none)
        if self.controller.total > 0 and len(self.controller.matches) == 0:
            self._clear_list_scroll()
            self._show_status_box(
                title="沒有符合的曲目",
                subtitle="請嘗試更換關鍵字搜尋",
                is_error=False,
            )
            self._update_selection_ui()
            return

        # 3. Scanning with no prior list (or upon folder change)
        if phase == "scanning" and self.controller.total == 0:
            self._clear_list_scroll()
            self._show_status_box(
                title="正在讀取音樂資料夾...",
                subtitle="",
                is_error=False,
            )
            self._update_selection_ui()
            return

        # 4. Empty folder
        if phase == "ready" and self.controller.total == 0:
            self._clear_list_scroll()
            self._show_empty_folder_box()
            self._update_selection_ui()
            return

        # 5. List has items to render
        self._hide_status_box()
        visible = self.controller.visible
        hidden_count = self.controller.hidden_count

        same_content = (
            visible == self._rendered_tracks
            and hidden_count == self._rendered_hidden_count
            and len(self._row_widgets) == len(visible)
            or self._batch_timer is not None
            and visible == self._rendered_tracks
            and hidden_count == self._rendered_hidden_count
        )

        if same_content:
            # List contents did not change, only update selection styles
            self._update_selection_ui()
        else:
            self._render_rows(list(visible), hidden_count)

    def _render_rows(self, visible: List[Track], hidden_count: int) -> None:
        """Show these songs. Rows of songs that did not change are kept and only moved."""
        self._cancel_batch()
        if self._more_note is not None:
            self._more_note.destroy()
            self._more_note = None
        wanted = {track.path: track for track in visible}
        for path, row in list(self._rows_by_path.items()):
            if wanted.get(path) != row._track:
                del self._rows_by_path[path]
                row.destroy()
        for index, track in enumerate(visible):
            row = self._rows_by_path.get(track.path)
            if row is not None and row.grid_info().get("row") != index:
                row.grid(row=index)
        self._row_widgets = [self._rows_by_path[t.path] for t in visible if t.path in self._rows_by_path]
        self._rendered_tracks = list(visible)
        self._rendered_hidden_count = hidden_count
        self._batch_render(tracks=visible, start_idx=0, hidden_count=hidden_count)

    def _clear_list_scroll(self) -> None:
        """Cancel ongoing batch render and remove all row widgets."""
        self._cancel_batch()

        for child in self.list_scroll.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        self._row_widgets = []
        self._rows_by_path = {}
        self._more_note = None
        self._rendered_tracks = []
        self._rendered_hidden_count = 0
        self._active_status_view = None

    def _show_status_box(self, title: str, subtitle: str = "", is_error: bool = False) -> None:
        """Display centered status message box in scroll area."""
        box = ctk.CTkFrame(self.list_scroll, fg_color="transparent")
        box.grid(row=0, column=0, sticky="ew", pady=48)
        self._active_status_view = box

        icon_variant = "danger" if is_error else "muted"
        ctk.CTkLabel(
            box,
            text="",
            image=get_icon("info" if is_error else "music", size=36, variant=icon_variant),
        ).pack(pady=(0, 10))

        color = COLORS["danger_text"] if is_error else COLORS["text_secondary"]
        ctk.CTkLabel(
            box,
            text=title,
            font=self._empty_title_font,
            text_color=color,
        ).pack()

        if subtitle:
            scaling = self._get_scaling()
            sc_w = self.list_scroll.winfo_width()
            if sc_w <= 20:
                sc_w = max(100, self.winfo_width() - int(40 * scaling))
            avail = max(40, sc_w - int(60 * scaling))
            measure_fn = scaled_measure(self.list_scroll, self._empty_sub_font)
            fitted_sub = fit_text(subtitle, avail, measure_fn)
            ctk.CTkLabel(
                box,
                text=fitted_sub,
                font=self._empty_sub_font,
                text_color=COLORS["text_muted"],
            ).pack(pady=(6, 0))

    def _show_empty_folder_box(self) -> None:
        """Display empty folder hint box."""
        box = ctk.CTkFrame(self.list_scroll, fg_color="transparent")
        box.grid(row=0, column=0, sticky="ew", pady=48)
        self._active_status_view = box

        ctk.CTkLabel(
            box,
            text="",
            image=get_icon("music", size=38, variant="muted"),
        ).pack(pady=(0, 12))

        ctk.CTkLabel(
            box,
            text="目前尚無已下載的音樂",
            font=self._empty_title_font,
            text_color=COLORS["text_primary"],
        ).pack()

        ctk.CTkLabel(
            box,
            text="到「網址解析」頁加入下載",
            font=self._empty_sub_font,
            text_color=COLORS["text_secondary"],
        ).pack(pady=(6, 0))

    def _hide_status_box(self) -> None:
        if self._active_status_view is not None:
            try:
                self._active_status_view.destroy()
            except Exception:
                pass
            self._active_status_view = None

    def _batch_render(self, tracks: List[Track], start_idx: int, hidden_count: int) -> None:
        """Build the missing rows: what fits on the screen at once, the rest a few at a time."""
        self._batch_timer = None
        budget = FIRST_ROWS if start_idx == 0 else MORE_ROWS
        end_idx = start_idx
        while end_idx < len(tracks) and budget > 0:
            track = tracks[end_idx]
            if track.path not in self._rows_by_path:
                self._rows_by_path[track.path] = self._create_row(end_idx, track)
                budget -= 1
            end_idx += 1
        self._row_widgets = [self._rows_by_path[t.path] for t in tracks if t.path in self._rows_by_path]

        if end_idx < len(tracks):
            self._batch_timer = self.after(
                10,
                lambda: self._batch_render(tracks, end_idx, hidden_count),
            )
        else:
            if hidden_count > 0:
                note_box = ctk.CTkFrame(self.list_scroll, fg_color="transparent")
                self._more_note = note_box
                note_box.grid(row=len(tracks), column=0, sticky="ew", pady=(12, 16))
                ctk.CTkLabel(
                    note_box,
                    text=f"僅顯示前 100 首，請用搜尋縮小範圍（另有 {hidden_count} 首）",
                    font=self._note_font,
                    text_color=COLORS["text_muted"],
                    anchor="center",
                ).pack()
            self._update_selection_ui()

    def _create_row(self, row_idx: int, track: Track) -> ctk.CTkFrame:
        """Create a single track row widget."""
        is_selected = (
            self.controller.selected is not None
            and self.controller.selected.path == track.path
        )
        bg = COLORS["brand_subtle"] if is_selected else COLORS["bg_surface"]
        border = COLORS["brand_accent"] if is_selected else COLORS["border_hairline"]

        row = ctk.CTkFrame(
            self.list_scroll,
            fg_color=bg,
            border_width=1,
            border_color=border,
            corner_radius=12,
            height=48,
        )
        row.grid(row=row_idx, column=0, sticky="ew", pady=(0, 8), padx=(0, 4))
        row.grid_columnconfigure(1, weight=1)

        row._track = track
        row._raw_title = track.name

        badge_fg = COLORS["brand_subtle"] if is_selected else COLORS["bg_elevated"]
        badge_txt = COLORS["text_primary"] if is_selected else COLORS["text_secondary"]
        format_badge = ctk.CTkLabel(
            row,
            text=track.format_label,
            font=self._badge_font,
            text_color=badge_txt,
            fg_color=badge_fg,
            corner_radius=4,
            width=52,
            padx=0,
            pady=4,
        )
        format_badge.grid(row=0, column=0, padx=(14, 10), pady=10, sticky="w")
        row._format_label = format_badge

        info_box = ctk.CTkFrame(row, fg_color="transparent")
        info_box.grid(row=0, column=1, sticky="ew", pady=8, padx=(0, 16))
        info_box.grid_columnconfigure(0, weight=1)

        scaling = self._get_scaling()
        row_w = self.list_scroll.winfo_width()
        if row_w <= 20:
            row_w = max(100, self.winfo_width() - int(40 * scaling))
        avail_title = max(40, row_w - int(92 * scaling))
        measure_fn = scaled_measure(row, self._row_title_font)
        fitted_title = fit_text(track.name, avail_title, measure_fn)

        title_lbl = ctk.CTkLabel(
            info_box,
            text=fitted_title,
            font=self._row_title_font,
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        title_lbl.pack(anchor="w")
        row._title_label = title_lbl

        meta_txt = describe_track(track)
        meta_color = COLORS["text_primary"] if is_selected else COLORS["text_secondary"]
        row._raw_meta = meta_txt
        meta_lbl = ctk.CTkLabel(
            info_box,
            text=fit_text(meta_txt, avail_title, scaled_measure(row, self._meta_font)),
            font=self._meta_font,
            text_color=meta_color,
            anchor="w",
        )
        meta_lbl.pack(anchor="w", pady=(2, 0))
        row._meta_label = meta_lbl

        # Bind click recursively to all widgets in row (including CTk inner _label / _canvas)
        def _bind_all(w: Any) -> None:
            w.bind("<Button-1>", lambda e, p=track.path: self._on_row_clicked(p))
            if hasattr(w, "_label") and w._label:
                w._label.bind("<Button-1>", lambda e, p=track.path: self._on_row_clicked(p))
            if hasattr(w, "_canvas") and w._canvas:
                w._canvas.bind("<Button-1>", lambda e, p=track.path: self._on_row_clicked(p))
            for ch in getattr(w, "winfo_children", lambda: [])():
                _bind_all(ch)

        _bind_all(row)
        return row

    def _on_row_clicked(self, path: Path) -> None:
        """Row selection handler."""
        self._clear_notice()
        self.controller.select(path)
        self._update_selection_ui()

    def _update_selection_ui(self) -> None:
        """Update visual highlight of rows and bottom bar visibility."""
        sel = self.controller.selected
        cur_sel_path = sel.path if sel else None

        if cur_sel_path != self._last_selected_path:
            self._clear_bar_msg()
            self._last_selected_path = cur_sel_path

        for row in self._row_widgets:
            t = getattr(row, "_track", None)
            if t is None:
                continue
            is_sel = (sel is not None and t.path == sel.path)
            if is_sel:
                row.configure(
                    fg_color=COLORS["brand_subtle"],
                    border_color=COLORS["brand_accent"],
                )
                if hasattr(row, "_title_label"):
                    row._title_label.configure(text_color=COLORS["text_primary"])
                if hasattr(row, "_meta_label"):
                    row._meta_label.configure(text_color=COLORS["text_primary"])
                if hasattr(row, "_format_label"):
                    row._format_label.configure(
                        fg_color=COLORS["brand_subtle"],
                        text_color=COLORS["text_primary"],
                    )
            else:
                row.configure(
                    fg_color=COLORS["bg_surface"],
                    border_color=COLORS["border_hairline"],
                )
                if hasattr(row, "_title_label"):
                    row._title_label.configure(text_color=COLORS["text_primary"])
                if hasattr(row, "_meta_label"):
                    row._meta_label.configure(text_color=COLORS["text_secondary"])
                if hasattr(row, "_format_label"):
                    row._format_label.configure(
                        fg_color=COLORS["bg_elevated"],
                        text_color=COLORS["text_secondary"],
                    )

        if sel is None:
            self.bottom_bar.grid_remove()
        else:
            self.bottom_bar.grid(row=2, column=0, sticky="ew", pady=(10, 0))
            self._raw_bar_title = sel.name
            self.bar_format_label.configure(text=sel.format_label)
            self._refit_bar_title()
            if self._raw_bar_msg:
                self._refit_bar_msg()

    def _on_play(self) -> None:
        """Handle '用系統播放器開啟' action."""
        track = self.controller.selected
        if not track:
            return

        if not track.path.exists():
            self._show_notice("找不到檔案，清單已重新整理")
            self.refresh_list()
            return

        ok, msg = shell_actions.open_file(track.path)
        if not ok:
            self._show_bar_msg(msg or "找不到可開啟這個檔案的程式")
        else:
            self._clear_bar_msg()

    def _on_reveal(self) -> None:
        """Handle '開啟所在資料夾' action."""
        track = self.controller.selected
        if not track:
            return

        ok, msg = shell_actions.reveal_file(track.path)
        if not ok and msg:
            self._show_bar_msg(msg)

    def _on_sort(self, label: str) -> None:
        key = next((k for k, text in SORTS if text == label), SORTS[0][0])
        self._clear_notice()
        self.controller.set_sort(key)
        self.settings_manager.set("library_sort", key)
        self.settings_manager.save_settings()
        self._sync_view()

    def _on_recycle(self) -> None:
        """One song, after showing its full name. Nothing here can delete a file for good."""
        track = self.controller.selected
        if not track or self.controller.recycling:
            return
        self._clear_notice()
        place = f"資料夾：{track.folder}\n" if track.folder else ""
        question = f"要把這首歌移到資源回收筒嗎？\n\n{track.path.name}\n{place}\n需要時可以從資源回收筒還原。"
        if self.ask_yes_no("移到資源回收筒", question) and self.controller.recycle(track):
            self.recycle_button.configure(state="disabled")

    def _finish_recycle(self) -> None:
        result = self.controller.pop_recycled()
        if result is None:
            return
        self.recycle_button.configure(state="normal")
        track, moved, message = result
        if moved:
            selected = self.controller.selected
            if selected is not None and selected.path == track.path:
                self.controller.clear_selection()
        else:
            self._show_notice(f"{track.name}：{message}")
        self.refresh_list()
        self._update_selection_ui()

    def _on_close_bar(self) -> None:
        """Handle '關閉' action to dismiss bottom action bar and clear selection."""
        self.controller.clear_selection()
        self._update_selection_ui()

    def open_downloads_folder(self) -> None:
        """Open downloads folder in system file manager."""
        out_dir = self.get_current_folder()
        ok, msg = shell_actions.open_folder(out_dir)
        if not ok and msg:
            self._show_notice(msg)

    def refresh_list(self) -> int:
        """Trigger background library refresh and immediately sync UI state."""
        self.controller.refresh()
        self._sync_view()
        return self.controller.total

    def get_smoke_targets(self) -> Dict[str, Any]:
        """Expose named widgets for smoke test verification."""
        targets: Dict[str, Any] = {
            "library_header": self.header_card,
            "search_entry": self.search_entry,
            "sort_menu": self.sort_menu,
            "refresh_button": self.refresh_button,
            "open_folder_button": self.open_folder_button,
            "library_list": self.list_scroll,
        }

        for idx, row in enumerate(self._row_widgets[:3], start=1):
            targets[f"track_row_{idx}"] = row

        if self.controller.selected is not None and self.bottom_bar.winfo_manager() != "":
            targets["track_bar"] = self.bottom_bar
            targets["play_button"] = self.play_button
            targets["reveal_button"] = self.reveal_button
            targets["recycle_button"] = self.recycle_button
            targets["close_bar_button"] = self.close_bar_button

        return targets

    def shutdown(self) -> None:
        """Cancel timers and shut down controller."""
        if self._poll_timer:
            try:
                self.after_cancel(self._poll_timer)
            except Exception:
                pass
            self._poll_timer = None

        if self._search_timer:
            try:
                self.after_cancel(self._search_timer)
            except Exception:
                pass
            self._search_timer = None

        if self._batch_timer:
            try:
                self.after_cancel(self._batch_timer)
            except Exception:
                pass
            self._batch_timer = None

        if self._resize_timer:
            try:
                self.after_cancel(self._resize_timer)
            except Exception:
                pass
            self._resize_timer = None

        self.controller.shutdown()

    def destroy(self) -> None:
        """Cancel timers upon widget destruction."""
        self.shutdown()
        super().destroy()
