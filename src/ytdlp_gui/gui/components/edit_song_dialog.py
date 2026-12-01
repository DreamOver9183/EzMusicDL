# -*- coding: utf-8 -*-
"""Change title and artist of a song before it is added. Nothing is suggested without being asked for."""

from typing import Any, Callable

import customtkinter as ctk

from ytdlp_gui.core.title_cleaner import suggest
from ytdlp_gui.gui.theme import COLORS, apply_windows_titlebar, font

MAX_LENGTH = 300


class EditSongDialog(ctk.CTkToplevel):
    def __init__(
        self,
        parent: Any,
        original_title: str,
        uploader: str,
        title: str,
        artist: str,
        on_save: Callable[[str, str], None],
        **kwargs,
    ):
        super().__init__(parent, **kwargs)
        self.original_title, self.uploader = original_title, uploader
        self._on_save = on_save
        self._shown = (title, artist)
        self.title("修改歌名與演出者")
        self.configure(fg_color=COLORS["bg_surface"])
        self.geometry("520x280")
        self.minsize(440, 272)
        self.transient(parent)
        self.grid_columnconfigure(0, weight=1)

        self.title_entry = self._field(0, "歌名（也是檔名）", title)
        self.artist_entry = self._field(2, "演出者（留空就使用頻道名稱）", artist)
        self.note = ctk.CTkLabel(
            self,
            text="會寫入檔名與標籤；檔名中不能使用的字元會自動替換。",
            font=font(13),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.note.grid(row=4, column=0, sticky="w", padx=20, pady=(0, 10))

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=5, column=0, sticky="ew", padx=20, pady=(0, 16))
        bar.grid_columnconfigure(2, weight=1)
        self.suggest_button = self._button(bar, "套用建議", 92, self._on_suggest)
        self.suggest_button.grid(row=0, column=0, padx=(0, 8))
        self.reset_button = self._button(bar, "還原", 72, self._on_reset)
        self.reset_button.grid(row=0, column=1)
        self.cancel_button = self._button(bar, "取消", 72, self.destroy)
        self.cancel_button.grid(row=0, column=3, padx=(0, 8))
        self.save_button = ctk.CTkButton(
            bar,
            text="儲存",
            height=44,
            width=88,
            font=font(14, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._save,
        )
        self.save_button.is_primary_action = True
        self.save_button.grid(row=0, column=4)
        self.bind("<Return>", lambda event: self._save())
        self.bind("<Escape>", lambda event: self.destroy())
        self.after(50, lambda: apply_windows_titlebar(self))
        self.after(80, self._take_focus)

    def _field(self, row: int, label: str, value: str) -> ctk.CTkEntry:
        ctk.CTkLabel(self, text=label, font=font(14), text_color=COLORS["text_primary"], anchor="w").grid(
            row=row, column=0, sticky="w", padx=20, pady=(16 if row == 0 else 4, 4)
        )
        entry = ctk.CTkEntry(
            self,
            height=40,
            font=font(14),
            fg_color=COLORS["bg_input"],
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
        )
        entry.grid(row=row + 1, column=0, sticky="ew", padx=20, pady=(0, 8))
        entry.insert(0, value)
        return entry

    @staticmethod
    def _button(parent: Any, text: str, width: int, command: Callable[[], None]) -> ctk.CTkButton:
        return ctk.CTkButton(
            parent,
            text=text,
            height=38,
            width=width,
            font=font(14),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=command,
        )

    def _take_focus(self) -> None:
        try:
            self.grab_set()
            self.title_entry.focus_set()
        except Exception:
            pass  # closed meanwhile

    def _set(self, title: str, artist: str) -> None:
        for entry, value in ((self.title_entry, title), (self.artist_entry, artist)):
            entry.delete(0, "end")
            entry.insert(0, value)

    def _on_suggest(self) -> None:
        suggestion = suggest(self.original_title, self.uploader)
        self._set(suggestion.title, suggestion.artist)

    def _on_reset(self) -> None:
        self._set(self.original_title, "")

    def _save(self) -> None:
        title = " ".join(self.title_entry.get().split())[:MAX_LENGTH]
        artist = " ".join(self.artist_entry.get().split())[:MAX_LENGTH]
        # Only what the user typed is a change, not the spaces that were tidied up
        if self.title_entry.get() == self._shown[0]:
            title = self._shown[0]
        elif self.title_entry.get() == self.original_title:
            title = self.original_title
        self._on_save("" if title == self.original_title else title, artist)
        self.destroy()
