# -*- coding: utf-8 -*-
"""
Queue Panel - Live download queue panel (right column of Workbench).
Provides real-time task cards, incremental diff rendering, and navigation to the full queue page.
"""

import logging
from typing import Any, Callable, Dict, List, Optional

import customtkinter as ctk

from ytdlp_gui.gui.components.queue_card import QueueCard
from ytdlp_gui.gui.queue_view_model import (
    CardModel,
    build_card_model,
    order_for_live_panel,
    plan_card_updates,
    summarize,
)
from ytdlp_gui.gui.theme import COLORS, font
from ytdlp_gui.utils.shell_actions import reveal_file

logger = logging.getLogger(__name__)

FIRST_CARDS = 6
MORE_CARDS = 1


class QueuePanel(ctk.CTkFrame):
    """Right-side live download queue panel."""

    def __init__(
        self,
        parent: Any,
        download_manager: Any,
        thumbnail_loader: Any,
        on_show_queue_page: Optional[Callable[[], None]] = None,
        **kwargs,
    ):
        super().__init__(
            parent,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
            **kwargs,
        )
        self.download_manager = download_manager
        self.thumbnail_loader = thumbnail_loader
        self.on_show_queue_page = on_show_queue_page or (lambda: None)

        self.render_count: int = 0
        self._last_models: List[CardModel] = []
        self._cards: Dict[str, QueueCard] = {}
        self._msg_timer: Optional[str] = None
        # The first cards at once, the rest in small steps so the window stays responsive
        self._ordered_items: List[Any] = []
        self._limit = FIRST_CARDS
        self._fill_timer: Optional[str] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # 1. Header row
        self.header_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.header_frame.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 10))
        self.header_frame.grid_columnconfigure(0, weight=1)

        # Title & Summary
        title_box = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        title_box.grid(row=0, column=0, sticky="w")

        self.title_label = ctk.CTkLabel(
            title_box,
            text="即時佇列",
            font=font(16, bold=True),
            text_color=COLORS["text_primary"],
        )
        self.title_label.pack(side="left", padx=(0, 10))

        self.summary_label = ctk.CTkLabel(
            title_box,
            text="進行中 0 · 共 0",
            font=font(13),
            text_color=COLORS["text_secondary"],
        )
        self.summary_label.pack(side="left")

        # Jump to full queue button
        self.full_queue_button = ctk.CTkButton(
            self.header_frame,
            text="查看完整佇列",
            height=38,
            width=116,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            command=self.on_show_queue_page,
        )
        self.full_queue_button.grid(row=0, column=1, sticky="e")

        # Status / Error message label under header
        self.status_msg_label = ctk.CTkLabel(
            self.header_frame,
            text="",
            font=font(12),
            text_color=COLORS["danger_text"],
            anchor="w",
        )

        # 2. Scrollable card container
        self.scroll_frame = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=COLORS["border_input"],
            scrollbar_button_hover_color=COLORS["border_hairline"],
        )
        self.scroll_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.scroll_frame.grid_columnconfigure(0, weight=1)

        # Empty state label
        self.empty_label = ctk.CTkLabel(
            self.scroll_frame,
            text="目前沒有下載任務",
            font=font(14),
            text_color=COLORS["text_muted"],
        )
        self.empty_label.pack(pady=40)

        # Overflow note
        self.overflow_label = ctk.CTkLabel(
            self.scroll_frame,
            text="",
            font=font(12),
            text_color=COLORS["text_muted"],
        )

    def destroy(self) -> None:
        """Cancel the pending message timer before the widgets go away."""
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
            self._msg_timer = None
        self._cancel_fill()
        super().destroy()

    def _cancel_fill(self) -> None:
        if self._fill_timer is not None:
            try:
                self.after_cancel(self._fill_timer)
            except Exception:
                pass
            self._fill_timer = None

    def _fill_more(self) -> None:
        self._fill_timer = None
        self._limit += MORE_CARDS
        self._render_cards()

    def get_cards(self) -> List[QueueCard]:
        """Return list of current cards in presentation order."""
        ordered: List[QueueCard] = []
        for model in self._last_models:
            card = self._cards.get(model.id)
            if card:
                ordered.append(card)
        return ordered

    def render(self, items: List[Any]) -> None:
        """Incrementally update cards according to plan_card_updates diff."""
        self.render_count += 1
        active, total = summarize(items)
        self.summary_label.configure(text=f"進行中 {active} · 共 {total}")

        self._ordered_items = order_for_live_panel(items)
        self._render_cards()

    def _render_cards(self) -> None:
        ordered_items = self._ordered_items
        capped_items = ordered_items[:30]
        visible_items = capped_items[: self._limit]
        complete = len(visible_items) == len(capped_items)
        overflow_count = max(0, len(ordered_items) - 30) if complete else 0

        current_models = [build_card_model(it) for it in visible_items]
        plan = plan_card_updates(self._last_models, current_models)

        # 1. Remove obsolete cards
        for card_id in plan.remove:
            card = self._cards.pop(card_id, None)
            if card:
                try:
                    card.destroy()
                except Exception:
                    pass

        # 2. In-place update existing cards
        for model in plan.update:
            card = self._cards.get(model.id)
            if card:
                card.update_model(model)

        # 3. Create newly introduced cards
        for model in plan.create:
            card = QueueCard(
                self.scroll_frame,
                model=model,
                thumbnail_loader=self.thumbnail_loader,
                on_cancel=self._handle_cancel,
                on_retry=self._handle_retry,
                on_remove=self._handle_remove,
                on_open_folder=self._handle_open_folder,
            )
            self._cards[model.id] = card

        # 4. Synchronize card ordering only if order or membership changed
        prev_order = [m.id for m in self._last_models]
        new_order = plan.order

        if new_order:
            if self.empty_label.winfo_manager():
                self.empty_label.pack_forget()

            if new_order != prev_order:
                # Re-packed cards go to the end of the pack list, so take the
                # overflow note out first; it is packed again below, at the bottom.
                if self.overflow_label.winfo_manager():
                    self.overflow_label.pack_forget()
                # Cards added at the end leave the others where they are
                appended = new_order[: len(prev_order)] == prev_order
                for card_id in new_order[len(prev_order) :] if appended else new_order:
                    card = self._cards.get(card_id)
                    if card:
                        card.pack_forget()
                        card.pack(fill="x", pady=4, expand=True)

            if overflow_count > 0:
                self.overflow_label.configure(
                    text=f"其餘 {overflow_count} 項請到下載佇列頁查看"
                )
                if not self.overflow_label.winfo_manager():
                    self.overflow_label.pack(pady=8)
            else:
                if self.overflow_label.winfo_manager():
                    self.overflow_label.pack_forget()
        else:
            if not self.empty_label.winfo_manager():
                self.empty_label.pack(pady=40)
            if self.overflow_label.winfo_manager():
                self.overflow_label.pack_forget()

        self._last_models = current_models
        if complete:
            self._cancel_fill()
        elif self._fill_timer is None:
            self._fill_timer = self.after(15, self._fill_more)

    def _show_status_message(self, text: str) -> None:
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
        self.status_msg_label.configure(text=text)
        if not self.status_msg_label.winfo_manager():
            self.status_msg_label.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self._msg_timer = self.after(4000, self._clear_status_message)

    def _clear_status_message(self) -> None:
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
            self._msg_timer = None
        self.status_msg_label.configure(text="")
        if self.status_msg_label.winfo_manager():
            self.status_msg_label.grid_forget()

    def _handle_cancel(self, task_id: str) -> None:
        self.download_manager.remove_download(task_id)

    def _handle_remove(self, task_id: str) -> None:
        self.download_manager.remove_download(task_id)

    def _handle_retry(self, task_id: str) -> None:
        self.download_manager.retry_download(task_id)

    def _handle_open_folder(self, path: str) -> None:
        ok, msg = reveal_file(path)
        if not ok:
            logger.warning("[QUEUE] 開啟路徑失敗: %s (%s)", path, msg)
            self._show_status_message(f"無法開啟資料夾: {msg}")
        else:
            self._clear_status_message()
