# -*- coding: utf-8 -*-
"""Banner above the pages: engine installation progress, engine problems, unusable download folder."""

from typing import Callable, NamedTuple

import customtkinter as ctk

from ytdlp_gui.core.engine_service import CHECKING, DOWNLOADING, EngineSnapshot
from ytdlp_gui.gui.components.queue_card import fit_text, scaled_measure
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, RADIUS, font


class BannerState(NamedTuple):
    """What the banner shows. An empty text hides it."""

    text: str = ""
    is_problem: bool = False
    action: str = ""  # "retry", "cancel", "settings" or ""
    progress: float = -1.0  # below 0: no progress bar


def describe_banner(snap: EngineSnapshot) -> BannerState:
    """Pure function. Routine checks and background updates stay out of the way of the user."""
    if not snap.can_download:
        if snap.error:
            return BannerState(snap.error, True, "retry")
        if snap.phase == DOWNLOADING:
            hint = "；可先貼上網址或加入佇列" if not snap.can_parse else "；已可搜尋，下載會自動開始"
            return BannerState(f"{snap.message or '正在準備下載引擎'}{hint}", False, "cancel", snap.progress)
        if snap.phase == CHECKING:
            return BannerState()
    if snap.folder_problem:
        return BannerState(snap.folder_problem, True, "settings")
    return BannerState()


_ACTION_LABELS = {"retry": "重試", "cancel": "取消下載", "settings": "變更資料夾"}


class EngineBanner(ctk.CTkFrame):
    def __init__(
        self,
        parent,
        on_retry: Callable[[], None],
        on_cancel: Callable[[], None],
        on_open_settings: Callable[[], None],
    ):
        super().__init__(
            parent,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=RADIUS["panel"],
        )
        self._actions = {"retry": on_retry, "cancel": on_cancel, "settings": on_open_settings}
        self.state = BannerState()
        self._font = font(15)
        self.grid_columnconfigure(1, weight=1)

        self.icon = ctk.CTkLabel(self, text="", image=get_icon("info", size=18, variant="muted"))
        self.icon.grid(row=0, column=0, padx=(16, 10), pady=8)
        self.label = ctk.CTkLabel(
            self, text="", font=self._font, text_color=COLORS["text_primary"], anchor="w", width=10
        )
        self.label.grid(row=0, column=1, sticky="ew", pady=8)
        self.bar = ctk.CTkProgressBar(
            self,
            height=6,
            fg_color=COLORS["border_hairline"],
            progress_color=COLORS["brand_fill"],
        )
        self.button = ctk.CTkButton(
            self,
            text="",
            height=38,
            width=108,
            font=font(15),
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_primary"],
            border_width=1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=self._on_action,
        )
        self.button.grid(row=0, column=2, padx=(12, 14), pady=8)
        # The label, not the frame: it gets its width after the frame does
        self.label.bind("<Configure>", lambda event: self._fit(), add="+")

    def show(self, snap: EngineSnapshot) -> None:
        state = describe_banner(snap)
        if not snap.busy and state.action:
            # A retry can end in the same state, which would return below
            self.button.configure(state="normal")
        if state == self.state and bool(state.text) == bool(self.winfo_manager()):
            return
        previous, self.state = self.state, state
        if not state.text:
            self.grid_remove()
            return
        if state.is_problem != previous.is_problem or not previous.text:
            self.configure(
                fg_color=COLORS["danger_bg"] if state.is_problem else COLORS["bg_surface"],
                border_color=COLORS["danger_border"] if state.is_problem else COLORS["border_hairline"],
            )
            variant = "danger" if state.is_problem else "muted"
            self.icon.configure(image=get_icon("warning" if state.is_problem else "info", size=18, variant=variant))
        if state.action:
            self.button.configure(text=_ACTION_LABELS[state.action], state="normal")
            self.button.grid()
        else:
            self.button.grid_remove()
        if state.progress >= 0:
            self.bar.set(state.progress)
            self.bar.grid(row=1, column=0, columnspan=3, sticky="ew", padx=16, pady=(0, 8))
        else:
            self.bar.grid_remove()
        self.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._fit()

    def _fit(self) -> None:
        if not self.state.text:
            return
        width = self.label.winfo_width()
        if width <= 20:
            # Not laid out yet; <Configure> follows
            self.label.configure(text="")
            return
        available = width - int(8 * self._get_widget_scaling())
        fitted = fit_text(self.state.text, available, scaled_measure(self.label, self._font))
        if self.label.cget("text") != fitted:
            self.label.configure(text=fitted)

    def _on_action(self) -> None:
        action = self._actions.get(self.state.action)
        if action is None:
            return
        if self.state.action in ("retry", "cancel"):
            # Until the service reports the next state
            self.button.configure(state="disabled")
        action()
