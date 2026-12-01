# -*- coding: utf-8 -*-
"""
Parser Workbench View - Unified search, URL parsing, candidate preview, and live queue panel.
Replaces legacy MusicSearchView (Milestone M8).
"""

import logging
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import customtkinter as ctk
from PIL import ImageOps

from ytdlp_gui.core.audio_formats import DEFAULT_AUDIO_FORMAT, get_audio_format
from ytdlp_gui.gui.components.batch_dialog import BatchDialog
from ytdlp_gui.gui.components.edit_song_dialog import EditSongDialog
from ytdlp_gui.gui.components.queue_card import fit_text, scaled_measure
from ytdlp_gui.gui.components.queue_panel import QueuePanel
from ytdlp_gui.gui.icons import get_icon, get_placeholder_thumb
from ytdlp_gui.gui.theme import COLORS, font, mono_font
from ytdlp_gui.gui.workbench_controller import clipboard_prompt_candidate

logger = logging.getLogger(__name__)

CHECKING_TEXT = "正在檢查是否重複…"
PROMPT_LOCK_S = 0.6


def compute_preview_height(available_height: int, has_candidates: bool) -> int:
    """
    Compute logical preview thumbnail height based on available left panel height.
    Preserves at least 3 candidate rows (3 * 42 = 126px) when candidates are present.
    Clamped to range [80, 180] logical pixels.
    """
    min_h = 80
    max_h = 180
    if has_candidates:
        # Base overhead (~270px) + candidate reserve (3 * 42 = 126px) = 396px
        target = available_height - 396
    else:
        # Base overhead without candidates (~260px)
        target = available_height - 260

    if target < min_h:
        return min_h
    if target > max_h:
        return max_h
    return int(target)


