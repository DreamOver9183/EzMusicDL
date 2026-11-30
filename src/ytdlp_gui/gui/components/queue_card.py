# -*- coding: utf-8 -*-
"""
Queue Card - Reusable card widget representing a single download task.
Supports in-place updates, thumbnail loading via slot registry, action buttons,
and precise Fluent dark styling.
"""

from typing import Any, Callable, Dict, Optional

import customtkinter as ctk
from PIL import ImageOps

from ytdlp_gui.gui.icons import get_placeholder_thumb
from ytdlp_gui.gui.queue_view_model import CardModel, row_detail_text
from ytdlp_gui.gui.theme import COLORS, font, mono_font

_STATUS_COLORS: Dict[str, str] = {
    "waiting": "text_secondary",
    "downloading": "status_downloading",
    "converting": "status_converting",
    "embedding_cover": "status_converting",
    "normalizing": "status_converting",
    "completed": "status_success",
    "failed": "danger_text",
    "cancelled": "text_muted",
}


def scaled_measure(widget: Any, ctk_font: Any) -> Callable[[str], int]:
    """
    Return a text measurement function taking widget font scaling into account.
    Directly measures text width via Tcl font measure on the widget's window.
    """
    desc = widget._apply_font_scaling(ctk_font)

    def _measure(text: str) -> int:
        return int(widget.tk.call("font", "measure", desc, "-displayof", widget._w, text))

    return _measure


def fit_text(text: str, max_px: int, measure: Callable[[str], int]) -> str:
    """
    Fit text within max_px pixel width using ellipsis '…' if truncated.
    Uses binary search for efficiency.
    """
    if not text or max_px <= 0:
        return ""
    if measure(text) <= max_px:
        return text

    ellipsis = "…"
    if measure(ellipsis) > max_px:
        return ""

    low = 0
    high = len(text)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid] + ellipsis
        if measure(candidate) <= max_px:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


