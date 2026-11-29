# -*- coding: utf-8 -*-
"""
Placeholder view components for transitional milestone M7:
QueuePlaceholderView (下載佇列佔位頁) and SettingsPlaceholderView (系統設定入口頁).
Card style with 12px corner radius, 1px border, single-dark tokens.
"""

from typing import Callable, Optional
import customtkinter as ctk

from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, font


class QueuePlaceholderView(ctk.CTkFrame):
    """
    Placeholder view for download queue management (M7 transitional view).
    Displays current task statistics and future roadmap note.
    """

    def __init__(self, parent):
        super().__init__(parent, fg_color="transparent")
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        card.grid(row=0, column=0, sticky="nsew", padx=24, pady=24)
        card.grid_columnconfigure(0, weight=1)

        self.title_lbl = ctk.CTkLabel(
            card,
            text="下載佇列",
            font=font(18, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.title_lbl.pack(anchor="w", padx=28, pady=(28, 8))

        self.desc_lbl = ctk.CTkLabel(
            card,
            text="完整的佇列管理頁將在後續版本提供。",
            font=font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.desc_lbl.pack(anchor="w", padx=28, pady=(0, 16))

        self.counts_lbl = ctk.CTkLabel(
            card,
            text="等待中與下載中 0 項，已完成 0 項，失敗 0 項",
            font=font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.counts_lbl.pack(anchor="w", padx=28, pady=(0, 28))

    def update_counts(
        self, pending_active: int, completed: int, failed: int
    ) -> None:
        """Update displayed task statistics."""
        self.counts_lbl.configure(
            text=f"等待中與下載中 {pending_active} 項，已完成 {completed} 項，失敗 {failed} 項"
        )


class SettingsPlaceholderView(ctk.CTkFrame):
    """
    Placeholder / launcher view for application settings (M7 transitional view).
    Provides access to legacy HelpDialog for configuration and repair.
    """

    def __init__(
        self, parent, on_open_settings: Optional[Callable[[], None]] = None
    ):
        super().__init__(parent, fg_color="transparent")
        self.on_open_settings = on_open_settings
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(0, weight=1)

        card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        card.grid(row=0, column=0, sticky="nsew", padx=24, pady=24)
        card.grid_columnconfigure(0, weight=1)

        self.title_lbl = ctk.CTkLabel(
            card,
            text="系統設定",
            font=font(18, bold=True),
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.title_lbl.pack(anchor="w", padx=28, pady=(28, 8))

        self.desc_lbl = ctk.CTkLabel(
            card,
            text="在此可調整存檔位置、管理 Cookie 與進行引擎診斷與修復。",
            font=font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.desc_lbl.pack(anchor="w", padx=28, pady=(0, 24))

        self.open_settings_button = ctk.CTkButton(
            card,
            text="開啟設定與修復",
            image=get_icon("settings", size=18, variant="on_accent"),
            compound="left",
            height=44,
            font=font(15, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._handle_open_settings,
        )
        self.open_settings_button.is_primary_action = True
        self.open_settings_button.pack(anchor="w", padx=28, pady=(0, 28))

    def _handle_open_settings(self) -> None:
        if self.on_open_settings:
            self.on_open_settings()
