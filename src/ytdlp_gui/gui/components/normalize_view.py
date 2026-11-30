# -*- coding: utf-8 -*-
"""
Normalize View - volume normalization page (MP3Gain style).
Uses a ttk.Treeview for the song table: one widget for any number of files, updated in place.
"""

import logging
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

from ytdlp_gui.gui.components.queue_card import fit_text, scaled_measure
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.normalize_controller import (
    OP_ANALYZE,
    OP_APPLY,
    OP_SCAN,
    OP_UNDO,
    NormalizeController,
    RowText,
    describe_row,
)
from ytdlp_gui.gui.theme import COLORS, font, mono_font
from ytdlp_gui.utils import shell_actions

logger = logging.getLogger(__name__)

POLL_MS = 250
HIDDEN_POLL_MS = 1000

# (column id, heading, logical width, anchor). The name column takes the remaining space.
COLUMNS: Tuple[Tuple[str, str, int, str], ...] = (
    ("name", "歌曲", 0, "w"),
    ("format", "格式", 64, "center"),
    ("volume", "目前音量", 84, "center"),
    ("gain", "建議調整", 84, "center"),
    ("applied", "已調整", 84, "center"),
    ("status", "狀態", 232, "w"),
)
NAME_MIN_WIDTH = 120
CELL_PADDING = 14

TONE_COLORS: Dict[str, str] = {
    "normal": "text_primary",
    "muted": "text_secondary",
    "success": "status_success",
    "warning": "status_converting",
    "danger": "danger_text",
}

OPERATION_TEXT = {
    OP_ANALYZE: "正在分析音量",
    OP_APPLY: "正在標準化",
    OP_UNDO: "正在還原",
}

# Ransomware protection (confirmed with PC-cillin) can end an unsigned program that rewrites several
# music files in a row. Nothing is lost, but the user has to know why the window disappeared.
ANTIVIRUS_NOTE = (
    "部分防毒軟體（例如 PC-cillin）的勒索軟體防護，可能在途中關閉本程式。"
    "遇到時，請在防毒軟體把 EasyMusicDL.exe 加入信任的程式，重新開啟後再執行一次。歌曲不會損壞，已調整的仍可還原。"
)

CONFIRM_NOTE = "會直接改寫這些檔案：只改檔案內的增益值，不重新編碼，之後可以用「還原」復原。"

UNDO_NOTE = "會直接改寫這些檔案，把增益值改回調整前。"


