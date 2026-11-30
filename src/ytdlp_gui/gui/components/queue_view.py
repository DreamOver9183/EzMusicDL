# -*- coding: utf-8 -*-
"""
Queue View - Full-width download queue management page (Milestone M9).
Provides filter capsules, batch management, detailed task cards, and smoke targets.
"""

import logging
from typing import Any, Callable, Dict, List, Optional

import customtkinter as ctk

from ytdlp_gui.gui.components.queue_card import QueueCard
from ytdlp_gui.gui.queue_view_model import (
    QUEUE_FILTER_LABELS,
    QUEUE_FILTERS,
    CardModel,
    build_card_model,
    empty_message,
    filter_counts,
    filter_items,
    plan_card_updates,
)
from ytdlp_gui.gui.theme import COLORS, font
from ytdlp_gui.utils.shell_actions import reveal_file

logger = logging.getLogger(__name__)

FIRST_CARDS = 5
MORE_CARDS = 1


class QueueView(ctk.CTkFrame):
    """Full-width download queue management view."""

    def __init__(
        self,
        parent: Any,
        download_manager: Any,
        thumbnail_loader: Any,
        on_go_to_parse: Optional[Callable[[], None]] = None,
        **kwargs,
    ):
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.download_manager = download_manager
        self.thumbnail_loader = thumbnail_loader
        self.on_go_to_parse = on_go_to_parse or (lambda: None)

        self.render_count: int = 0
        self.current_filter: str = "all"
        self._last_items: List[Any] = []
        # A hidden page only remembers the items; cards are built when it is shown, the visible ones
        # at once and the rest in small steps
        self._shown = False
        self._stale = False
        self._limit = FIRST_CARDS
        self._fill_timer: Optional[str] = None
        self._last_models: List[CardModel] = []
        self._cards: Dict[str, QueueCard] = {}
        self._msg_timer: Optional[str] = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # -------------------------------------------------------------------
        # 1. Top Header Card
        # -------------------------------------------------------------------
        self.header_frame = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        self.header_frame.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.header_frame.grid_columnconfigure(0, weight=1)

        header_inner = ctk.CTkFrame(self.header_frame, fg_color="transparent")
        header_inner.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        header_inner.grid_columnconfigure(0, weight=1)

        # Top row: Left = Title + Filter capsules, Right = Batch action buttons
        top_row = ctk.CTkFrame(header_inner, fg_color="transparent")
        top_row.grid(row=0, column=0, sticky="ew")
        top_row.grid_columnconfigure(0, weight=1)

        left_box = ctk.CTkFrame(top_row, fg_color="transparent")
        left_box.grid(row=0, column=0, sticky="w")

        self.title_label = ctk.CTkLabel(
            left_box,
            text="下載佇列",
            font=font(18, bold=True),
            text_color=COLORS["text_primary"],
        )
        self.title_label.pack(side="left", padx=(0, 14))

        # Filter capsules bar
        self.filter_bar = ctk.CTkFrame(left_box, fg_color="transparent")
        self.filter_bar.pack(side="left")

        self.filter_buttons: Dict[str, ctk.CTkButton] = {}
        for key in QUEUE_FILTERS:
            lbl = QUEUE_FILTER_LABELS.get(key, key)
            btn = ctk.CTkButton(
                self.filter_bar,
                text=f"{lbl} 0",
                height=38,
                width=78,
                corner_radius=14,
                border_width=1,
                command=lambda k=key: self.set_filter(k),
            )
            btn.pack(side="left", padx=3)
            self.filter_buttons[key] = btn

        self.filter_all = self.filter_buttons["all"]
        self.filter_active = self.filter_buttons["active"]
        self.filter_completed = self.filter_buttons["completed"]
        self.filter_failed = self.filter_buttons["failed"]

        # Batch actions on the right
        right_box = ctk.CTkFrame(top_row, fg_color="transparent")
        right_box.grid(row=0, column=1, sticky="e")

        self.retry_all_button = ctk.CTkButton(
            right_box,
            text="重試全部失敗",
            height=38,
            width=110,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            state="disabled",
            command=self._on_retry_all,
        )
        self.retry_all_button.pack(side="left", padx=(0, 6))

        self.clear_completed_button = ctk.CTkButton(
            right_box,
            text="清除已完成",
            height=38,
            width=96,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            state="disabled",
            command=self._on_clear_completed,
        )
        self.clear_completed_button.pack(side="left", padx=(0, 6))

        self.clear_failed_button = ctk.CTkButton(
            right_box,
            text="清除失敗",
            height=38,
            width=80,
            font=font(13),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            border_width=1,
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            corner_radius=8,
            state="disabled",
            command=self._on_clear_failed,
        )
        self.clear_failed_button.pack(side="left")

        # Sub row: status message on left, helper note on right under action buttons
        sub_row = ctk.CTkFrame(header_inner, fg_color="transparent")
        sub_row.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        sub_row.grid_columnconfigure(0, weight=1)

        self.status_msg_label = ctk.CTkLabel(
            sub_row,
            text="",
            font=font(12),
            text_color=COLORS["danger_text"],
            anchor="w",
        )
        self.status_msg_label.grid(row=0, column=0, sticky="w")

        self.note_label = ctk.CTkLabel(
            sub_row,
            text="清除只移出清單，不刪除已下載的檔案",
            font=font(12),
            text_color=COLORS["text_muted"],
            anchor="e",
        )
        self.note_label.grid(row=0, column=1, sticky="e")

        self._update_filter_capsule_styles()

        # -------------------------------------------------------------------
        # 2. Scrollable Queue List Container
        # -------------------------------------------------------------------
        self.queue_list = ctk.CTkScrollableFrame(
            self,
            fg_color="transparent",
            scrollbar_fg_color="transparent",
            scrollbar_button_color=COLORS["border_input"],
            scrollbar_button_hover_color=COLORS["border_hairline"],
        )
        self.queue_list.grid(row=1, column=0, sticky="nsew")
        self.queue_list.grid_columnconfigure(0, weight=1)

        # Empty state widgets
        self.empty_label = ctk.CTkLabel(
            self.queue_list,
            text=empty_message("all"),
            font=font(14),
            text_color=COLORS["text_muted"],
        )
        self.empty_label.pack(pady=(40, 10))

        self.go_to_parse_button = ctk.CTkButton(
            self.queue_list,
            text="前往網址解析",
            height=44,
            width=140,
            font=font(14, bold=True),
            fg_color=COLORS["brand_fill"],
            hover_color=COLORS["brand_hover"],
            text_color=COLORS["accent_text"],
            corner_radius=8,
            command=self.on_go_to_parse,
        )
        self.go_to_parse_button.is_primary_action = True

        # Overflow note
        self.overflow_label = ctk.CTkLabel(
            self.queue_list,
            text="",
            font=font(12),
            text_color=COLORS["text_muted"],
        )

    def destroy(self) -> None:
        """Cancel pending message timer and release cards on destroy."""
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
            self._msg_timer = None
        self._cancel_fill()
        super().destroy()

    def set_shown(self, shown: bool) -> None:
        """Called by the main window when the page is switched to or away from."""
        self._shown = shown
        if not shown:
            self._cancel_fill()
        elif self._stale:
            self._update_counts()
            self._render_cards()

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

    def get_smoke_targets(self) -> Dict[str, Any]:
        """Return dict of named targets for layout and smoke verification."""
        targets: Dict[str, Any] = {
            "filter_bar": self.filter_bar,
            "filter_all": self.filter_all,
            "filter_active": self.filter_active,
            "filter_completed": self.filter_completed,
            "filter_failed": self.filter_failed,
            "retry_all_button": self.retry_all_button,
            "clear_completed_button": self.clear_completed_button,
            "clear_failed_button": self.clear_failed_button,
            "queue_list": self.queue_list,
        }
        for i, card in enumerate(self.get_cards()[:3], start=1):
            targets[f"queue_row_{i}"] = card
        return targets

    def set_filter(self, key: str) -> None:
        """Switch active filter category and re-render."""
        if key not in QUEUE_FILTERS:
            key = "all"
        self.current_filter = key
        self._limit = FIRST_CARDS
        self._update_filter_capsule_styles()
        self._render_cards()

    def _update_filter_capsule_styles(self) -> None:
        for key, btn in self.filter_buttons.items():
            if key == self.current_filter:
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

    def refresh(self, items: List[Any]) -> None:
        """Refresh queue view with latest snapshot items."""
        self.render_count += 1
        self._last_items = list(items)
        if not self._shown:
            self._stale = True
            return
        self._update_counts()
        self._render_cards()

    def _update_counts(self) -> None:
        counts = filter_counts(self._last_items)
        for key, btn in self.filter_buttons.items():
            lbl = QUEUE_FILTER_LABELS.get(key, key)
            btn.configure(text=f"{lbl} {counts.get(key, 0)}")

        self.retry_all_button.configure(
            state="normal" if counts.get("failed", 0) > 0 else "disabled"
        )
        self.clear_failed_button.configure(
            state="normal" if counts.get("failed", 0) > 0 else "disabled"
        )
        self.clear_completed_button.configure(
            state="normal" if counts.get("completed", 0) > 0 else "disabled"
        )

    def _render_cards(self) -> None:
        filtered_items = filter_items(self._last_items, self.current_filter)
        self._stale = False
        capped_items = filtered_items[:100]
        visible_items = capped_items[: self._limit]
        complete = len(visible_items) == len(capped_items)
        overflow_count = max(0, len(filtered_items) - 100) if complete else 0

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
                self.queue_list,
                model=model,
                thumbnail_loader=self.thumbnail_loader,
                on_cancel=self._handle_cancel,
                on_retry=self._handle_retry,
                on_remove=self._handle_remove,
                on_open_folder=self._handle_open_folder,
                detailed=True,
            )
            self._cards[model.id] = card

        # 4. Synchronize card ordering only if order or membership changed
        prev_order = [m.id for m in self._last_models]
        new_order = plan.order

        if new_order:
            if self.empty_label.winfo_manager():
                self.empty_label.pack_forget()
            if self.go_to_parse_button.winfo_manager():
                self.go_to_parse_button.pack_forget()

            if new_order != prev_order:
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
                self.overflow_label.configure(text=f"其餘 {overflow_count} 項未顯示")
                if not self.overflow_label.winfo_manager():
                    self.overflow_label.pack(pady=8)
            else:
                if self.overflow_label.winfo_manager():
                    self.overflow_label.pack_forget()
        else:
            if self.overflow_label.winfo_manager():
                self.overflow_label.pack_forget()

            self.empty_label.configure(text=empty_message(self.current_filter))
            if not self.empty_label.winfo_manager():
                self.empty_label.pack(pady=(40, 10))

            # When queue is completely empty (all non-cancelled items == 0), show go_to_parse button
            counts = filter_counts(self._last_items)
            if counts.get("all", 0) == 0:
                if not self.go_to_parse_button.winfo_manager():
                    self.go_to_parse_button.pack(pady=(10, 20))
            else:
                if self.go_to_parse_button.winfo_manager():
                    self.go_to_parse_button.pack_forget()

        self._last_models = current_models
        if complete:
            self._cancel_fill()
        elif self._shown and self._fill_timer is None:
            self._fill_timer = self.after(15, self._fill_more)

    # -----------------------------------------------------------------------
    # Status Message Helpers
    # -----------------------------------------------------------------------
    def _show_status_message(self, text: str) -> None:
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
        self.status_msg_label.configure(text=text)
        self._msg_timer = self.after(4000, self._clear_status_message)

    def _clear_status_message(self) -> None:
        if self._msg_timer is not None:
            try:
                self.after_cancel(self._msg_timer)
            except Exception:
                pass
            self._msg_timer = None
        self.status_msg_label.configure(text="")

    # -----------------------------------------------------------------------
    # Batch & Row Actions
    # -----------------------------------------------------------------------
    def _on_retry_all(self) -> None:
        self.download_manager.retry_all_failed()

    def _on_clear_completed(self) -> None:
        self.download_manager.clear_completed()

    def _on_clear_failed(self) -> None:
        self.download_manager.clear_failed_downloads()

    def _handle_cancel(self, task_id: str) -> None:
        self.download_manager.remove_download(task_id)

    def _handle_remove(self, task_id: str) -> None:
        self.download_manager.remove_download(task_id)

    def _handle_retry(self, task_id: str) -> None:
        self.download_manager.retry_download(task_id)

    def _handle_open_folder(self, path: str) -> None:
        ok, msg = reveal_file(path)
        if not ok:
            logger.warning("[QUEUE_VIEW] 開啟路徑失敗: %s (%s)", path, msg)
            self._show_status_message(f"無法開啟資料夾: {msg}")
        else:
            self._clear_status_message()