class ParserWorkbenchView(ctk.CTkFrame):
    """Integrated YouTube parser workbench and live queue workspace view."""

    is_legacy_view = False

    def __init__(
        self,
        parent: Any,
        controller: Any,
        thumbnail_loader: Any,
        settings_manager: Any,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_show_queue_page: Optional[Callable[[], None]] = None,
        queue_panel_factory: Optional[Callable] = None,
        download_manager: Optional[Any] = None,
        **kwargs,
    ):
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.controller = controller
        self.thumbnail_loader = thumbnail_loader
        self.settings_manager = settings_manager
        self.on_open_settings = on_open_settings or (lambda: None)
        self.on_show_queue_page = on_show_queue_page or (lambda: None)

        self._poll_job: Optional[str] = None
        self._pending_clipboard_url: str = ""
        self._seen_clipboard_urls: Set[str] = set()
        self._preview_thumb_url: str = ""
        self._candidate_rows: List[ctk.CTkFrame] = []
        self._candidate_checks: List[ctk.CTkCheckBox] = []
        self._last_candidate_ids: List[str] = []
        self.candidate_rebuild_count: int = 0
        self._format_buttons: Dict[str, ctk.CTkButton] = {}
        self._selected_format_key: str = "mp3_320"
        self._current_preview_height: int = 0
        self._current_preview_width: int = 0
        self._last_preview_pil: Any = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        # -------------------------------------------------------------------
        # 1. Top Parse Bar (Card style, ~68px high)
        # -------------------------------------------------------------------
        self.parse_bar = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
            height=68,
        )
        self.parse_bar.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.parse_bar.grid_columnconfigure(0, weight=1)

        bar_inner = ctk.CTkFrame(self.parse_bar, fg_color="transparent")
        bar_inner.grid(row=0, column=0, sticky="nsew", padx=14, pady=12)
        bar_inner.grid_columnconfigure(0, weight=1)

        self.url_entry = ctk.CTkEntry(
            bar_inner,
            placeholder_text="貼上 YouTube 網址，或輸入歌名、歌手",
            font=font(14),
            height=44,
            fg_color=COLORS["bg_input"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
        )
        self.url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.url_entry.bind("<Return>", lambda e: self._on_parse_clicked())
        self.url_entry.bind("<Control-a>", self._on_select_all)
        self.url_entry.bind("<Control-A>", self._on_select_all)

        self.parse_button = ctk.CTkButton(
            bar_inner,
            text="解析",
            height=44,
            width=96,
            font=font(14, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._on_parse_clicked,
        )
        self.parse_button.is_primary_action = True
        self.parse_button.grid(row=0, column=1, sticky="e", padx=(0, 8))

        self.batch_button = ctk.CTkButton(
            bar_inner,
            text="批次匯入",
            height=38,
            width=100,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self._on_open_batch_dialog,
        )
        self.batch_button.grid(row=0, column=2, sticky="e")

        # -------------------------------------------------------------------
        # 2. Clipboard Banner (hidden initially)
        # -------------------------------------------------------------------
        self.clipboard_banner = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=8,
            height=44,
        )
        self.clipboard_banner.grid_columnconfigure(1, weight=1)

        self.clip_info_icon = ctk.CTkLabel(
            self.clipboard_banner,
            text="",
            image=get_icon("link", size=16, variant="default"),
        )
        self.clip_info_icon.grid(row=0, column=0, padx=(12, 8), pady=6)

        self.clip_text_label = ctk.CTkLabel(
            self.clipboard_banner,
            text="",
            font=font(13),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.clip_text_label.grid(row=0, column=1, sticky="w", pady=6)

        clip_btns = ctk.CTkFrame(self.clipboard_banner, fg_color="transparent")
        clip_btns.grid(row=0, column=2, padx=10, pady=4, sticky="e")

        self.clip_paste_btn = ctk.CTkButton(
            clip_btns,
            text="一鍵貼上並解析",
            height=38,
            width=124,
            font=font(13, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._on_clipboard_accept,
        )
        self.clip_paste_btn.pack(side="left", padx=(0, 8))

        self.clip_dismiss_btn = ctk.CTkButton(
            clip_btns,
            text="略過",
            height=38,
            width=64,
            font=font(13),
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_secondary"],
            corner_radius=8,
            command=self._on_clipboard_dismiss,
        )
        self.clip_dismiss_btn.pack(side="left")

        # -------------------------------------------------------------------
        # Duplicate prompt (hidden initially)
        # -------------------------------------------------------------------
        self._duplicate_text = ""
        self._dup_font = font(13)
        self.duplicate_banner = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=8,
        )
        self.duplicate_banner.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            self.duplicate_banner, text="", image=get_icon("info", size=16, variant="amber")
        ).grid(row=0, column=0, padx=(12, 8), pady=6)
        self.dup_label = ctk.CTkLabel(
            self.duplicate_banner, text="", font=self._dup_font, text_color=COLORS["text_primary"], anchor="w", width=10
        )
        self.dup_label.grid(row=0, column=1, sticky="ew", pady=6)
        self.dup_label.bind("<Configure>", lambda event: self._fit_duplicate_text(), add="+")
        dup_buttons = ctk.CTkFrame(self.duplicate_banner, fg_color="transparent")
        dup_buttons.grid(row=0, column=2, padx=10, pady=4, sticky="e")
        self.dup_skip_btn = self._banner_button(dup_buttons, "略過重複", 92, "skip", primary=True)
        self.dup_all_btn = self._banner_button(dup_buttons, "全部加入", 92, "all")
        self.dup_cancel_btn = self._banner_button(dup_buttons, "取消", 64, "cancel")

        # -------------------------------------------------------------------
        # 3. Two Columns Container (38% Left, 62% Right)
        # -------------------------------------------------------------------
        self.columns_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.columns_frame.grid(row=3, column=0, sticky="nsew")
        self.columns_frame.grid_columnconfigure(0, weight=38, minsize=300)
        self.columns_frame.grid_columnconfigure(1, weight=62, minsize=460)
        self.columns_frame.grid_rowconfigure(0, weight=1)

        # Left Column: Preview & Action Card
        self.left_panel = ctk.CTkFrame(
            self.columns_frame,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.left_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.left_panel.grid_columnconfigure(0, weight=1)
        self.left_panel.grid_rowconfigure(0, weight=1)  # dynamic content
        self.left_panel.grid_rowconfigure(1, weight=0)  # fixed bottom controls

        # Content container inside left_panel
        self.dynamic_content = ctk.CTkFrame(self.left_panel, fg_color="transparent")
        self.dynamic_content.grid(row=0, column=0, sticky="nsew", padx=16, pady=(16, 8))
        self.dynamic_content.grid_columnconfigure(0, weight=1)
        self.dynamic_content.grid_rowconfigure(0, weight=1)
        self.left_panel.bind("<Configure>", self._on_left_panel_configure)

        # Sub-views for left dynamic area: idle, loading, error, results
        self._setup_idle_view()
        self._setup_loading_view()
        self._setup_error_view()
        self._setup_results_view()

        # Fixed bottom controls inside left_panel
        self.bottom_controls = ctk.CTkFrame(self.left_panel, fg_color="transparent")
        self.bottom_controls.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 16))
        self.bottom_controls.grid_columnconfigure(0, weight=1)

        self._setup_bottom_controls()

        # Right Column: Live Queue Panel
        dm = download_manager or getattr(self.controller, "download_manager", None)
        if queue_panel_factory:
            self.queue_panel = queue_panel_factory(self.columns_frame)
        else:
            self.queue_panel = QueuePanel(
                self.columns_frame,
                download_manager=dm,
                thumbnail_loader=self.thumbnail_loader,
                on_show_queue_page=self.on_show_queue_page,
            )
        self.queue_panel.grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        # Initial view state
        self._show_phase_view("idle")

        # Start periodic polling for controller and thumbnail deliveries
        self._schedule_poll()

    # -----------------------------------------------------------------------
    # Setup Dynamic Content Views
    # -----------------------------------------------------------------------
    def _setup_idle_view(self) -> None:
        self.idle_frame = ctk.CTkFrame(self.dynamic_content, fg_color="transparent")
        self.idle_frame.grid_columnconfigure(0, weight=1)

        icon_lbl = ctk.CTkLabel(
            self.idle_frame,
            text="",
            image=get_icon("search", size=36, variant="muted"),
        )
        icon_lbl.pack(pady=(40, 12))

        title_lbl = ctk.CTkLabel(
            self.idle_frame,
            text="等待輸入或貼上網址",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
        )
        title_lbl.pack(pady=(0, 6))

        desc_lbl = ctk.CTkLabel(
            self.idle_frame,
            text="貼上 YouTube 影片、音樂或播放清單網址，\n或直接輸入歌名、歌手搜尋。",
            font=font(13),
            text_color=COLORS["text_secondary"],
            justify="center",
        )
        desc_lbl.pack()

        self.idle_notice_lbl = ctk.CTkLabel(
            self.idle_frame,
            text="",
            font=font(13),
            text_color=COLORS["danger_text"],
            wraplength=280,
            justify="center",
        )

    def _banner_button(self, parent: Any, text: str, width: int, choice: str, primary: bool = False) -> ctk.CTkButton:
        button = ctk.CTkButton(
            parent,
            text=text,
            height=38,
            width=width,
            font=font(13, bold=primary),
            fg_color=COLORS["brand_fill"] if primary else COLORS["bg_input"],
            hover_color=COLORS["brand_hover"] if primary else COLORS["bg_control_hover"],
            border_width=0 if primary else 1,
            border_color=COLORS["border_input"],
            text_color=COLORS["accent_text"] if primary else COLORS["text_secondary"],
            corner_radius=8,
            command=lambda: self._on_duplicates(choice),
        )
        button.pack(side="left", padx=(8, 0))
        return button

    def _setup_loading_view(self) -> None:
        self.loading_frame = ctk.CTkFrame(self.dynamic_content, fg_color="transparent")
        self.loading_frame.grid_columnconfigure(0, weight=1)

        self.loading_label = ctk.CTkLabel(
            self.loading_frame,
            text="正在解析...",
            font=font(15, bold=True),
            text_color=COLORS["text_secondary"],
            wraplength=320,
        )
        self.loading_label.pack(pady=80)

    def _setup_error_view(self) -> None:
        self.error_frame = ctk.CTkFrame(
            self.dynamic_content,
            fg_color=COLORS["danger_bg"],
            border_width=1,
            border_color=COLORS["danger_border"],
            corner_radius=8,
        )
        self.error_frame.grid_columnconfigure(1, weight=1)

        self.err_icon = ctk.CTkLabel(
            self.error_frame,
            text="",
            image=get_icon("warning", size=22, variant="danger"),
        )
        self.err_icon.grid(row=0, column=0, padx=(14, 10), pady=(14, 4), sticky="nw")

        self.err_title_lbl = ctk.CTkLabel(
            self.error_frame,
            text="",
            font=font(15, bold=True),
            text_color=COLORS["danger_text"],
            anchor="w",
        )
        self.err_title_lbl.grid(row=0, column=1, sticky="w", pady=(14, 4), padx=(0, 14))

        self.err_detail_lbl = ctk.CTkLabel(
            self.error_frame,
            text="",
            font=font(13),
            text_color=COLORS["text_primary"],
            wraplength=260,
            justify="left",
            anchor="w",
        )
        self.err_detail_lbl.grid(row=1, column=1, sticky="w", pady=(0, 4), padx=(0, 14))

        self.err_sugg_lbl = ctk.CTkLabel(
            self.error_frame,
            text="",
            font=font(13),
            text_color=COLORS["text_primary"],
            wraplength=260,
            justify="left",
            anchor="w",
        )
        self.err_sugg_lbl.grid(row=2, column=1, sticky="w", pady=(0, 6), padx=(0, 14))

        self.err_code_lbl = ctk.CTkLabel(
            self.error_frame,
            text="",
            font=mono_font(12),
            text_color=COLORS["danger_text"],
            anchor="w",
        )
        self.err_code_lbl.grid(row=3, column=1, sticky="w", pady=(0, 10), padx=(0, 14))

        self.err_settings_btn = ctk.CTkButton(
            self.error_frame,
            text="前往系統設定複製診斷",
            height=38,
            width=180,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self.on_open_settings,
        )
        self.err_settings_btn.grid(row=4, column=1, sticky="w", pady=(0, 14), padx=(0, 14))

    def _setup_results_view(self) -> None:
        self.results_frame = ctk.CTkFrame(self.dynamic_content, fg_color="transparent")
        self.results_frame.grid_columnconfigure(0, weight=1)
        self.results_frame.grid_rowconfigure(0, weight=0)
        self.results_frame.grid_rowconfigure(1, weight=0)
        self.results_frame.grid_rowconfigure(2, weight=0)
        self.results_frame.grid_rowconfigure(3, weight=0)
        self.results_frame.grid_rowconfigure(4, weight=1)
        self.results_frame.grid_rowconfigure(5, weight=0)

        # 1. Preview thumbnail container (16:9, max height ~160)
        self.thumb_box = ctk.CTkFrame(
            self.results_frame,
            fg_color=COLORS["thumb_bg"],
            corner_radius=8,
            height=150,
        )
        self.thumb_box.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.thumb_box.grid_columnconfigure(0, weight=1)
        self.thumb_box.grid_rowconfigure(0, weight=1)

        self.preview_thumb_lbl = ctk.CTkLabel(
            self.thumb_box,
            text="",
            image=get_placeholder_thumb(266, 150),
        )
        self.preview_thumb_lbl.grid(row=0, column=0, sticky="nsew")

        self.duration_badge = ctk.CTkLabel(
            self.thumb_box,
            text="",
            font=mono_font(12, bold=True),
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_canvas"],
            corner_radius=4,
            padx=6,
            pady=2,
        )
        self.duration_badge.grid(row=0, column=0, sticky="se", padx=6, pady=6)

        # 2. Title label (two lines max, truncated)
        self.preview_title_lbl = ctk.CTkLabel(
            self.results_frame,
            text="",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
            wraplength=280,
            justify="left",
        )
        self.preview_title_lbl.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 2))

        # 3. Channel label
        self._channel_font = font(14)
        self.preview_channel_lbl = ctk.CTkLabel(
            self.results_frame,
            text="",
            font=self._channel_font,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.preview_channel_lbl.grid(row=2, column=0, sticky="w", pady=(0, 4))
        # On the picture: the list of candidates below needs every row it can get
        self.edit_button = ctk.CTkButton(
            self.thumb_box,
            text="修改",
            height=38,
            width=56,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self._on_edit_song,
        )
        self.edit_button.grid(row=0, column=0, sticky="sw", padx=6, pady=6)

        # 4. Notice label
        self.notice_lbl = ctk.CTkLabel(
            self.results_frame,
            text="",
            font=font(13),
            text_color=COLORS["text_muted"],
            anchor="w",
            wraplength=280,
            justify="left",
        )
        self.notice_lbl.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 6))

        # 5. Candidate scroll list (for > 1 candidates)
        self.candidates_scroll = ctk.CTkScrollableFrame(
            self.results_frame,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=COLORS["border_input"],
            scrollbar_button_hover_color=COLORS["border_hairline"],
            height=60,
        )
        self.candidates_scroll.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(0, 6))
        self.candidates_scroll.grid_columnconfigure(0, weight=1)

        # 6. Expand Radio button
        self.expand_radio_btn = ctk.CTkButton(
            self.results_frame,
            text="改為展開播放清單",
            height=38,
            width=160,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self._on_expand_radio_clicked,
        )
        self.expand_radio_btn.grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _calc_thumb_size(self) -> Tuple[int, int]:
        if self._current_preview_width > 0 and self._current_preview_height > 0:
            return self._current_preview_width, self._current_preview_height
        try:
            scaling = ctk.ScalingTracker.get_widget_scaling(self.left_panel) or 1.0
            h_raw = self.left_panel.winfo_height()
            w_raw = self.left_panel.winfo_width()
        except Exception:
            h_raw = 0
            w_raw = 0
            scaling = 1.0
        available_h = int(round(h_raw / scaling)) if h_raw > 20 else 520
        panel_w = int(round(w_raw / scaling)) if w_raw > 20 else 340
        has_candidates = len(self.controller.candidates) > 1 and self.controller.phase == "results"
        h = compute_preview_height(available_h, has_candidates)
        inner_w = max(100, panel_w - 32)
        w = min(int(round(h * 16 / 9)), inner_w)
        return w, h

    def _on_left_panel_configure(self, event=None) -> None:
        self._update_preview_dimensions()

    def _update_preview_dimensions(self) -> None:
        try:
            scaling = ctk.ScalingTracker.get_widget_scaling(self.left_panel) or 1.0
            h_raw = self.left_panel.winfo_height()
            w_raw = self.left_panel.winfo_width()
        except Exception:
            return

        available_h = int(round(h_raw / scaling))
        panel_w = int(round(w_raw / scaling))
        if available_h <= 20 or panel_w <= 20:
            return

        has_candidates = len(self.controller.candidates) > 1 and self.controller.phase == "results"
        new_h = compute_preview_height(available_h, has_candidates)
        inner_w = max(100, panel_w - 32)
        new_w = min(int(round(new_h * 16 / 9)), inner_w)

        if new_h == self._current_preview_height and new_w == self._current_preview_width:
            return

        self._current_preview_height = new_h
        self._current_preview_width = new_w

        self.thumb_box.configure(height=new_h)
        if self._last_preview_pil is not None:
            try:
                fitted = ImageOps.fit(self._last_preview_pil, (new_w, new_h))
                ctk_img = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(new_w, new_h))
                self.preview_thumb_lbl.configure(image=ctk_img)
            except Exception:
                self.preview_thumb_lbl.configure(image=get_placeholder_thumb(new_w, new_h))
        else:
            self.preview_thumb_lbl.configure(image=get_placeholder_thumb(new_w, new_h))

    def _setup_bottom_controls(self) -> None:
        # Message feedback (packed only when text is non-empty to save vertical space)
        self.feedback_label = ctk.CTkLabel(
            self.bottom_controls,
            text="",
            font=font(13),
            text_color=COLORS["status_success"],
            anchor="center",
        )

        # Format chips (3 CTkButtons container)
        self.format_chips = ctk.CTkFrame(self.bottom_controls, fg_color="transparent")
        self.format_chips.pack(fill="x", pady=(0, 10))
        self.format_chips.grid_columnconfigure((0, 1, 2), weight=1)

        def_fmt = self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
        fmt_obj = get_audio_format(def_fmt)
        self._last_default_format = fmt_obj.key if fmt_obj.key in ("mp3_320", "m4a", "opus") else "mp3_320"
        self._selected_format_key = self._last_default_format

        self._format_buttons = {}
        formats = [
            ("MP3 320k", "mp3_320"),
            ("M4A", "m4a"),
            ("OPUS", "opus"),
        ]
        for col_idx, (label, key) in enumerate(formats):
            btn = ctk.CTkButton(
                self.format_chips,
                text=label,
                height=38,
                width=70,
                corner_radius=14,
                border_width=1,
                command=lambda k=key: self._on_format_selected(k),
            )
            btn.grid(row=0, column=col_idx, sticky="ew", padx=3)
            self._format_buttons[key] = btn

        self._update_format_buttons_style()

        # Playlist options: only for playlists, off again for every new one
        self._playlist_shown = ""
        self.playlist_box = ctk.CTkFrame(self.bottom_controls, fg_color="transparent")
        self.folder_switch = self._option_switch(self.playlist_box, "存到清單資料夾")
        self.number_switch = self._option_switch(self.playlist_box, "檔名加曲序")

        # Embed thumbnail switch
        initial_cover = bool(self.settings_manager.get("embed_thumbnail", True))
        self.cover_switch = ctk.CTkSwitch(
            self.bottom_controls,
            text="嵌入專輯封面",
            font=font(14),
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["brand_fill"],
            button_color=COLORS["text_primary"],
            button_hover_color=COLORS["text_secondary"],
            command=self._on_cover_switch_toggled,
        )
        if initial_cover:
            self.cover_switch.select()
        else:
            self.cover_switch.deselect()
        self.cover_switch.pack(anchor="w", pady=(0, 12))

        # Primary submit button (initial state disabled!)
        self.submit_button = ctk.CTkButton(
            self.bottom_controls,
            text="加入下載佇列",
            height=44,
            width=160,
            font=font(15, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            state="disabled",
            command=self._on_submit_selected,
        )
        self.submit_button.is_primary_action = True
        self.submit_button.pack(fill="x")

    @staticmethod
    def _option_switch(parent: Any, text: str) -> ctk.CTkSwitch:
        switch = ctk.CTkSwitch(
            parent,
            text=text,
            height=38,
            font=font(13),
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["brand_fill"],
            button_color=COLORS["text_primary"],
            button_hover_color=COLORS["text_secondary"],
        )
        switch.pack(side="left", padx=(0, 10))
        return switch

    def _sync_playlist_options(self) -> None:
        title = self.controller.playlist_title
        if title != self._playlist_shown:
            self._playlist_shown = title
            self.folder_switch.deselect()
            self.number_switch.deselect()
        if title and not self.playlist_box.winfo_manager():
            self.playlist_box.pack(anchor="w", pady=(0, 4), before=self.cover_switch)
        elif not title and self.playlist_box.winfo_manager():
            self.playlist_box.pack_forget()

    def _fit_channel(self, text: str) -> str:
        width = self.results_frame.winfo_width() - int(8 * self._get_widget_scaling())
        if width <= 40:
            return text
        return fit_text(text, width, scaled_measure(self.preview_channel_lbl, self._channel_font))

    def _current_entry(self) -> Optional[dict]:
        candidates, index = self.controller.candidates, self.controller.preview_index
        return candidates[index] if 0 <= index < len(candidates) else None

    def _on_edit_song(self) -> None:
        entry = self._current_entry()
        if entry is None:
            return
        url = str(entry.get("url") or "")
        title, artist = self.controller.edit_of(url)

        def save(new_title: str, new_artist: str) -> None:
            self.controller.set_edit(url, new_title, new_artist)
            self._sync_view_state()

        original = str(entry.get("title") or "")
        EditSongDialog(self, original, str(entry.get("uploader") or ""), title or original, artist, save)

    def get_format_key(self) -> str:
        """Return the key of currently selected format."""
        return self._selected_format_key

    def sync_preferences(self) -> None:
        """Reload audio format and cover settings from settings_manager and update UI."""
        def_fmt = self.settings_manager.get("default_audio_format", DEFAULT_AUDIO_FORMAT)
        fmt_obj = get_audio_format(def_fmt)
        curr_default = fmt_obj.key if fmt_obj.key in ("mp3_320", "m4a", "opus") else "mp3_320"
        if curr_default != getattr(self, "_last_default_format", None):
            self._last_default_format = curr_default
            self._selected_format_key = curr_default
            self._update_format_buttons_style()

        initial_cover = bool(self.settings_manager.get("embed_thumbnail", True))
        if initial_cover:
            self.cover_switch.select()
        else:
            self.cover_switch.deselect()

        self._sync_view_state()

    def _on_format_selected(self, key: str) -> None:
        self._selected_format_key = key
        self._update_format_buttons_style()

    def _update_format_buttons_style(self) -> None:
        for key, btn in self._format_buttons.items():
            if key == self._selected_format_key:
                btn.configure(
                    fg_color=COLORS["brand_subtle"],
                    border_color=COLORS["brand_accent"],
                    hover_color=COLORS["brand_subtle"],
                    text_color=COLORS["text_primary"],
                    font=font(13, bold=True),
                )
            else:
                btn.configure(
                    fg_color=COLORS["bg_input"],
                    border_color=COLORS["border_input"],
                    hover_color=COLORS["bg_control_hover"],
                    text_color=COLORS["text_primary"],
                    font=font(13, bold=False),
                )

    # -----------------------------------------------------------------------
    # Actions & Handlers
    # -----------------------------------------------------------------------
    def _on_select_all(self, event=None) -> str:
        self.url_entry.select_range(0, "end")
        self.url_entry.icursor("end")
        return "break"

    def _on_cover_switch_toggled(self) -> None:
        val = bool(self.cover_switch.get())
        self.settings_manager.set("embed_thumbnail", val)
        self.settings_manager.save_settings()

    def _on_parse_clicked(self) -> None:
        query = self.url_entry.get().strip()
        if not query:
            return
        self.feedback_label.configure(text="")
        if self.feedback_label.winfo_manager():
            self.feedback_label.pack_forget()
        res = self.controller.submit(query)
        if res == "blocked":
            self._show_feedback(self.controller.notice or "目前系統維護中，暫停解析", is_error=True)
        self._sync_view_state()

    def _on_expand_radio_clicked(self) -> None:
        self.controller.expand_radio()
        self._sync_view_state()

    def _on_open_batch_dialog(self) -> None:
        fmt_key = self.get_format_key()
        embed_cov = bool(self.cover_switch.get())

        BatchDialog(
            self,
            controller=self.controller,
            audio_format=fmt_key,
            embed_thumbnail=embed_cov,
            on_imported=None,
        )

    def _on_submit_selected(self) -> None:
        if not self.controller.can_submit():
            return
        fmt_key = self.get_format_key()
        embed_cov = bool(self.cover_switch.get())

        try:
            # Checked for duplicates in the background; the result arrives in _poll_step
            self.controller.request_selected(
                audio_format=fmt_key,
                embed_thumbnail=embed_cov,
                playlist_folder=bool(self.folder_switch.get()),
                playlist_numbers=bool(self.number_switch.get()),
            )
            self._show_feedback(CHECKING_TEXT if self.controller.checking else "")
            self._sync_view_state()
        except Exception as exc:
            logger.error("加入佇列失敗: %s", type(exc).__name__)
            self._show_feedback("加入失敗，請稍後再試", is_error=True)

    def _show_feedback(self, msg: str, is_error: bool = False) -> None:
        col = COLORS["danger_text"] if is_error else COLORS["status_success"]
        self.feedback_label.configure(text=msg, text_color=col)
        if msg:
            if not self.feedback_label.winfo_manager():
                self.feedback_label.pack(fill="x", pady=(0, 6), before=self.format_chips)
        else:
            if self.feedback_label.winfo_manager():
                self.feedback_label.pack_forget()

    # -----------------------------------------------------------------------
    # Clipboard Banner Management
    # -----------------------------------------------------------------------
    def check_clipboard(self) -> None:
        """Inspect system clipboard upon window focus."""
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        candidate = clipboard_prompt_candidate(clip, self._seen_clipboard_urls)
        if candidate:
            self._pending_clipboard_url = candidate
            self._seen_clipboard_urls.add(candidate)
            self._show_clipboard_banner(candidate)

    def _show_clipboard_banner(self, url: str) -> None:
        short_url = url if len(url) <= 45 else url[:42] + "…"
        self.clip_text_label.configure(text=f"偵測到剪貼簿中的 YouTube 連結：{short_url}")
        self.clipboard_banner.grid(row=1, column=0, sticky="ew", pady=(0, 10))

    def _on_clipboard_accept(self) -> None:
        url = self._pending_clipboard_url
        self._pending_clipboard_url = ""
        self.clipboard_banner.grid_forget()
        if url:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, url)
            self._on_parse_clicked()

    def _on_clipboard_dismiss(self) -> None:
        self._pending_clipboard_url = ""
        self.clipboard_banner.grid_forget()

    # -----------------------------------------------------------------------
    # View Synchronization & State Transitions
    # -----------------------------------------------------------------------
    def _show_phase_view(self, phase: str) -> None:
        frames = {
            "idle": self.idle_frame,
            "loading": self.loading_frame,
            "error": self.error_frame,
            "results": self.results_frame,
        }
        for k, f in frames.items():
            if k == phase:
                f.grid(row=0, column=0, sticky="nsew")
            else:
                f.grid_forget()

    def _sync_view_state(self) -> None:
        phase = self.controller.phase
        self._show_phase_view(phase)

        # Update submit button state and label
        self.submit_button.configure(
            text=self.controller.primary_label(),
            state="normal" if self.controller.can_submit() else "disabled",
        )

        self._sync_playlist_options()

        if phase == "idle":
            if self.controller.notice:
                self.idle_notice_lbl.configure(text=self.controller.notice)
                if not self.idle_notice_lbl.winfo_manager():
                    self.idle_notice_lbl.pack(pady=(10, 0))
            else:
                self.idle_notice_lbl.configure(text="")
                if self.idle_notice_lbl.winfo_manager():
                    self.idle_notice_lbl.pack_forget()
        elif phase == "loading":
            self.loading_label.configure(text=self.controller.notice or "正在解析...")
        elif phase == "error":
            err = self.controller.error
            if err:
                self.err_title_lbl.configure(text=err.title)
                self.err_detail_lbl.configure(text=err.detail)
                self.err_sugg_lbl.configure(text=err.suggestion)
                self.err_code_lbl.configure(text=f"錯誤代碼: {err.code}")
        elif phase == "results":
            self._update_preview_dimensions()
            candidates = self.controller.candidates
            preview_idx = self.controller.preview_index
            if 0 <= preview_idx < len(candidates):
                item = candidates[preview_idx]
                self.preview_title_lbl.configure(text=self.controller.shown_title(item))
                self.preview_channel_lbl.configure(text=self._fit_channel(self.controller.shown_artist(item)))
                self.duration_badge.configure(text=item.get("duration_str", ""))
                self._update_preview_thumb(item.get("thumbnail", ""))
            else:
                self.preview_title_lbl.configure(text="")
                self.preview_channel_lbl.configure(text="")
                self.duration_badge.configure(text="")

            notice_text = self.controller.notice
            self.notice_lbl.configure(text=notice_text)
            if notice_text:
                self.notice_lbl.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 6))
            else:
                self.notice_lbl.grid_forget()

            # Radio expand button
            if self.controller.can_expand_radio:
                self.expand_radio_btn.grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))
            else:
                self.expand_radio_btn.grid_forget()

            # Multiple candidates scroll list
            self._render_candidates_list(candidates)

    def _update_preview_thumb(self, url: str) -> None:
        clean_url = (url or "").strip()
        if clean_url == self._preview_thumb_url:
            return
        self._preview_thumb_url = clean_url
        self._last_preview_pil = None
        w, h = self._calc_thumb_size()
        self.preview_thumb_lbl.configure(image=get_placeholder_thumb(w, h))
        if clean_url:
            self.thumbnail_loader.request(self, clean_url, self._apply_preview_thumb)
        else:
            self.thumbnail_loader.release(self)

    def _apply_preview_thumb(self, pil_image: Any) -> None:
        self._last_preview_pil = pil_image
        try:
            w, h = self._calc_thumb_size()
            fitted = ImageOps.fit(pil_image, (w, h))
            ctk_img = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(w, h))
            self.preview_thumb_lbl.configure(image=ctk_img)
        except Exception:
            pass

    def _render_candidates_list(self, candidates: List[dict]) -> None:
        if len(candidates) <= 1:
            for row in self._candidate_rows:
                try:
                    row.destroy()
                except Exception:
                    pass
            self._candidate_rows.clear()
            self._candidate_checks.clear()
            self._last_candidate_ids = []
            self.candidates_scroll.grid_forget()
            return

        self.candidates_scroll.grid(row=4, column=0, columnspan=2, sticky="nsew", pady=(0, 6))

        current_ids = [c.get("url") or c.get("id") or str(i) for i, c in enumerate(candidates)]
        selected_set = self.controller.selected
        preview_idx = self.controller.preview_index

        if current_ids == self._last_candidate_ids and len(self._candidate_rows) == len(candidates):
            for idx, row_frame in enumerate(self._candidate_rows):
                row_frame.configure(
                    fg_color=COLORS["bg_elevated"] if idx == preview_idx else "transparent"
                )
                if idx < len(self._candidate_checks):
                    chk = self._candidate_checks[idx]
                    if idx in selected_set:
                        chk.select()
                    else:
                        chk.deselect()
            return

        self.candidate_rebuild_count += 1
        self._last_candidate_ids = current_ids

        for row in self._candidate_rows:
            try:
                row.destroy()
            except Exception:
                pass
        self._candidate_rows.clear()
        self._candidate_checks.clear()

        for idx, item in enumerate(candidates):
            row_frame = ctk.CTkFrame(
                self.candidates_scroll,
                fg_color=COLORS["bg_elevated"] if idx == preview_idx else "transparent",
                corner_radius=6,
                height=38,
            )
            row_frame.pack(fill="x", pady=2)
            row_frame.grid_columnconfigure(1, weight=1)

            # Checkbox
            chk = ctk.CTkCheckBox(
                row_frame,
                text="",
                width=24,
                fg_color=COLORS["brand_fill"],
                hover_color=COLORS["brand_hover"],
                border_color=COLORS["border_input"],
                checkmark_color=COLORS["accent_text"],
                command=lambda i=idx: self._on_candidate_toggled(i),
            )
            if idx in selected_set:
                chk.select()
            else:
                chk.deselect()
            chk.grid(row=0, column=0, padx=(8, 6), pady=6)
            self._candidate_checks.append(chk)

            # Title
            title_lbl = ctk.CTkLabel(
                row_frame,
                text=item.get("title", ""),
                font=font(13),
                text_color=COLORS["text_primary"],
                anchor="w",
            )
            title_lbl.grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=6)

            # Duration
            dur_lbl = ctk.CTkLabel(
                row_frame,
                text=item.get("duration_str", ""),
                font=mono_font(12),
                text_color=COLORS["text_secondary"],
                anchor="e",
            )
            dur_lbl.grid(row=0, column=2, padx=(0, 8), pady=6)

            # Click row to switch preview
            for w in (row_frame, title_lbl, dur_lbl):
                w.bind("<Button-1>", lambda e, i=idx: self._on_candidate_row_clicked(i))

            self._candidate_rows.append(row_frame)

    def _on_candidate_toggled(self, idx: int) -> None:
        self.controller.toggle_selected(idx)
        self.submit_button.configure(text=self.controller.primary_label())

    def _on_candidate_row_clicked(self, idx: int) -> None:
        self.controller.set_preview(idx)
        self._sync_view_state()

    # -----------------------------------------------------------------------
    # Periodic Polling & Public Methods
    # -----------------------------------------------------------------------
    def _schedule_poll(self) -> None:
        self._poll_step()

    def _poll_step(self) -> None:
        try:
            ctrl_changed = self.controller.poll()
            if ctrl_changed:
                self._sync_view_state()
                self._sync_duplicates()
            self.thumbnail_loader.poll()
        except Exception as exc:
            logger.debug("工作台 poll 異常: %s", type(exc).__name__)

        try:
            # Thumbnails of the queue page are delivered here too, so it never stops
            self._poll_job = self.after(100 if self._shown else 250, self._poll_step)
        except Exception:
            self._poll_job = None

    _shown = False

    def set_shown(self, shown: bool) -> None:
        """Called by the main window when the page is switched to or away from."""
        self._shown = shown
        if shown and self._poll_job:
            # Not only after the slow interval of a hidden page
            self.after_cancel(self._poll_job)
            self._poll_job = self.after(1, self._poll_step)

    def _sync_duplicates(self) -> None:
        """Show the oldest unanswered duplicate prompt and the result of the last addition."""
        message = self.controller.pop_add_message()
        if message is not None:
            self._show_feedback(message[0], is_error=message[1])
        elif not self.controller.checking and self.feedback_label.cget("text") == CHECKING_TEXT:
            self._show_feedback("")
        prompt = self.controller.duplicate_prompt
        if prompt is not self._shown_prompt:
            # The next question appears under the mouse pointer: a double click must not answer it too
            self._prompt_locked_until = time.monotonic() + PROMPT_LOCK_S if self._shown_prompt is not None else 0.0
            self._shown_prompt = prompt
        if prompt is None:
            self.duplicate_banner.grid_forget()
            return
        self._duplicate_text = prompt.text
        if prompt.new_count > 0:
            self.dup_skip_btn.configure(text="略過重複")
        else:
            self.dup_skip_btn.configure(text="不加入")
        # Its own row, so it can be visible together with the clipboard banner
        self.duplicate_banner.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self._fit_duplicate_text()

    def _fit_duplicate_text(self) -> None:
        width = self.dup_label.winfo_width()
        if width > 20:
            available = width - int(8 * self._get_widget_scaling())
            fitted = fit_text(self._duplicate_text, available, scaled_measure(self.dup_label, self._dup_font))
            if self.dup_label.cget("text") != fitted:
                self.dup_label.configure(text=fitted)

    _shown_prompt: Any = None
    _prompt_locked_until = 0.0

    def _on_duplicates(self, choice: str) -> None:
        if time.monotonic() < self._prompt_locked_until:
            return
        self.controller.resolve_duplicates(choice)
        self._sync_duplicates()

    def refresh_queue(self, items: List[Any]) -> None:
        """Forward snapshot items to right queue panel."""
        self.queue_panel.render(items)

    def shutdown(self) -> None:
        """Cancel polling timers and disassociate slot references."""
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        try:
            self.thumbnail_loader.release(self)
        except Exception:
            pass

    def get_smoke_targets(self) -> Dict[str, Any]:
        """Return dict of named component targets for layout smoke verification."""
        targets: Dict[str, Any] = {
            "parse_bar": self.parse_bar,
            "url_entry": self.url_entry,
            "parse_button": self.parse_button,
            "batch_button": self.batch_button,
            "preview_panel": self.left_panel,
            "format_chips": self.format_chips,
            "cover_switch": self.cover_switch,
            "submit_button": self.submit_button,
            "queue_panel": self.queue_panel,
            "full_queue_button": self.queue_panel.full_queue_button,
        }
        for i, card in enumerate(self.queue_panel.get_cards()[:3], start=1):
            targets[f"queue_card_{i}"] = card
        return targets
