# -*- coding: utf-8 -*-
"""
Batch Import Dialog - Modal window for pasting and queueing multiple YouTube URLs.
Provides line-by-line validation feedback, format preservation, and dark titlebar styling.
"""

import logging
from typing import Any, Callable, Optional

import customtkinter as ctk

from ytdlp_gui.gui.theme import COLORS, apply_windows_titlebar, font
from ytdlp_gui.gui.workbench_controller import (
    BatchImportSummary,
    describe_batch_summary,
)

logger = logging.getLogger(__name__)

IMPORT_FAILED_MESSAGE = "匯入失敗，請稍後再試。\n詳細原因可在「系統設定」頁複製診斷紀錄查看。"
# Logical pixels: the 460px minimum dialog width minus the 20px side paddings
SUMMARY_WRAP_WIDTH = 420


class BatchDialog(ctk.CTkToplevel):
    """Modal dialog for pasting multiple YouTube URLs for batch download."""

    def __init__(
        self,
        parent: Any,
        controller: Any,
        audio_format: Optional[str] = None,
        embed_thumbnail: Optional[bool] = None,
        on_imported: Optional[Callable[[int], None]] = None,
        **kwargs,
    ):
        super().__init__(parent, **kwargs)
        self.controller = controller
        self.audio_format = audio_format
        self.embed_thumbnail = embed_thumbnail
        self.on_imported = on_imported

        self.title("批次匯入網址")
        self.configure(fg_color=COLORS["bg_surface"])
        self.geometry("540x500")
        self.minsize(460, 420)
        self.transient(parent)
        self.grab_set()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # 1. Header instructions
        self.instruction_label = ctk.CTkLabel(
            self,
            text="一行一個 YouTube 網址，單次最多 50 首：",
            font=font(14),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.instruction_label.grid(row=0, column=0, padx=20, pady=(16, 8), sticky="w")

        # 2. Text input
        self.textbox = ctk.CTkTextbox(
            self,
            font=font(13),
            fg_color=COLORS["bg_input"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
        )
        self.textbox.grid(row=1, column=0, padx=20, pady=(0, 10), sticky="nsew")
        self.grid_rowconfigure(1, weight=1)

        # 3. Summary feedback area
        self.summary_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.summary_frame.grid(row=2, column=0, padx=20, pady=(0, 10), sticky="nsew")
        self.summary_frame.grid_columnconfigure(0, weight=1)

        self.summary_labels_box = ctk.CTkFrame(self.summary_frame, fg_color="transparent")
        self.summary_labels_box.pack(fill="x")

        # 4. Action buttons bar
        self.btn_bar = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_bar.grid(row=3, column=0, padx=20, pady=(0, 16), sticky="e")

        self.btn_cancel = ctk.CTkButton(
            self.btn_bar,
            text="取消",
            height=38,
            width=80,
            font=font(14),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self.destroy,
        )
        self.btn_cancel.pack(side="left", padx=(0, 10))

        self.btn_submit = ctk.CTkButton(
            self.btn_bar,
            text="加入佇列",
            height=44,
            width=110,
            font=font(14, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self._on_submit,
        )
        self.btn_submit.is_primary_action = True
        self.btn_submit.pack(side="left")

        self.after(50, lambda: apply_windows_titlebar(self))

    def _on_submit(self) -> None:
        text = self.textbox.get("1.0", "end")

        for child in self.summary_labels_box.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass

        try:
            summary: BatchImportSummary = self.controller.request_batch(
                text,
                audio_format=self.audio_format,
                embed_thumbnail=self.embed_thumbnail,
            )
        except Exception:
            logger.exception("批次匯入失敗")
            lbl = ctk.CTkLabel(
                self.summary_labels_box,
                text=IMPORT_FAILED_MESSAGE,
                font=font(13),
                text_color=COLORS["danger_text"],
                anchor="w",
                justify="left",
                wraplength=SUMMARY_WRAP_WIDTH,
            )
            lbl.pack(anchor="w", pady=1)
            return

        lines = describe_batch_summary(summary)
        if summary.added > 0 and len(lines) == 1:
            # Everything is on its way; a question about duplicates would be behind this window
            self.destroy()
            return
        if summary.added > 0:
            lines[0] = f"已送出 {summary.added} 首，結果顯示在「網址解析」頁"
        if not lines:
            lbl = ctk.CTkLabel(
                self.summary_labels_box,
                text="未輸入有效內容",
                font=font(13),
                text_color=COLORS["danger_text"],
                anchor="w",
            )
            lbl.pack(anchor="w", pady=1)
        else:
            for line in lines:
                color_key = "status_success" if "已送出" in line else "text_secondary"
                lbl = ctk.CTkLabel(
                    self.summary_labels_box,
                    text=line,
                    font=font(13),
                    text_color=COLORS[color_key],
                    anchor="w",
                )
                lbl.pack(anchor="w", pady=1)

        if summary.added > 0:
            self.textbox.delete("1.0", "end")
            if self.on_imported:
                try:
                    self.on_imported(summary.added)
                except Exception:
                    pass