class NormalizeView(ctk.CTkFrame):
    """Choose a folder, measure its songs, bring them to one volume, or undo."""

    is_legacy_view = False

    def __init__(
        self,
        parent: Any,
        controller: NormalizeController,
        ask_yes_no: Optional[Callable[[str, str], bool]] = None,
        ask_directory: Optional[Callable[..., Optional[str]]] = None,
        **kwargs,
    ):
        self._table_ready = False
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.controller = controller
        self.ask_yes_no = ask_yes_no or (
            lambda title, msg: messagebox.askyesno(title, msg, parent=self)
        )
        self.ask_directory = ask_directory or (
            lambda **kw: filedialog.askdirectory(parent=self, **kw)
        )

        self._closed = False
        self._texts: List[RowText] = []
        self._poll_job: Optional[str] = None
        self._resize_job: Optional[str] = None
        self._last_width = 0
        self._notice = ""

        self._title_font = font(17, bold=True)
        self._path_font = font(13)
        self._btn_font = font(14)
        self._btn_bold_font = font(14, bold=True)
        self._cell_font = font(14)
        self._heading_font = font(13, bold=True)
        self._value_font = mono_font(15, bold=True)
        self._note_font = font(13)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._setup_header()
        self._setup_table()
        self._setup_footer()
        self._table_ready = True

        self.bind("<Configure>", self._on_configure, add="+")
        self._shown = False
        self._poll_job = self.after(POLL_MS, self._poll)
        self._sync()

    # -- construction ---------------------------------------------------------------------

    def _card(self, row: int, pady: Any) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            self,
            fg_color=COLORS["bg_surface"],
            border_width=1,
            border_color=COLORS["border_hairline"],
            corner_radius=12,
        )
        card.grid(row=row, column=0, sticky="nsew", pady=pady)
        card.grid_columnconfigure(0, weight=1)
        return card

    def _button(
        self,
        parent: Any,
        text: str,
        width: int,
        command: Callable[[], None],
        icon: Optional[str] = None,
        primary: bool = False,
    ) -> ctk.CTkButton:
        button = ctk.CTkButton(
            parent,
            text=text,
            image=get_icon(icon, size=16, variant="on_accent" if primary else "default") if icon else None,
            compound="left",
            height=44 if primary else 38,
            width=width,
            font=self._btn_bold_font if primary else self._btn_font,
            fg_color=COLORS["brand_fill"] if primary else COLORS["bg_elevated"],
            hover_color=COLORS["brand_hover"] if primary else COLORS["bg_control_hover"],
            text_color=COLORS["accent_text"] if primary else COLORS["text_primary"],
            text_color_disabled=COLORS["text_muted"],
            border_width=0 if primary else 1,
            border_color=COLORS["border_input"],
            corner_radius=8,
            command=command,
        )
        if primary:
            button.is_primary_action = True
        return button

    def _setup_header(self) -> None:
        self.header_card = self._card(0, (0, 10))
        inner = ctk.CTkFrame(self.header_card, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="ew", padx=16, pady=12)
        inner.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew")
        top.grid_columnconfigure(0, weight=1)

        info = ctk.CTkFrame(top, fg_color="transparent")
        info.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            info, text="音量標準化", font=self._title_font, text_color=COLORS["text_primary"], anchor="w"
        ).pack(anchor="w")
        self.path_label = ctk.CTkLabel(
            info, text="", font=self._path_font, text_color=COLORS["text_secondary"], anchor="w"
        )
        self.path_label.pack(anchor="w", pady=(2, 0))

        self.folder_buttons = ctk.CTkFrame(top, fg_color="transparent")
        self.folder_buttons.grid(row=0, column=1, sticky="e")
        self.choose_button = self._button(
            self.folder_buttons, "選擇資料夾", 120, self._on_choose_folder, "folder"
        )
        self.choose_button.pack(side="left", padx=(0, 8))
        self.default_button = self._button(
            self.folder_buttons, "下載資料夾", 120, self._on_default_folder, "download"
        )
        self.default_button.pack(side="left", padx=(0, 8))
        self.refresh_button = self._button(
            self.folder_buttons, "重新整理", 110, self._on_refresh, "refresh"
        )
        self.refresh_button.pack(side="left")

        tools = ctk.CTkFrame(inner, fg_color="transparent")
        tools.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        tools.grid_columnconfigure(1, weight=1)

        options = ctk.CTkFrame(tools, fg_color="transparent")
        options.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(
            options, text="目標音量", font=self._btn_font, text_color=COLORS["text_primary"]
        ).pack(side="left", padx=(0, 8))
        self.target_down = self._button(options, "−", 38, lambda: self._on_target_step(-1))
        self.target_down.pack(side="left")
        self.target_label = ctk.CTkLabel(
            options, text="", width=76, font=self._value_font, text_color=COLORS["text_primary"]
        )
        self.target_label.pack(side="left")
        self.target_up = self._button(options, "+", 38, lambda: self._on_target_step(1))
        self.target_up.pack(side="left", padx=(0, 16))
        self.clip_switch = ctk.CTkSwitch(
            options,
            text="避免破音",
            font=self._btn_font,
            height=38,
            text_color=COLORS["text_primary"],
            fg_color=COLORS["bg_input"],
            progress_color=COLORS["brand_fill"],
            button_color=COLORS["text_primary"],
            button_hover_color=COLORS["text_secondary"],
            command=self._on_clip_switch,
        )
        if self.controller.prevent_clipping:
            self.clip_switch.select()
        self.clip_switch.pack(side="left")

        actions = ctk.CTkFrame(tools, fg_color="transparent")
        actions.grid(row=0, column=2, sticky="e")
        self.undo_button = self._button(actions, "還原", 72, self._on_undo)
        self.undo_button.pack(side="left", padx=(0, 8))
        self.analyze_button = self._button(actions, "分析音量", 100, self._on_analyze)
        self.analyze_button.pack(side="left", padx=(0, 8))
        self.apply_button = self._button(actions, "標準化", 110, self._on_apply, primary=True)
        self.apply_button.pack(side="left")

        self.hint_label = ctk.CTkLabel(
            inner,
            text="MP3 與 OPUS 無損調整，可還原；M4A 只分析不修改。89 dB 是 MP3Gain 的建議值。",
            font=self._note_font,
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.hint_label.grid(row=2, column=0, sticky="w", pady=(8, 0))

    def _setup_table(self) -> None:
        self.table_card = self._card(1, 0)
        self.table_card.grid_rowconfigure(0, weight=1)
        self.table_card.grid_propagate(False)

        self.table = ttk.Treeview(
            self.table_card,
            columns=[c[0] for c in COLUMNS],
            show="headings",
            selectmode="browse",
            style="Normalize.Treeview",
        )
        for key, title, _, anchor in COLUMNS:
            self.table.heading(key, text=title, anchor=anchor)
        for tone, color in TONE_COLORS.items():
            self.table.tag_configure(tone, foreground=COLORS[color], background=COLORS["bg_surface"])
        self.table.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        self.table.bind("<Button-1>", self._block_column_resize, add="+")
        self.table.bind("<Double-1>", self._on_row_open, add="+")

        self.scrollbar = ctk.CTkScrollbar(
            self.table_card,
            command=self.table.yview,
            fg_color="transparent",
            button_color=COLORS["border_input"],
            button_hover_color=COLORS["border_hairline"],
        )
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=10)
        self.table.configure(yscrollcommand=self.scrollbar.set)

        self.status_label = ctk.CTkLabel(
            self.table_card,
            text="",
            font=self._btn_font,
            text_color=COLORS["text_secondary"],
            fg_color=COLORS["bg_surface"],
        )
        self._apply_table_style()

    def _setup_footer(self) -> None:
        self.footer = self._card(2, (10, 0))
        inner = ctk.CTkFrame(self.footer, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="ew", padx=16, pady=8)
        inner.grid_columnconfigure(0, weight=1)
        self.footer_label = ctk.CTkLabel(
            inner, text="", font=self._note_font, text_color=COLORS["text_primary"], anchor="w"
        )
        self.footer_label.grid(row=0, column=0, sticky="w")
        self.progress = ctk.CTkProgressBar(
            inner, height=6, fg_color=COLORS["bg_input"], progress_color=COLORS["brand_accent"]
        )
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.stop_button = self._button(inner, "停止", 84, self._on_stop, "close")
        self.stop_button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(16, 0))

    # -- scaling and layout ---------------------------------------------------------------

    def _scaling(self) -> float:
        try:
            return self._get_widget_scaling()
        except Exception:
            return 1.0

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if self._table_ready:
            self._apply_table_style()
            self._refit()

    def _apply_table_style(self) -> None:
        """ttk knows nothing about CustomTkinter scaling, so fonts and heights are set here."""
        scaling = self._scaling()
        style = ttk.Style(self)
        if style.theme_use() != "clam":
            style.theme_use("clam")  # native Windows themes ignore heading and row colors
        style.layout("Normalize.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            "Normalize.Treeview",
            background=COLORS["bg_surface"],
            fieldbackground=COLORS["bg_surface"],
            foreground=COLORS["text_primary"],
            borderwidth=0,
            font=self._apply_font_scaling(self._cell_font),
            rowheight=int(38 * scaling),
        )
        style.map(
            "Normalize.Treeview",
            background=[("selected", COLORS["bg_control_hover"])],
            foreground=[("selected", COLORS["text_primary"])],
        )
        style.configure(
            "Normalize.Treeview.Heading",
            background=COLORS["bg_elevated"],
            foreground=COLORS["text_secondary"],
            relief="flat",
            borderwidth=0,
            padding=(int(4 * scaling), int(8 * scaling)),
            font=self._apply_font_scaling(self._heading_font),
        )
        style.map(
            "Normalize.Treeview.Heading",
            background=[("active", COLORS["bg_elevated"])],
            relief=[("active", "flat"), ("pressed", "flat")],
        )
        self._layout_columns()

    def _layout_columns(self) -> None:
        scaling = self._scaling()
        fixed = sum(int(width * scaling) for _, _, width, _ in COLUMNS)
        available = self.table.winfo_width()
        name_width = max(int(NAME_MIN_WIDTH * scaling), available - fixed)
        for key, _, width, anchor in COLUMNS:
            self.table.column(
                key,
                width=int(width * scaling) if width else name_width,
                minwidth=int(40 * scaling),
                anchor=anchor,
                stretch=False,
            )

    def _block_column_resize(self, event: Any) -> Optional[str]:
        return "break" if self.table.identify_region(event.x, event.y) == "separator" else None

    def _on_configure(self, event: Any = None) -> None:
        width = self.winfo_width()
        if not self._closed and width > 20 and width != self._last_width:
            self._last_width = width
            if self._resize_job:
                self.after_cancel(self._resize_job)
            self._resize_job = self.after(50, self._refit)

    def _refit(self) -> None:
        self._resize_job = None
        self.update_idletasks()
        self._layout_columns()
        self._refit_path()
        self._refit_labels()
        self._texts = []
        self._sync_rows()

    def _refit_path(self) -> None:
        raw = self.controller.current_folder()
        scaling = self._scaling()
        card = self.header_card.winfo_width()
        available = max(50, card - int(40 * scaling) - self.folder_buttons.winfo_reqwidth())
        self.path_label.configure(
            text=fit_text(raw, available, scaled_measure(self.header_card, self._path_font))
        )

    def _refit_labels(self) -> None:
        scaling = self._scaling()
        card = self.footer.winfo_width()
        available = max(50, card - int(48 * scaling) - self.stop_button.winfo_reqwidth())
        self.footer_label.configure(
            text=fit_text(self._footer_text(), available, scaled_measure(self.footer, self._note_font))
        )

    # -- rendering ------------------------------------------------------------------------

    def _footer_text(self) -> str:
        controller = self.controller
        if controller.busy:
            if controller.stopping:
                return "正在停止..."
            text = OPERATION_TEXT[controller.operation]
            return f"{text}（{controller.done_count} / {controller.total_count}）"
        if self._notice:
            return self._notice
        info = controller.summary()
        parts = [f"共 {info.total} 首"]
        if info.analyzed:
            parts.append(f"待調整 {info.to_adjust} 首")
            parts.append(f"可還原 {info.can_undo} 首")
        if controller.message:
            parts.insert(0, controller.message)
        return "　".join(parts)

    def _sync(self) -> None:
        controller = self.controller
        self._refit_path()
        self._sync_rows()
        self._sync_status()
        self._refit_labels()

        self.target_label.configure(text=f"{controller.target_db:g} dB")
        if controller.busy and controller.total_count:
            self.progress.set(controller.done_count / controller.total_count)
        else:
            self.progress.set(0)
        # An empty bar still draws its rounded cap, so hide it by color without moving the layout
        self.progress.configure(
            progress_color=COLORS["brand_accent"] if controller.busy else COLORS["bg_input"]
        )

        info = controller.summary()
        idle = not controller.operation
        ready = idle and info.total > 0
        undoable = ready and (info.can_undo > 0 or info.analyzed < info.total)
        self._enable(self.choose_button, not controller.busy)
        self._enable(self.default_button, not controller.busy and not controller.uses_default_folder)
        self._enable(self.refresh_button, not controller.busy)
        self._enable(self.target_down, not controller.busy)
        self._enable(self.target_up, not controller.busy)
        self._enable(self.clip_switch, not controller.busy)
        self._enable(self.analyze_button, ready)
        self._enable(self.undo_button, undoable)
        self._enable(self.apply_button, ready)
        self._enable(self.stop_button, controller.busy and not controller.stopping)

    @staticmethod
    def _enable(widget: Any, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        if widget.cget("state") != state:
            widget.configure(state=state)
            if getattr(widget, "is_primary_action", False):
                widget.configure(fg_color=COLORS["brand_fill"] if enabled else COLORS["bg_elevated"])

    def _sync_status(self) -> None:
        controller = self.controller
        if controller.error:
            text, color = controller.error, COLORS["danger_text"]
        elif controller.rows:
            self.status_label.place_forget()
            return
        elif controller.operation == OP_SCAN or not controller.folder:
            text, color = "正在讀取資料夾...", COLORS["text_secondary"]
        else:
            text, color = "這個資料夾沒有 MP3、OPUS 或 M4A 檔案", COLORS["text_secondary"]
        self.status_label.configure(text=text, text_color=color)
        self.status_label.place(relx=0.5, rely=0.5, anchor="center")

    def _sync_rows(self) -> None:
        """Insert, update or remove table rows in place; unchanged rows are not touched."""
        controller = self.controller
        texts = [
            describe_row(row, controller.target_db, controller.prevent_clipping)
            for row in controller.rows
        ]
        if texts == self._texts:
            return
        measure = scaled_measure(self, self._cell_font)
        padding = int(CELL_PADDING * self._scaling())
        widths = {key: self.table.column(key, "width") - padding for key, _, _, _ in COLUMNS}
        existing = len(self.table.get_children())
        for i, text in enumerate(texts):
            if i < existing and i < len(self._texts) and self._texts[i] == text:
                continue
            values = (
                fit_text(text.name, widths["name"], measure),
                text.format_label,
                text.volume,
                text.gain,
                text.applied,
                fit_text(text.status, widths["status"], measure),
            )
            if i < existing:
                self.table.item(str(i), values=values, tags=(text.tone,))
            else:
                self.table.insert("", "end", iid=str(i), values=values, tags=(text.tone,))
        if existing > len(texts):
            self.table.delete(*[str(i) for i in range(len(texts), existing)])
        self._texts = texts

    # -- events ---------------------------------------------------------------------------

    def set_shown(self, shown: bool) -> None:
        """Called by the main window when the page is switched to or away from."""
        self._shown = shown
        if shown and self._poll_job:
            # Not only after the slow interval of a hidden page
            self.after_cancel(self._poll_job)
            self._poll_job = self.after(1, self._poll)

    def on_show(self) -> None:
        """Called whenever the page becomes visible."""
        self._notice = ""
        self.controller.refresh()
        self._sync()

    def _poll(self) -> None:
        self._poll_job = None
        try:
            if self.controller.poll():
                self._sync()
        except Exception as exc:
            logger.error("音量標準化頁更新失敗: %s", type(exc).__name__)
        finally:
            if not self._closed:
                self._poll_job = self.after(POLL_MS if self._shown else HIDDEN_POLL_MS, self._poll)

    def _on_choose_folder(self) -> None:
        folder = self.ask_directory(
            title="選擇要標準化的音樂資料夾", initialdir=self.controller.current_folder()
        )
        if folder:
            self._change_folder(str(folder))

    def _on_default_folder(self) -> None:
        self._change_folder("")

    def _change_folder(self, folder: str) -> None:
        self._notice = ""
        self.controller.choose_folder(folder)
        self.table.yview_moveto(0)
        self._sync()

    def _on_refresh(self) -> None:
        self._notice = ""
        self.controller.refresh()
        self._sync()

    def _on_target_step(self, step: int) -> None:
        self._notice = ""
        self.controller.set_target(round(self.controller.target_db + step))
        self._sync()

    def _on_clip_switch(self) -> None:
        self._notice = ""
        self.controller.set_prevent_clipping(bool(self.clip_switch.get()))
        self._sync()

    def _on_analyze(self) -> None:
        self._notice = ""
        self.controller.analyze()
        self._sync()

    def _pending_count(self) -> int:
        return sum(
            1
            for row in self.controller.rows
            if row.analysis is None and row.path.suffix.lower() != ".m4a"
        )

    def _on_apply(self) -> None:
        self._notice = ""
        info = self.controller.summary()
        pending = self._pending_count()
        if info.to_adjust:
            subject = f"會調整 {info.to_adjust} 首歌曲的音量。"
            if pending:
                subject += f"另有 {pending} 首沒有分析結果，會先分析再調整。"
        elif pending:
            subject = f"會先分析 {pending} 首 MP3 與 OPUS 歌曲，再調整需要調整的。"
        else:
            self._notice = "沒有需要調整的歌曲"
            self._sync()
            return
        if self.ask_yes_no("音量標準化", f"{subject}\n\n{CONFIRM_NOTE}\n\n{ANTIVIRUS_NOTE}"):
            self.controller.apply()
        self._sync()

    def _on_undo(self) -> None:
        self._notice = ""
        info = self.controller.summary()
        pending = self._pending_count()
        if info.can_undo:
            subject = f"會還原 {info.can_undo} 首歌曲的原始音量。"
            if pending:
                subject += f"另有 {pending} 首沒有分析結果，會先分析再還原。"
        elif pending:
            subject = f"會先分析 {pending} 首 MP3 與 OPUS 歌曲，再還原調整過的。"
        else:
            self._notice = "沒有可還原的歌曲"
            self._sync()
            return
        if self.ask_yes_no("還原音量", f"{subject}\n\n{UNDO_NOTE}\n\n{ANTIVIRUS_NOTE}"):
            self.controller.undo()
        self._sync()

    def _on_stop(self) -> None:
        self.controller.cancel()
        self._sync()

    def _on_row_open(self, event: Any) -> None:
        iid = self.table.identify_row(event.y)
        if not iid or self.table.identify_region(event.x, event.y) != "cell":
            return
        row = self.controller.rows[int(iid)]
        ok, message = shell_actions.open_file(row.path)
        self._notice = "" if ok else message
        self._refit_labels()

    # -- lifecycle ------------------------------------------------------------------------

    def get_smoke_targets(self) -> Dict[str, Any]:
        return {
            "normalize_header": self.header_card,
            "choose_folder_button": self.choose_button,
            "default_folder_button": self.default_button,
            "normalize_refresh_button": self.refresh_button,
            "target_down_button": self.target_down,
            "target_up_button": self.target_up,
            "clip_switch": self.clip_switch,
            "undo_button": self.undo_button,
            "analyze_button": self.analyze_button,
            "apply_button": self.apply_button,
            "normalize_table": self.table,
            "stop_button": self.stop_button,
        }

    def shutdown(self) -> None:
        self._closed = True
        for job in (self._poll_job, self._resize_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = None
        self._resize_job = None
