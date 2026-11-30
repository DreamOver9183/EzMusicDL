# -*- coding: utf-8 -*-
"""
Sidebar navigation component - 6 primary destinations:
parse (網址解析), queue (下載佇列), library (我的音樂), normalize (音量標準化), history (下載紀錄),
settings (系統設定).
Fixed 168px width, single-dark Fluent tokens, zero Tk root at import time.
"""

from typing import Callable, Dict, Optional
import customtkinter as ctk

from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, font, mono_font


class SidebarNav(ctk.CTkFrame):
    """Left sidebar navigation panel with fixed width (168px) and vertical layout."""

    TOP_ITEMS = [
        ("parse", "網址解析", "search"),
        ("queue", "下載佇列", "queue"),
        ("library", "我的音樂", "music"),
        ("normalize", "音量標準化", "volume"),
        ("history", "下載紀錄", "history"),
    ]
    BOTTOM_ITEM = ("settings", "系統設定", "settings")

    def __init__(self, parent, on_select: Optional[Callable[[str], None]] = None):
        super().__init__(
            parent,
            width=168,
            fg_color=COLORS["bg_chrome"],
            corner_radius=0,
        )
        self.pack_propagate(False)
        self.grid_propagate(False)

        self.on_select = on_select
        self._selected_key = "parse"

        self.nav_buttons: Dict[str, ctk.CTkButton] = {}
        self._items: Dict[str, dict] = {}
        self._badges: Dict[str, ctk.CTkLabel] = {}

        # 1px right hairline border
        divider = ctk.CTkFrame(
            self,
            width=1,
            fg_color=COLORS["border_hairline"],
            corner_radius=0,
        )
        divider.pack(side="right", fill="y")

        # Content container
        nav_body = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        nav_body.pack(side="left", fill="both", expand=True)

        top_container = ctk.CTkFrame(nav_body, fg_color="transparent", corner_radius=0)
        top_container.pack(side="top", fill="x", pady=(12, 0))

        bottom_container = ctk.CTkFrame(nav_body, fg_color="transparent", corner_radius=0)
        bottom_container.pack(side="bottom", fill="x", pady=(0, 12))

        for key, title, glyph in self.TOP_ITEMS:
            self._create_nav_row(top_container, key, title, glyph)

        b_key, b_title, b_glyph = self.BOTTOM_ITEM
        self._create_nav_row(bottom_container, b_key, b_title, b_glyph)

        self.select("parse")

    def _create_nav_row(
        self, parent: ctk.CTkFrame, key: str, title: str, glyph: str
    ) -> None:
        row = ctk.CTkFrame(
            parent,
            height=44,
            fg_color="transparent",
            corner_radius=0,
        )
        row.pack(side="top", fill="x", pady=2)
        row.pack_propagate(False)

        # 3px left active indicator strip
        indicator = ctk.CTkFrame(
            row,
            width=3,
            fg_color="transparent",
            corner_radius=0,
        )
        indicator.pack(side="left", fill="y")

        # Badge label (for queue and library)
        badge_lbl: Optional[ctk.CTkLabel] = None
        if key in ("queue", "library"):
            badge_lbl = ctk.CTkLabel(
                row,
                text="",
                width=24,
                height=20,
                corner_radius=8,
                fg_color=COLORS["bg_elevated"],
                text_color=COLORS["text_primary"],
                font=mono_font(12, bold=True),
            )
            self._badges[key] = badge_lbl
            badge_lbl.bind("<Button-1>", lambda e, k=key: self._on_item_click(k))

        btn = ctk.CTkButton(
            row,
            text=title,
            image=get_icon(glyph, size=18, variant="muted"),
            compound="left",
            anchor="w",
            width=80,
            height=44,
            font=font(14),
            fg_color="transparent",
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_secondary"],
            corner_radius=0,
            command=lambda k=key: self._on_item_click(k),
        )
        btn.pack(side="left", fill="both", expand=True, padx=(4, 2))

        row.bind("<Button-1>", lambda e, k=key: self._on_item_click(k))
        indicator.bind("<Button-1>", lambda e, k=key: self._on_item_click(k))

        self.nav_buttons[key] = btn
        self._items[key] = {
            "glyph": glyph,
            "row": row,
            "indicator": indicator,
            "btn": btn,
        }

    def _on_item_click(self, key: str) -> None:
        self.select(key)
        if self.on_select:
            self.on_select(key)

    def select(self, key: str) -> None:
        """Update visual active state without triggering on_select callback."""
        if key not in self._items:
            return
        self._selected_key = key

        for k, meta in self._items.items():
            is_active = (k == key)
            if is_active:
                meta["row"].configure(fg_color=COLORS["brand_subtle"])
                meta["indicator"].configure(fg_color=COLORS["brand_accent"])
                meta["btn"].configure(
                    fg_color=COLORS["brand_subtle"],
                    hover_color=COLORS["brand_subtle"],
                    text_color=COLORS["text_primary"],
                    image=get_icon(meta["glyph"], size=18, variant="brand"),
                )
            else:
                meta["row"].configure(fg_color="transparent")
                meta["indicator"].configure(fg_color="transparent")
                meta["btn"].configure(
                    fg_color="transparent",
                    hover_color=COLORS["bg_control_hover"],
                    text_color=COLORS["text_secondary"],
                    image=get_icon(meta["glyph"], size=18, variant="muted"),
                )

    def set_badge(self, key: str, count: int) -> None:
        """
        Set numeric badge on queue or library navigation items.

        0 or negative hides the badge; > 999 displays '999+'.
        """
        if key not in self._badges:
            return
        badge_lbl = self._badges[key]
        btn = self.nav_buttons[key]

        if count <= 0:
            badge_lbl.pack_forget()
            return

        txt = "999+" if count > 999 else str(count)
        badge_lbl.configure(text=txt)
        badge_lbl.pack_forget()
        badge_lbl.pack(side="right", padx=(0, 8), before=btn)
