# -*- coding: utf-8 -*-
"""
Settings View - Native Windows 11 Fluent Dark settings, diagnostics, and engine maintenance.
Embedded 5-card scrollable workspace page for settings, maintenance, and diagnostics.
"""

import logging
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any, Callable, Dict, Optional, Tuple
import webbrowser

import customtkinter as ctk

from ytdlp_gui import __version__
from ytdlp_gui.core import auto_normalize
from ytdlp_gui.gui.components.status_bar import describe_cookie_status
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, font, mono_font
from ytdlp_gui.utils import shell_actions
from ytdlp_gui.utils.paths import get_logs_dir

logger = logging.getLogger(__name__)

AUTO_NORMALIZE_NOTE = (
    "只調整新下載的 MP3 與 OPUS，不重新編碼，之後可在「音量標準化」頁還原；目標音量也在那一頁設定。"
    "部分防毒軟體（例如 PC-cillin）可能在調整途中關閉程式，請先把 EasyMusicDL.exe 加入信任的程式。"
)


class SettingsView(ctk.CTkScrollableFrame):
    """
    Embedded 5-card settings, maintenance, and update management view.
    Zero Emoji, strict Fluent dark palette, WCAG compliant.
    """

    is_legacy_view = False

    def __init__(
        self,
        parent: Any,
        controller: Any,
        settings_manager: Any,
        download_manager: Optional[Any] = None,
        on_path_changed: Optional[Callable[[str], None]] = None,
        on_engine_repaired: Optional[Callable[[Any], None]] = None,
        on_exit_for_update: Optional[Callable[[], None]] = None,
        on_update_checked: Optional[Callable[[Dict], None]] = None,
        ask_yes_no: Optional[Callable[[str, str], bool]] = None,
        ask_directory: Optional[Callable[..., Optional[str]]] = None,
        open_url: Optional[Callable[[str], None]] = None,
        write_clipboard: Optional[Callable[[str], None]] = None,
        **kwargs,
    ):
        super().__init__(
            parent,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=COLORS["border_input"],
            scrollbar_button_hover_color=COLORS["border_hairline"],
            **kwargs,
        )
        self.controller = controller
        self.settings_manager = settings_manager
        self.download_manager = download_manager
        self.on_path_changed = on_path_changed
        self.on_engine_repaired = on_engine_repaired
        self.on_exit_for_update = on_exit_for_update
        self.on_update_checked = on_update_checked

        # Four injected points for dialogs, browser, and clipboard
        self.ask_yes_no = ask_yes_no or (
            lambda title, msg: messagebox.askyesno(title, msg, parent=self)
        )
        self.ask_directory = ask_directory or (
            lambda **kw: filedialog.askdirectory(parent=self, **kw)
        )
        self.open_url = open_url or (lambda url: webbrowser.open(url))
        self.write_clipboard = write_clipboard or self._default_write_clipboard

        self._poll_job: Optional[str] = None
        self._concurrent_buttons: Dict[int, ctk.CTkButton] = {}
        self._format_buttons: Dict[str, ctk.CTkButton] = {}

        self.grid_columnconfigure(0, weight=1)
        self.bind("<Configure>", self._on_configure, add="+")

        self._setup_preferences_card()
        self._setup_update_card()
        self._setup_engine_card()
        self._setup_folder_card()
        self._setup_diagnostics_card()

        # Convenient aliases
        self.primary_update_btn = self.apply_app_update_btn
        self.check_update_btn = self.check_app_update_btn
        self.repair_engine_btn = self.repair_btn
        self.copy_report_btn = self.copy_diag_btn
        self.embed_cover_switch = self.cover_switch
        self.refresh_view = self.on_show
        self._update_wraplengths = self._on_configure

        self._schedule_poll()

    # -----------------------------------------------------------------------
    # Default Clipboard Writer
    # -----------------------------------------------------------------------
    def _default_write_clipboard(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()

    # -----------------------------------------------------------------------
    # Card 1: 下載偏好
    # -----------------------------------------------------------------------
    def _setup_preferences_card(self) -> None:
        self.preferences_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.preferences_card.pack(fill="x", pady=(0, 14), padx=2)
        self.preferences_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.preferences_card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            inner,
            text="下載偏好",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(fill="x", pady=(0, 12))

        # Concurrent downloads row
        concurrent_row = ctk.CTkFrame(inner, fg_color="transparent")
        concurrent_row.pack(fill="x", pady=(0, 10))

        ctk.CTkLabel(
            concurrent_row,
            text="同時下載上限",
            font=font(14),
            text_color=COLORS["text_secondary"],
            width=110,
            anchor="w",
        ).pack(side="left")

        btn_box_c = ctk.CTkFrame(concurrent_row, fg_color="transparent")
        btn_box_c.pack(side="left")

        for n in (1, 2, 3):
            btn = ctk.CTkButton(
                btn_box_c,
                text=str(n),
                height=38,
                width=52,
                corner_radius=8,
                border_width=1,
                command=lambda val=n: self._on_concurrent_clicked(val),
            )
            btn.pack(side="left", padx=(0, 6))
            self._concurrent_buttons[n] = btn

        self.concurrent_btn_1 = self._concurrent_buttons[1]
        self.concurrent_btn_2 = self._concurrent_buttons[2]
        self.concurrent_btn_3 = self._concurrent_buttons[3]

        # Audio format row
        format_row = ctk.CTkFrame(inner, fg_color="transparent")
        format_row.pack(fill="x", pady=(0, 12))

        ctk.CTkLabel(
            format_row,
            text="預設音訊格式",
            font=font(14),
            text_color=COLORS["text_secondary"],
            width=110,
            anchor="w",
        ).pack(side="left")

        btn_box_f = ctk.CTkFrame(format_row, fg_color="transparent")
        btn_box_f.pack(side="left")

        formats = [
            ("MP3 320k", "mp3_320"),
            ("M4A", "m4a"),
            ("OPUS", "opus"),
        ]
        for label, key in formats:
            btn = ctk.CTkButton(
                btn_box_f,
                text=label,
                height=38,
                width=88,
                corner_radius=8,
                border_width=1,
                command=lambda k=key: self._on_format_clicked(k),
            )
            btn.pack(side="left", padx=(0, 6))
            self._format_buttons[key] = btn

        self.format_btn_mp3 = self._format_buttons["mp3_320"]
        self.format_btn_m4a = self._format_buttons["m4a"]
        self.format_btn_opus = self._format_buttons["opus"]

        # Cover switch
        initial_cover = self.controller.get_embed_cover()
        self.cover_switch = ctk.CTkSwitch(
            inner,
            text="預設嵌入專輯封面",
            font=font(14),
            height=38,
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
        self.cover_switch.pack(anchor="w", pady=(0, 4))

        # Automatic volume normalization (off unless the user turns it on)
        self.auto_normalize_switch = ctk.CTkSwitch(
            inner,
            text="下載完成後自動標準化音量",
            font=font(14),
            height=38,
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["brand_fill"],
            button_color=COLORS["text_primary"],
            button_hover_color=COLORS["text_secondary"],
            command=self._on_auto_normalize_toggled,
        )
        if auto_normalize.AVAILABLE:
            self.auto_normalize_switch.pack(anchor="w", pady=(0, 0))
        self.auto_normalize_note = ctk.CTkLabel(
            inner,
            text=AUTO_NORMALIZE_NOTE,
            font=font(13),
            text_color=COLORS["text_secondary"],
            anchor="w",
            justify="left",
            wraplength=560,
        )
        if auto_normalize.AVAILABLE:
            self.auto_normalize_note.pack(anchor="w", pady=(0, 4))

        self._refresh_preferences_ui()

    def _on_concurrent_clicked(self, val: int) -> None:
        self.controller.set_concurrent(val)
        self._refresh_preferences_ui()

    def _on_format_clicked(self, key: str) -> None:
        self.controller.set_default_format(key)
        self._refresh_preferences_ui()

    def _on_cover_switch_toggled(self) -> None:
        val = bool(self.cover_switch.get())
        self.controller.set_embed_cover(val)

    def _on_auto_normalize_toggled(self) -> None:
        self.controller.set_auto_normalize(bool(self.auto_normalize_switch.get()))

    def _refresh_preferences_ui(self) -> None:
        current_c = self.controller.get_concurrent()
        for n, btn in self._concurrent_buttons.items():
            if n == current_c:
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
                    font=font(13),
                )

        current_f = self.controller.get_default_format()
        for key, btn in self._format_buttons.items():
            if key == current_f:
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
                    font=font(13),
                )

        cov = self.controller.get_embed_cover()
        if cov:
            self.cover_switch.select()
        else:
            self.cover_switch.deselect()

        if self.controller.get_auto_normalize():
            self.auto_normalize_switch.select()
        else:
            self.auto_normalize_switch.deselect()

    # -----------------------------------------------------------------------
    # Card 2: 應用程式更新
    # -----------------------------------------------------------------------
    def _setup_update_card(self) -> None:
        self.update_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.update_card.pack(fill="x", pady=(0, 14), padx=2)
        self.update_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.update_card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            inner,
            text="應用程式版本與更新",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        mode_label = (
            "免安裝執行檔" if self.controller.update_checker.is_frozen() else "Python 原始碼模式"
        )
        self.version_lbl = ctk.CTkLabel(
            inner,
            text=f"目前版本：v{__version__}（{mode_label}）",
            font=mono_font(14),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.version_lbl.pack(fill="x", pady=2)

        self.update_status_lbl = ctk.CTkLabel(
            inner,
            text="點擊「檢查應用程式更新」確認是否有新版可用。",
            font=font(14),
            text_color=COLORS["text_secondary"],
            wraplength=520,
            anchor="w",
            justify="left",
        )
        self.update_status_lbl.pack(fill="x", pady=(2, 12))

        btn_row = ctk.CTkFrame(inner, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 8))

        self.check_app_update_btn = ctk.CTkButton(
            btn_row,
            text="檢查應用程式更新",
            image=get_icon("refresh", size=16, variant="default"),
            compound="left",
            height=42,
            width=160,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_check_update_clicked,
        )
        self.check_app_update_btn.pack(side="left", padx=(0, 10))

        self.apply_app_update_btn = ctk.CTkButton(
            btn_row,
            text="下載並更新",
            image=get_icon("download", size=16, variant="on_accent"),
            compound="left",
            height=44,
            width=150,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_elevated"],
            text_color=COLORS["accent_text"],
            text_color_disabled=COLORS["text_muted"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            state="disabled",
            command=self._on_apply_update_clicked,
        )
        self.apply_app_update_btn.is_primary_action = True
        self.apply_app_update_btn.pack(side="left")

        self.update_progress = ctk.CTkProgressBar(
            inner,
            height=8,
            progress_color=COLORS["brand_accent"],
            fg_color=COLORS["border_hairline"],
        )
        self.update_progress.set(0)

        self.update_msg_lbl = ctk.CTkLabel(
            inner,
            text="",
            font=font(13),
            text_color=COLORS["text_secondary"],
            wraplength=520,
            anchor="w",
            justify="left",
        )

    def _set_primary_button_style(
        self,
        btn: ctk.CTkButton,
        enabled: bool,
        text: Optional[str] = None,
    ) -> None:
        """Apply active brand style when enabled, or neutral muted style with 1px border when disabled."""
        if enabled:
            cfg = {
                "state": "normal",
                "fg_color": COLORS["brand_fill"],
                "hover_color": COLORS["brand_hover"],
                "text_color": COLORS["accent_text"],
                "border_width": 0,
            }
        else:
            cfg = {
                "state": "disabled",
                "fg_color": COLORS["bg_elevated"],
                "hover_color": COLORS["bg_elevated"],
                "text_color_disabled": COLORS["text_muted"],
                "border_width": 1,
                "border_color": COLORS["border_input"],
            }
        if text is not None:
            cfg["text"] = text
        btn.configure(**cfg)

    def _on_check_update_clicked(self) -> None:
        ok = self.controller.check_update()
        if ok:
            self.check_app_update_btn.configure(state="disabled", text="檢查中...")
            self._set_primary_button_style(self.apply_app_update_btn, enabled=False)
            self.update_status_lbl.configure(
                text="正在連線 GitHub 檢查最新版本，請稍候...",
                text_color=COLORS["text_secondary"],
            )

    def _on_apply_update_clicked(self) -> None:
        self.controller.primary_update_action(
            confirm_callback=lambda msg: self.ask_yes_no("確認更新應用程式", msg),
            open_url_callback=self.open_url,
        )
        if self.controller.is_updating:
            self._refresh_update_ui()

    def _refresh_update_ui(self) -> None:
        status_text, btn_text, color_hint, btn_enabled = (
            self.controller.describe_update_state()
        )
        color_map = {
            "success": COLORS["status_success"],
            "danger": COLORS["danger_text"],
            "normal": COLORS["text_secondary"],
        }
        self.update_status_lbl.configure(
            text=status_text,
            text_color=color_map.get(color_hint, COLORS["text_secondary"]),
        )
        self._set_primary_button_style(
            self.apply_app_update_btn,
            enabled=btn_enabled,
            text=btn_text,
        )
        if not self.controller.is_checking_update:
            self.check_app_update_btn.configure(state="normal", text="檢查應用程式更新")

        if self.controller.is_updating:
            msg, pct = self.controller.update_progress
            if not self.update_progress.winfo_manager():
                self.update_progress.pack(fill="x", pady=(6, 4))
            self.update_progress.set(pct)

            if not self.update_msg_lbl.winfo_manager():
                self.update_msg_lbl.pack(fill="x", pady=(0, 4))
            self.update_msg_lbl.configure(text=msg, text_color=COLORS["text_secondary"])
            self.check_app_update_btn.configure(state="disabled")
            self._set_primary_button_style(self.apply_app_update_btn, enabled=False, text="更新中...")
        elif self.controller.update_error:
            if not self.update_msg_lbl.winfo_manager():
                self.update_msg_lbl.pack(fill="x", pady=(0, 4))
            self.update_msg_lbl.configure(
                text=self.controller.update_error,
                text_color=COLORS["danger_text"],
            )
            if self.update_progress.winfo_manager():
                self.update_progress.pack_forget()
        else:
            if self.update_progress.winfo_manager():
                self.update_progress.pack_forget()
            if self.update_msg_lbl.winfo_manager():
                self.update_msg_lbl.pack_forget()

    # -----------------------------------------------------------------------
    # Card 3: 引擎狀態與修復
    # -----------------------------------------------------------------------
    def _setup_engine_card(self) -> None:
        self.engine_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.engine_card.pack(fill="x", pady=(0, 14), padx=2)
        self.engine_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.engine_card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            inner,
            text="下載引擎狀態",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        self.ytdlp_status_lbl = ctk.CTkLabel(
            inner,
            text="yt-dlp：檢查中...",
            font=mono_font(14),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.ytdlp_status_lbl.pack(fill="x", pady=2)

        self.ffmpeg_status_lbl = ctk.CTkLabel(
            inner,
            text="FFmpeg：檢查中...",
            font=mono_font(14),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.ffmpeg_status_lbl.pack(fill="x", pady=2)

        self.deno_status_lbl = ctk.CTkLabel(
            inner,
            text="Deno：檢查中...",
            font=mono_font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.deno_status_lbl.pack(fill="x", pady=(2, 12))

        self.repair_btn = ctk.CTkButton(
            inner,
            text="檢查並更新下載引擎",
            image=get_icon("repair", size=17, variant="on_accent"),
            compound="left",
            height=46,
            width=200,
            font=font(15, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            text_color_disabled=COLORS["text_muted"],
            corner_radius=8,
            command=self._on_repair_clicked,
        )
        self.repair_btn.is_primary_action = True
        self.repair_btn.pack(anchor="w", pady=(0, 8))

        self.repair_progress = ctk.CTkProgressBar(
            inner,
            height=8,
            progress_color=COLORS["brand_accent"],
            fg_color=COLORS["border_hairline"],
        )
        self.repair_progress.set(0)

        self.repair_msg_lbl = ctk.CTkLabel(
            inner,
            text="",
            font=font(14),
            text_color=COLORS["text_secondary"],
            wraplength=520,
            anchor="w",
            justify="left",
        )

    def _on_repair_clicked(self) -> None:
        active_count, is_parsing = self.controller.busy_summary()
        if active_count > 0 or is_parsing:
            confirmed = self.ask_yes_no(
                "確認暫停下載並修復引擎",
                "修復期間會暫停所有下載與解析，完成後下載會自動繼續。\n\n確定要立即修復嗎？",
            )
            if not confirmed:
                return

        started = self.controller.start_repair()
        if started:
            self._set_primary_button_style(
                self.repair_btn,
                enabled=False,
                text="正在檢查並更新...",
            )
            if not self.repair_progress.winfo_manager():
                self.repair_progress.pack(fill="x", pady=(4, 6))
            self.repair_progress.set(0.05)
            if not self.repair_msg_lbl.winfo_manager():
                self.repair_msg_lbl.pack(fill="x", pady=(0, 8))
            self.repair_msg_lbl.configure(
                text="正在執行環境檢查、更新與二次驗證...",
                text_color=COLORS["text_secondary"],
            )

    def _refresh_engine_ui(self) -> None:
        st = self.controller.engine_status_data
        self.ytdlp_status_lbl.configure(text=f"yt-dlp：{st.get('ytdlp', '檢查中...')}")
        self.ffmpeg_status_lbl.configure(text=f"FFmpeg：{st.get('ffmpeg', '檢查中...')}")
        self.deno_status_lbl.configure(text=f"Deno：{st.get('deno', '檢查中...')}")

        r_state = self.controller.repair_state
        if r_state == "repairing":
            self._set_primary_button_style(
                self.repair_btn,
                enabled=False,
                text="正在檢查並更新...",
            )
            step_text, pct = self.controller.repair_progress
            if not self.repair_progress.winfo_manager():
                self.repair_progress.pack(fill="x", pady=(4, 6))
            self.repair_progress.set(pct)
            if not self.repair_msg_lbl.winfo_manager():
                self.repair_msg_lbl.pack(fill="x", pady=(0, 8))
            self.repair_msg_lbl.configure(text=step_text, text_color=COLORS["text_secondary"])
        elif r_state == "success":
            self._set_primary_button_style(
                self.repair_btn,
                enabled=True,
                text="檢查並更新下載引擎",
            )
            step_text, _ = self.controller.repair_progress
            if self.repair_progress.winfo_manager():
                self.repair_progress.pack_forget()
            if not self.repair_msg_lbl.winfo_manager():
                self.repair_msg_lbl.pack(fill="x", pady=(0, 8))
            self.repair_msg_lbl.configure(
                text=step_text or "檢查與更新完成",
                text_color=COLORS["status_success"],
            )
        elif r_state == "error":
            self._set_primary_button_style(
                self.repair_btn,
                enabled=True,
                text="檢查並更新下載引擎",
            )
            if self.repair_progress.winfo_manager():
                self.repair_progress.pack_forget()
            if not self.repair_msg_lbl.winfo_manager():
                self.repair_msg_lbl.pack(fill="x", pady=(0, 8))
            self.repair_msg_lbl.configure(
                text=self.controller.repair_error or "環境檢查與修復失敗。",
                text_color=COLORS["danger_text"],
            )
        else:
            self._set_primary_button_style(
                self.repair_btn,
                enabled=True,
                text="檢查並更新下載引擎",
            )

    # -----------------------------------------------------------------------
    # Card 4: 音樂存檔位置
    # -----------------------------------------------------------------------
    def _setup_folder_card(self) -> None:
        self.folder_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.folder_card.pack(fill="x", pady=(0, 14), padx=2)
        self.folder_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.folder_card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            inner,
            text="音樂存檔位置",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        self.path_lbl = ctk.CTkLabel(
            inner,
            text="",
            font=font(14),
            text_color=COLORS["text_secondary"],
            wraplength=520,
            anchor="w",
            justify="left",
        )
        self.path_lbl.pack(fill="x", pady=(0, 12))

        btn_row = ctk.CTkFrame(inner, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 8))

        self.change_folder_btn = ctk.CTkButton(
            btn_row,
            text="變更資料夾",
            image=get_icon("folder", size=16, variant="default"),
            compound="left",
            height=42,
            width=130,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_change_folder_clicked,
        )
        self.change_folder_btn.pack(side="left", padx=(0, 8))

        self.reset_folder_btn = ctk.CTkButton(
            btn_row,
            text="恢復預設",
            height=42,
            width=110,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_reset_folder_clicked,
        )
        self.reset_folder_btn.pack(side="left", padx=(0, 8))

        self.open_folder_btn = ctk.CTkButton(
            btn_row,
            text="開啟資料夾",
            image=get_icon("folder_open", size=16, variant="default"),
            compound="left",
            height=42,
            width=130,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_open_folder_clicked,
        )
        self.open_folder_btn.pack(side="left")

        self.folder_msg_lbl = ctk.CTkLabel(
            inner,
            text="",
            font=font(14),
            text_color=COLORS["status_success"],
            wraplength=520,
            anchor="w",
            justify="left",
        )

        self._refresh_folder_path()

    def _refresh_folder_path(self) -> None:
        current = self.controller.get_current_folder()
        self.path_lbl.configure(text=current)

    def _on_change_folder_clicked(self) -> None:
        current = self.controller.get_current_folder()
        chosen = self.ask_directory(title="選擇音樂存檔資料夾", initialdir=current)
        if chosen:
            ok, msg = self.controller.change_folder(chosen)
            if not self.folder_msg_lbl.winfo_manager():
                self.folder_msg_lbl.pack(fill="x", pady=(4, 0))
            self.folder_msg_lbl.configure(
                text=msg,
                text_color=COLORS["status_success"] if ok else COLORS["danger_text"],
            )
            if ok:
                self._refresh_folder_path()
                if self.on_path_changed:
                    self.on_path_changed(chosen)

    def _on_reset_folder_clicked(self) -> None:
        ok, msg = self.controller.reset_folder()
        if not self.folder_msg_lbl.winfo_manager():
            self.folder_msg_lbl.pack(fill="x", pady=(4, 0))
        self.folder_msg_lbl.configure(
            text=msg,
            text_color=COLORS["status_success"] if ok else COLORS["danger_text"],
        )
        if ok:
            new_path = self.controller.get_current_folder()
            self._refresh_folder_path()
            if self.on_path_changed:
                self.on_path_changed(new_path)

    def _on_open_folder_clicked(self) -> None:
        current = self.controller.get_current_folder()
        ok, msg = shell_actions.open_folder(current)
        if not ok:
            if not self.folder_msg_lbl.winfo_manager():
                self.folder_msg_lbl.pack(fill="x", pady=(4, 0))
            self.folder_msg_lbl.configure(text=msg, text_color=COLORS["danger_text"])

    # -----------------------------------------------------------------------
    # Card 5: Cookie 與診斷
    # -----------------------------------------------------------------------
    def _setup_diagnostics_card(self) -> None:
        self.diagnostics_card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.diagnostics_card.pack(fill="x", pady=(0, 14), padx=2)
        self.diagnostics_card.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(self.diagnostics_card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=16)
        inner.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            inner,
            text="Cookie 與問題診斷",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        self.cookie_status_lbl = ctk.CTkLabel(
            inner,
            text="Cookie 狀態：檢查中...",
            font=font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.cookie_status_lbl.pack(fill="x", pady=(0, 12))

        btn_row = ctk.CTkFrame(inner, fg_color="transparent")
        btn_row.pack(fill="x", pady=(0, 8))

        self.copy_diag_btn = ctk.CTkButton(
            btn_row,
            text="複製診斷紀錄",
            image=get_icon("copy", size=16, variant="default"),
            compound="left",
            height=42,
            width=140,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_copy_diag_clicked,
        )
        self.copy_diag_btn.pack(side="left", padx=(0, 8))

        self.open_logs_btn = ctk.CTkButton(
            btn_row,
            text="開啟紀錄資料夾",
            image=get_icon("folder_open", size=16, variant="default"),
            compound="left",
            height=42,
            width=140,
            font=font(15, bold=True),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_open_logs_clicked,
        )
        self.open_logs_btn.pack(side="left")

        self.diag_msg_lbl = ctk.CTkLabel(
            inner,
            text="",
            font=font(14),
            text_color=COLORS["status_success"],
            wraplength=520,
            anchor="w",
            justify="left",
        )

        self._refresh_cookie_status()

    def _refresh_cookie_status(self) -> None:
        st = self.controller.get_cookie_status()
        label, _, _ = describe_cookie_status(st)
        self.cookie_status_lbl.configure(text=f"Cookie 狀態：{label}")

    def _on_copy_diag_clicked(self) -> None:
        ok = self.controller.request_report()
        if ok:
            if not self.diag_msg_lbl.winfo_manager():
                self.diag_msg_lbl.pack(fill="x", pady=(4, 0))
            self.diag_msg_lbl.configure(
                text="正在產生診斷紀錄...",
                text_color=COLORS["text_secondary"],
            )

    def _on_open_logs_clicked(self) -> None:
        ok, msg = shell_actions.open_folder(get_logs_dir())
        if not ok:
            if not self.diag_msg_lbl.winfo_manager():
                self.diag_msg_lbl.pack(fill="x", pady=(4, 0))
            self.diag_msg_lbl.configure(text=msg, text_color=COLORS["danger_text"])

    # -----------------------------------------------------------------------
    # Responsive Sizing & Configuration
    # -----------------------------------------------------------------------
    def _on_configure(self, event=None) -> None:
        try:
            scaling = ctk.ScalingTracker.get_widget_scaling(self) or 1.0
            w_raw = self.winfo_width()
            available_w = max(200, int(round(w_raw / scaling)) - 48)
        except Exception:
            available_w = 520

        for lbl in (
            self.update_status_lbl,
            self.update_msg_lbl,
            self.repair_msg_lbl,
            self.path_lbl,
            self.folder_msg_lbl,
            self.diag_msg_lbl,
        ):
            try:
                lbl.configure(wraplength=available_w)
            except Exception:
                pass

    # -----------------------------------------------------------------------
    # Polling & Lifecycle
    # -----------------------------------------------------------------------
    def _schedule_poll(self) -> None:
        self._poll_step()

    def _poll_step(self) -> None:
        try:
            changed = self.controller.poll()
            if changed:
                self._refresh_engine_ui()
                self._refresh_update_ui()

            # Check one-time manual update check delivery
            manual_info = self.controller.pop_manual_checked_info()
            if manual_info is not None and self.on_update_checked:
                self.on_update_checked(manual_info)

            # Check one-time diagnostic error
            diag_err = self.controller.pop_diagnostic_error()
            if diag_err:
                if not self.diag_msg_lbl.winfo_manager():
                    self.diag_msg_lbl.pack(fill="x", pady=(4, 0))
                self.diag_msg_lbl.configure(
                    text=diag_err,
                    text_color=COLORS["danger_text"],
                )

            # Check one-time report delivery
            diag_text = self.controller.pop_diagnostic_report()
            if diag_text:
                if not self.diag_msg_lbl.winfo_manager():
                    self.diag_msg_lbl.pack(fill="x", pady=(4, 0))
                try:
                    self.write_clipboard(diag_text)
                    self.diag_msg_lbl.configure(
                        text="已複製診斷紀錄至剪貼簿",
                        text_color=COLORS["status_success"],
                    )
                except Exception as clip_exc:
                    self.diag_msg_lbl.configure(
                        text=f"複製到剪貼簿失敗：{clip_exc}",
                        text_color=COLORS["danger_text"],
                    )

            # Check one-time repaired report delivery
            repaired_rep = self.controller.pop_repaired_report()
            if repaired_rep and self.on_engine_repaired:
                self.on_engine_repaired(repaired_rep)

            # Check one-time exit for update delivery
            if self.controller.pop_exit_for_update():
                if self.on_exit_for_update:
                    self.on_exit_for_update()
        except Exception as exc:
            logger.debug("設定頁 poll 異常: %s", type(exc).__name__)

        try:
            # Also while hidden: an application update that has been started must still be able to finish
            self._poll_job = self.after(100 if self._shown else 500, self._poll_step)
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

    def on_show(self) -> None:
        """Called when Settings page becomes visible."""
        self.controller.refresh_engine_status()
        self._refresh_preferences_ui()
        self._refresh_folder_path()
        self._refresh_cookie_status()
        self._refresh_update_ui()

    def focus_update_card(self) -> None:
        """Scroll to make update card visible."""
        try:
            self.update_idletasks()
            canvas = getattr(self, "_parent_canvas", None)
            if canvas is not None and hasattr(self, "update_card"):
                bbox = canvas.bbox("all")
                total_h = (bbox[3] - bbox[1]) if bbox else 0
                if total_h <= 0:
                    total_h = self.winfo_height()
                card_y = self.update_card.winfo_y()
                fraction = max(0.0, min(1.0, float(card_y) / float(total_h))) if total_h > 0 else 0.0
                canvas.yview_moveto(fraction)
        except Exception:
            pass

    def shutdown(self) -> None:
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        self.controller.shutdown()

    def destroy(self) -> None:
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        super().destroy()

    def get_smoke_targets(self) -> Dict[str, Any]:
        """Return dict of named widgets for smoke verification."""
        return {
            "preferences_card": self.preferences_card,
            "concurrent_btn_1": self.concurrent_btn_1,
            "concurrent_btn_2": self.concurrent_btn_2,
            "concurrent_btn_3": self.concurrent_btn_3,
            "format_btn_mp3": self.format_btn_mp3,
            "format_btn_m4a": self.format_btn_m4a,
            "format_btn_opus": self.format_btn_opus,
            "cover_switch": self.cover_switch,
            **({"auto_normalize_switch": self.auto_normalize_switch} if auto_normalize.AVAILABLE else {}),
            "update_card": self.update_card,
            "version_lbl": self.version_lbl,
            "check_app_update_btn": self.check_app_update_btn,
            "apply_app_update_btn": self.apply_app_update_btn,
            "engine_card": self.engine_card,
            "ytdlp_status_lbl": self.ytdlp_status_lbl,
            "ffmpeg_status_lbl": self.ffmpeg_status_lbl,
            "deno_status_lbl": self.deno_status_lbl,
            "repair_btn": self.repair_btn,
            "folder_card": self.folder_card,
            "path_lbl": self.path_lbl,
            "change_folder_btn": self.change_folder_btn,
            "reset_folder_btn": self.reset_folder_btn,
            "open_folder_btn": self.open_folder_btn,
            "diagnostics_card": self.diagnostics_card,
            "cookie_status_lbl": self.cookie_status_lbl,
            "copy_diag_btn": self.copy_diag_btn,
            "open_logs_btn": self.open_logs_btn,
        }