class QueueCard(ctk.CTkFrame):
    """
    Card representing a download item.
    Updates in-place via update_model() without recreating the widget tree.
    """

    def __init__(
        self,
        parent: Any,
        model: CardModel,
        thumbnail_loader: Any,
        on_cancel: Callable[[str], None],
        on_retry: Callable[[str], None],
        on_remove: Callable[[str], None],
        on_open_folder: Callable[[str], None],
        detailed: bool = False,
        **kwargs,
    ):
        super().__init__(
            parent,
            fg_color=COLORS["bg_elevated"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
            **kwargs,
        )
        self.model = model
        self.thumbnail_loader = thumbnail_loader
        self.on_cancel = on_cancel
        self.on_retry = on_retry
        self.on_remove = on_remove
        self.on_open_folder = on_open_folder
        self.detailed = detailed

        self._current_thumb_url: str = ""
        self._last_width: int = 0
        self._title_font = font(14, bold=True)
        self._note_font = font(12)
        self._detail_font = font(12)
        self._detail_mono_font = mono_font(12)
        self._detail_mono_bold_font = mono_font(12, bold=True)

        self._raw_title: str = model.title
        self._raw_note: str = self._build_note_text(model)

        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_columnconfigure(2, weight=0)

        # -------------------------------------------------------------------
        # Row 0, 1, 2 (Col 0): Thumbnail spanning 3 rows
        # -------------------------------------------------------------------
        self.thumb_label = ctk.CTkLabel(
            self,
            text="",
            image=get_placeholder_thumb(64, 36),
            width=64,
            height=36,
        )
        self.thumb_label.grid(row=0, column=0, rowspan=3, padx=(12, 10), pady=(8, 8), sticky="w")

        # -------------------------------------------------------------------
        # Row 0 (Col 1-2): Title (takes up all remaining width)
        # -------------------------------------------------------------------
        self.title_label = ctk.CTkLabel(
            self,
            text="",
            font=self._title_font,
            text_color=COLORS["text_primary"],
            anchor="w",
        )
        self.title_label.grid(row=0, column=1, columnspan=2, sticky="ew", padx=(0, 12), pady=(8, 2))

        # -------------------------------------------------------------------
        # Row 1 (Col 1): Meta frame (format badge, status label, note label)
        # -------------------------------------------------------------------
        self.meta_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.meta_frame.grid(row=1, column=1, sticky="w", padx=(0, 8), pady=(2, 2))

        self.format_badge = ctk.CTkLabel(
            self.meta_frame,
            text=model.format_label,
            font=font(12),
            text_color=COLORS["text_secondary"],
            fg_color=COLORS["bg_input"],
            corner_radius=4,
            padx=6,
            pady=1,
        )
        self.format_badge.pack(side="left", padx=(0, 6))

        status_col = _STATUS_COLORS.get(model.status_key, "text_secondary")
        self.status_label = ctk.CTkLabel(
            self.meta_frame,
            text=model.status_text,
            font=font(12, bold=True),
            text_color=COLORS[status_col],
        )
        self.status_label.pack(side="left", padx=(0, 6))

        note_color = "danger_text" if model.status_key == "failed" else "text_muted"
        self.note_label = ctk.CTkLabel(
            self.meta_frame,
            text="",
            font=self._note_font,
            text_color=COLORS[note_color],
        )

        # -------------------------------------------------------------------
        # Row 1 (Col 2): Percentage and speed (fixed width, right-aligned, mono_font)
        # -------------------------------------------------------------------
        self.stat_frame = ctk.CTkFrame(self, fg_color="transparent", width=120, height=28)
        self.stat_frame.pack_propagate(False)
        self.stat_frame.grid(row=1, column=2, sticky="e", padx=(0, 12), pady=(2, 2))

        self.percent_label = ctk.CTkLabel(
            self.stat_frame,
            text="",
            font=mono_font(13, bold=True),
            text_color=COLORS["text_primary"],
            anchor="e",
        )
        self.speed_label = ctk.CTkLabel(
            self.stat_frame,
            text="",
            font=mono_font(12),
            text_color=COLORS["text_secondary"],
            anchor="e",
        )
        if model.percent_text:
            self.percent_label.configure(text=model.percent_text)
            self.percent_label.pack(side="right")
        if model.speed_text:
            self.speed_label.configure(text=model.speed_text)
            self.speed_label.pack(side="right", padx=(0, 6))

        # -------------------------------------------------------------------
        # Row 2 (Col 1): Progress bar (stretched)
        # -------------------------------------------------------------------
        self.progress_bar = ctk.CTkProgressBar(
            self,
            height=4,
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["status_downloading"],
        )
        self.progress_bar.set(model.progress)
        if model.status_key in ("waiting", "downloading", "converting", "embedding_cover", "normalizing"):
            self.progress_bar.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(4, 8))

        # -------------------------------------------------------------------
        # Row 2 (Col 2): Action buttons (right-aligned)
        # -------------------------------------------------------------------
        self.action_frame = ctk.CTkFrame(self, fg_color="transparent")
        action_sticky = "ne" if (self.detailed and model.status_key in ("completed", "failed")) else "e"
        self.action_frame.grid(row=2, column=2, sticky=action_sticky, padx=(0, 12), pady=(2, 8))

        self.btn_cancel = ctk.CTkButton(
            self.action_frame,
            text="取消",
            height=38,
            width=64,
            font=font(13),
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=lambda: self.on_cancel(self.model.id),
        )

        self.btn_retry = ctk.CTkButton(
            self.action_frame,
            text="重試",
            height=38,
            width=64,
            font=font(13),
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=lambda: self.on_retry(self.model.id),
        )

        self.btn_remove = ctk.CTkButton(
            self.action_frame,
            text="移除",
            height=38,
            width=64,
            font=font(13),
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=lambda: self.on_remove(self.model.id),
        )

        self.btn_open_folder = ctk.CTkButton(
            self.action_frame,
            text="開啟資料夾",
            height=38,
            width=88,
            font=font(13),
            fg_color=COLORS["bg_input"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=lambda: self.on_open_folder(
                self.model.saved_filepath or self.model.output_path
            ),
        )

        self._sync_action_buttons(model.actions)

        if self.detailed:
            self.detailed_frame = ctk.CTkFrame(self, fg_color="transparent")
            self.detail_line1_lbl = ctk.CTkLabel(
                self.detailed_frame,
                text="",
                anchor="w",
            )
            self.detail_line1_lbl.pack(fill="x", anchor="w", pady=(1, 1))

            self.detail_line2_lbl = ctk.CTkLabel(
                self.detailed_frame,
                text="",
                anchor="w",
                justify="left",
            )
            self.detail_line2_lbl.pack(fill="x", anchor="w", pady=(1, 2))

            self._sync_detailed_section(model)

        self._request_thumbnail(model.thumbnail)
        self._update_text_fitting()

        self.bind("<Configure>", self._on_configure)

    def _build_note_text(self, model: CardModel) -> str:
        if model.status_key == "completed":
            return model.note
        if not self.detailed and model.status_key == "failed":
            return model.error_title or model.error_message or ""
        return ""

    def _sync_detailed_section(self, model: CardModel) -> None:
        if not self.detailed:
            return
        if model.status_key in ("completed", "failed"):
            line1, line2 = row_detail_text(model)
            if model.status_key == "completed":
                self.detail_line1_lbl.configure(
                    font=self._detail_font,
                    text_color=COLORS["text_secondary"],
                    text=line1,
                    wraplength=0,
                )
                if line2:
                    self.detail_line2_lbl.configure(
                        font=self._detail_mono_font,
                        text_color=COLORS["text_muted"],
                        text=line2,
                        wraplength=0,
                    )
                    if not self.detail_line2_lbl.winfo_manager():
                        self.detail_line2_lbl.pack(fill="x", anchor="w", pady=(1, 2))
                else:
                    self.detail_line2_lbl.configure(text="")
                    if self.detail_line2_lbl.winfo_manager():
                        self.detail_line2_lbl.pack_forget()
            else:
                self.detail_line1_lbl.configure(
                    font=self._detail_mono_bold_font,
                    text_color=COLORS["danger_text"],
                    text=line1,
                    wraplength=0,
                )
                if line2:
                    self.detail_line2_lbl.configure(
                        font=self._detail_font,
                        text_color=COLORS["text_secondary"],
                        text=line2,
                    )
                    if not self.detail_line2_lbl.winfo_manager():
                        self.detail_line2_lbl.pack(fill="x", anchor="w", pady=(1, 2))
                else:
                    self.detail_line2_lbl.configure(text="")
                    if self.detail_line2_lbl.winfo_manager():
                        self.detail_line2_lbl.pack_forget()

            if not self.detailed_frame.winfo_manager():
                self.detailed_frame.grid(row=2, column=1, sticky="new", padx=(0, 8), pady=(2, 8))
        else:
            if self.detailed_frame.winfo_manager():
                self.detailed_frame.grid_forget()

    def _update_text_fitting(self, width: Optional[int] = None) -> None:
        card_w = width or self.winfo_width()
        if card_w <= 10:
            card_w = 436

        scaling = 1.0
        if hasattr(self, "_get_widget_scaling"):
            try:
                scaling = self._get_widget_scaling()
            except Exception:
                scaling = 1.0

        # 1. Fit title
        avail_title = max(20, card_w - int(86 * scaling) - int(12 * scaling))
        measure_title = scaled_measure(self, self._title_font)
        fitted_title = fit_text(self._raw_title, avail_title, measure_title)
        self.title_label.configure(text=fitted_title)

        # 2. Fit note
        if self._raw_note:
            badge_w = self.format_badge.winfo_reqwidth() + int(6 * scaling)
            status_w = self.status_label.winfo_reqwidth() + int(6 * scaling)
            row1_action_w = 0
            if self.action_frame.winfo_manager():
                row1_action_w = self.action_frame.winfo_reqwidth()
            row1_right = max(self.stat_frame.winfo_reqwidth(), row1_action_w) + int(12 * scaling)
            avail_row1_left = max(20, card_w - int(86 * scaling) - row1_right - int(8 * scaling))
            # note_label is packed with 4px of right padding; keep a matching margin
            avail_note = max(0, avail_row1_left - badge_w - status_w - int(8 * scaling))
            measure_note = scaled_measure(self, self._note_font)
            fitted_note = fit_text(self._raw_note, avail_note, measure_note)
            note_color = "danger_text" if self.model.status_key == "failed" else "text_muted"
            self.note_label.configure(text=fitted_note, text_color=COLORS[note_color])
            if fitted_note:
                if not self.note_label.winfo_manager():
                    self.note_label.pack(side="left", padx=(0, 4))
            else:
                if self.note_label.winfo_manager():
                    self.note_label.pack_forget()
        else:
            self.note_label.configure(text="")
            if self.note_label.winfo_manager():
                self.note_label.pack_forget()

        # 3. Fit detailed section
        if self.detailed and self.detailed_frame.winfo_manager():
            action_w = 0
            if self.action_frame.winfo_manager():
                action_w = max(self.action_frame.winfo_width(), self.action_frame.winfo_reqwidth())
            if action_w <= 1:
                if "open_folder" in self.model.actions:
                    action_w = int(94 * scaling)
                elif "retry" in self.model.actions or "remove" in self.model.actions:
                    action_w = int(140 * scaling)
                elif "cancel" in self.model.actions:
                    action_w = int(70 * scaling)
                else:
                    action_w = 0

            right_col = max(self.stat_frame.winfo_reqwidth(), action_w) + int(12 * scaling)
            avail_detail = max(20, card_w - int(86 * scaling) - right_col - int(8 * scaling) - int(4 * scaling))
            if self.model.status_key == "completed":
                raw_path = self.model.saved_filepath or self.model.output_path or ""
                measure_detail = scaled_measure(self, self._detail_font)
                fitted_path = fit_text(raw_path, avail_detail, measure_detail)
                self.detail_line1_lbl.configure(text=fitted_path)
            elif self.model.status_key == "failed":
                line1, _ = row_detail_text(self.model)
                measure_mono = scaled_measure(self, self._detail_mono_bold_font)
                fitted_code = fit_text(line1, avail_detail, measure_mono)
                self.detail_line1_lbl.configure(text=fitted_code)
                if self.detail_line2_lbl.winfo_manager():
                    logical_wraplength = int(avail_detail / scaling) if scaling > 0 else avail_detail
                    self.detail_line2_lbl.configure(wraplength=logical_wraplength)

    def _on_configure(self, event) -> None:
        w = self.winfo_width()
        if w > 20 and w != self._last_width:
            self._last_width = w
            self._update_text_fitting(w)

    def _sync_action_buttons(self, actions: tuple) -> None:
        button_map = {
            "cancel": self.btn_cancel,
            "retry": self.btn_retry,
            "remove": self.btn_remove,
            "open_folder": self.btn_open_folder,
        }
        for act, btn in button_map.items():
            if act in actions:
                if not btn.winfo_manager():
                    btn.pack(side="left", padx=3)
            else:
                if btn.winfo_manager():
                    btn.pack_forget()

    def _request_thumbnail(self, url: str) -> None:
        clean_url = (url or "").strip()
        if clean_url == self._current_thumb_url:
            return
        self._current_thumb_url = clean_url
        self.thumb_label.configure(image=get_placeholder_thumb(64, 36))
        if clean_url:
            self.thumbnail_loader.request(self, clean_url, self._apply_thumbnail)
        else:
            self.thumbnail_loader.release(self)

    def _apply_thumbnail(self, pil_image: Any) -> None:
        try:
            fitted = ImageOps.fit(pil_image, (64, 36))
            ctk_img = ctk.CTkImage(light_image=fitted, dark_image=fitted, size=(64, 36))
            self.thumb_label.configure(image=ctk_img)
        except Exception:
            pass

    def update_model(self, new_model: CardModel) -> None:
        """In-place update of widget attributes without recreating components."""
        old_model = self.model
        self.model = new_model
        self._raw_title = new_model.title
        self._raw_note = self._build_note_text(new_model)

        if new_model.format_label != old_model.format_label:
            self.format_badge.configure(text=new_model.format_label)

        if new_model.status_key != old_model.status_key or new_model.status_text != old_model.status_text:
            status_col = _STATUS_COLORS.get(new_model.status_key, "text_secondary")
            self.status_label.configure(
                text=new_model.status_text,
                text_color=COLORS[status_col],
            )

        # Progress bar & Action frame sticky
        if new_model.status_key in ("waiting", "downloading", "converting", "embedding_cover", "normalizing"):
            self.progress_bar.set(new_model.progress)
            if not self.progress_bar.winfo_manager():
                self.progress_bar.grid(row=2, column=1, sticky="ew", padx=(0, 8), pady=(4, 8))
            self.action_frame.grid(row=2, column=2, sticky="e", padx=(0, 12), pady=(2, 8))
        else:
            if self.progress_bar.winfo_manager():
                self.progress_bar.grid_forget()
            action_sticky = "ne" if (self.detailed and new_model.status_key in ("completed", "failed")) else "e"
            self.action_frame.grid(row=2, column=2, sticky=action_sticky, padx=(0, 12), pady=(2, 8))

        # Stats (percent and speed)
        if new_model.percent_text:
            self.percent_label.configure(text=new_model.percent_text)
            if not self.percent_label.winfo_manager():
                self.percent_label.pack(side="right")
        else:
            self.percent_label.configure(text="")
            if self.percent_label.winfo_manager():
                self.percent_label.pack_forget()

        if new_model.speed_text:
            self.speed_label.configure(text=new_model.speed_text)
            if not self.speed_label.winfo_manager():
                self.speed_label.pack(side="right", padx=(0, 6))
        else:
            self.speed_label.configure(text="")
            if self.speed_label.winfo_manager():
                self.speed_label.pack_forget()

        if new_model.actions != old_model.actions:
            self._sync_action_buttons(new_model.actions)

        if new_model.thumbnail != old_model.thumbnail:
            self._request_thumbnail(new_model.thumbnail)

        if self.detailed:
            self._sync_detailed_section(new_model)

        self._update_text_fitting()

    def destroy(self) -> None:
        try:
            self.thumbnail_loader.release(self)
        except Exception:
            pass
        super().destroy()
