# -*- coding: utf-8 -*-
"""Download history page. Removing and clearing only ever concerns records, never music files."""

import logging
from tkinter import messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

import customtkinter as ctk

from ytdlp_gui.core.history_manager import HistoryRecord
from ytdlp_gui.gui.components.queue_card import fit_text, scaled_measure
from ytdlp_gui.gui.history_controller import FILTERS, HistoryController, describe_record
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, font
from ytdlp_gui.utils import shell_actions

logger = logging.getLogger(__name__)

POLL_MS = 150
HIDDEN_POLL_MS = 1000
SEARCH_DELAY_MS = 250

# (column id, heading, logical width, anchor). The title takes the remaining space.
COLUMNS: Tuple[Tuple[str, str, int, str], ...] = (
    ("time", "時間", 136, "w"),
    ("title", "歌名", 0, "w"),
    ("uploader", "演出者", 150, "w"),
    ("format", "格式", 92, "center"),
    ("result", "結果", 64, "center"),
)
TITLE_MIN_WIDTH = 140
CELL_PADDING = 14
TONES = {"normal": "text_primary", "danger": "danger_text"}

CLEAR_NOTE = "只會刪除紀錄，不會刪除音樂檔。清除之後，程式就無法提醒你這些歌已經下載過。"
REMOVE_NOTE = "只會刪除這筆紀錄，不會刪除音樂檔。"


class HistoryView(ctk.CTkFrame):
    is_legacy_view = False

    def __init__(
        self,
        parent: Any,
        controller: HistoryController,
        on_download_again: Callable[[HistoryRecord], None],
        ask_yes_no: Optional[Callable[[str, str], bool]] = None,
        **kwargs,
    ):
        self._ready = False
        super().__init__(parent, fg_color="transparent", **kwargs)
        self.controller = controller
        self.on_download_again = on_download_again
        self.ask_yes_no = ask_yes_no or (lambda title, msg: messagebox.askyesno(title, msg, parent=self))
        self._shown = False
        self._closed = False
        self._poll_job: Optional[str] = None
        self._search_job: Optional[str] = None
        self._resize_job: Optional[str] = None
        self._last_width = 0
        self._cells: Dict[str, Tuple] = {}
        self._notice = ""
        self._title_font = font(17, bold=True)
        self._note_font = font(13)
        self._cell_font = font(14)
        self._heading_font = font(13, bold=True)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._setup_header()
        self._setup_table()
        self._setup_footer()
        self._ready = True
        self._apply_table_style()
        self.bind("<Configure>", self._on_configure, add="+")
        self._poll_job = self.after(HIDDEN_POLL_MS, self._poll)
        self._sync()

    # -- construction -------------------------------------------------------------------------

    def _card(self, row: int, pady: Any) -> ctk.CTkFrame:
        card = ctk.CTkFrame(
            self, fg_color=COLORS["bg_surface"], border_width=1, border_color=COLORS["border_hairline"], corner_radius=12
        )
        card.grid(row=row, column=0, sticky="nsew", pady=pady)
        card.grid_columnconfigure(0, weight=1)
        return card

    def _button(self, parent: Any, text: str, width: int, command: Callable[[], None], icon: str, primary=False):
        button = ctk.CTkButton(
            parent,
            text=text,
            image=get_icon(icon, size=16, variant="on_accent" if primary else "default"),
            compound="left",
            height=44 if primary else 38,
            width=width,
            font=font(14, bold=primary),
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
        inner.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            inner, text="下載紀錄", font=self._title_font, text_color=COLORS["text_primary"], anchor="w"
        ).grid(row=0, column=0, sticky="w")
        self.clear_button = self._button(inner, "清除全部", 110, self._on_clear, "clear")
        self.clear_button.grid(row=0, column=2, sticky="e")

        tools = ctk.CTkFrame(inner, fg_color="transparent")
        tools.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        tools.grid_columnconfigure(0, weight=1)
        self.search_entry = ctk.CTkEntry(
            tools,
            height=38,
            font=font(14),
            placeholder_text="搜尋歌名或演出者",
            fg_color=COLORS["bg_input"],
            border_color=COLORS["border_input"],
            text_color=COLORS["text_primary"],
            placeholder_text_color=COLORS["text_muted"],
        )
        self.search_entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.search_entry.bind("<KeyRelease>", self._on_search_key)
        self.filter_buttons: Dict[str, ctk.CTkButton] = {}
        for column, (key, label) in enumerate(FILTERS, start=1):
            button = ctk.CTkButton(
                tools,
                text=label,
                width=64,
                height=38,
                font=font(14),
                border_width=1,
                corner_radius=14,
                command=lambda k=key: self._on_filter(k),
            )
            button.grid(row=0, column=column, padx=(0, 6 if column < len(FILTERS) else 0))
            self.filter_buttons[key] = button

    def _setup_table(self) -> None:
        self.table_card = self._card(1, 0)
        self.table_card.grid_rowconfigure(0, weight=1)
        self.table = ttk.Treeview(
            self.table_card,
            columns=[c[0] for c in COLUMNS],
            show="headings",
            selectmode="browse",
            style="History.Treeview",
        )
        for key, title, _, anchor in COLUMNS:
            self.table.heading(key, text=title, anchor=anchor)
        for tone, color in TONES.items():
            self.table.tag_configure(tone, foreground=COLORS[color], background=COLORS["bg_surface"])
        self.table.grid(row=0, column=0, sticky="nsew", padx=(10, 0), pady=10)
        self.table.bind("<<TreeviewSelect>>", lambda e: self._sync_buttons())
        self.table.bind("<Button-1>", self._block_column_resize, add="+")
        self.scrollbar = ctk.CTkScrollbar(
            self.table_card,
            command=self.table.yview,
            fg_color="transparent",
            button_color=COLORS["border_input"],
            button_hover_color=COLORS["border_hairline"],
        )
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(0, 4), pady=10)
        self.table.configure(yscrollcommand=self.scrollbar.set)
        self.empty_label = ctk.CTkLabel(
            self.table_card, text="", font=font(14), text_color=COLORS["text_secondary"], fg_color=COLORS["bg_surface"]
        )

    def _setup_footer(self) -> None:
        self.footer = self._card(2, (10, 0))
        inner = ctk.CTkFrame(self.footer, fg_color="transparent")
        inner.grid(row=0, column=0, sticky="ew", padx=16, pady=8)
        inner.grid_columnconfigure(0, weight=1)
        self.footer_label = ctk.CTkLabel(
            inner, text="", font=self._note_font, text_color=COLORS["text_primary"], anchor="w", width=10
        )
        self.footer_label.grid(row=0, column=0, sticky="ew")
        self.actions = ctk.CTkFrame(inner, fg_color="transparent")
        self.actions.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.more_button = self._button(self.actions, "顯示更多", 108, self._on_more, "queue")
        self.more_button.pack(side="left", padx=(0, 8))
        self.remove_button = self._button(self.actions, "移除紀錄", 108, self._on_remove, "close")
        self.remove_button.pack(side="left", padx=(0, 8))
        self.folder_button = self._button(self.actions, "開啟資料夾", 120, self._on_open_folder, "folder")
        self.folder_button.pack(side="left", padx=(0, 8))
        self.again_button = self._button(self.actions, "重新下載", 112, self._on_again, "download", primary=True)
        self.again_button.pack(side="left")

    # -- scaling and layout ---------------------------------------------------------------------

    def _scaling(self) -> float:
        try:
            return self._get_widget_scaling()
        except Exception:
            return 1.0

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if self._ready:
            self._apply_table_style()
            self._refit()

    def _apply_table_style(self) -> None:
        """ttk knows nothing about CustomTkinter scaling, so fonts and heights are set here."""
        scaling = self._scaling()
        style = ttk.Style(self)
        if style.theme_use() != "clam":
            style.theme_use("clam")
        name = "History.Treeview"
        style.layout(name, [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            name,
            background=COLORS["bg_surface"],
            fieldbackground=COLORS["bg_surface"],
            foreground=COLORS["text_primary"],
            borderwidth=0,
            font=self._apply_font_scaling(self._cell_font),
            rowheight=int(38 * scaling),
        )
        style.map(
            name,
            background=[("selected", COLORS["bg_control_hover"])],
            foreground=[("selected", COLORS["text_primary"])],
        )
        style.configure(
            f"{name}.Heading",
            background=COLORS["bg_elevated"],
            foreground=COLORS["text_secondary"],
            relief="flat",
            borderwidth=0,
            padding=(int(4 * scaling), int(8 * scaling)),
            font=self._apply_font_scaling(self._heading_font),
        )
        style.map(
            f"{name}.Heading",
            background=[("active", COLORS["bg_elevated"])],
            relief=[("active", "flat"), ("pressed", "flat")],
        )
        self._layout_columns()

    def _layout_columns(self) -> None:
        scaling = self._scaling()
        fixed = sum(int(width * scaling) for _, _, width, _ in COLUMNS)
        title_width = max(int(TITLE_MIN_WIDTH * scaling), self.table.winfo_width() - fixed)
        for key, _, width, anchor in COLUMNS:
            self.table.column(
                key,
                width=int(width * scaling) if width else title_width,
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
        self._cells = {}
        self._sync()

    # -- rendering ----------------------------------------------------------------------------------

    def _sync(self) -> None:
        for key, button in self.filter_buttons.items():
            active = key == self.controller.status
            button.configure(
                fg_color=COLORS["brand_subtle"] if active else COLORS["bg_input"],
                hover_color=COLORS["brand_subtle"] if active else COLORS["bg_control_hover"],
                border_color=COLORS["brand_accent"] if active else COLORS["border_input"],
                text_color=COLORS["text_primary"] if active else COLORS["text_secondary"],
            )
        if self._shown:
            self._sync_rows()
        self._sync_empty()
        self._sync_buttons()
        self._sync_footer()

    def _sync_rows(self) -> None:
        scaling = self._scaling()
        measure = scaled_measure(self.table_card, self._cell_font)
        widths = [self.table.column(c[0], "width") - int(CELL_PADDING * scaling) for c in COLUMNS]
        wanted: List[str] = [r.id for r in self.controller.records]
        present = set(self.table.get_children())
        stale = present.difference(wanted)
        if stale:
            self.table.delete(*stale)
            for iid in stale:
                self._cells.pop(iid, None)
        for index, record in enumerate(self.controller.records):
            cells = describe_record(record)
            if record.id in present and self._cells.get(record.id) == cells:
                self.table.move(record.id, "", index)
                continue
            values = [fit_text(text, max(20, width), measure) for text, width in zip(cells, widths)]
            tags = ("normal" if record.status == "completed" else "danger",)
            if record.id in present:
                self.table.item(record.id, values=values, tags=tags)
                self.table.move(record.id, "", index)
            else:
                self.table.insert("", index, iid=record.id, values=values, tags=tags)
            self._cells[record.id] = cells

    def _sync_empty(self) -> None:
        controller = self.controller
        if controller.error:
            text = controller.error
        elif controller.records:
            text = ""
        elif controller.loading:
            text = "正在讀取下載紀錄..."
        elif controller.text or controller.status:
            text = "沒有符合的紀錄"
        else:
            text = "還沒有下載紀錄"
        self.empty_label.configure(
            text=text, text_color=COLORS["danger_text"] if controller.error else COLORS["text_secondary"]
        )
        if text:
            self.empty_label.place(relx=0.5, rely=0.5, anchor="center")
        else:
            self.empty_label.place_forget()

    def selected(self) -> Optional[HistoryRecord]:
        selection = self.table.selection()
        return self.controller.record(selection[0]) if selection else None

    @staticmethod
    def _enable(widget: Any, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        if widget.cget("state") != state:
            widget.configure(state=state)
            if getattr(widget, "is_primary_action", False):
                widget.configure(fg_color=COLORS["brand_fill"] if enabled else COLORS["bg_elevated"])

    def _sync_buttons(self) -> None:
        record = self.selected()
        self._enable(self.again_button, record is not None and bool(record.video_id))
        self._enable(self.folder_button, record is not None and bool(record.saved_filepath or record.output_path))
        self._enable(self.remove_button, record is not None)
        self._enable(self.more_button, self.controller.has_more and not self.controller.loading)
        self._enable(self.clear_button, self.controller.total > 0 or bool(self.controller.text or self.controller.status))

    def _sync_footer(self) -> None:
        text = self._notice or self.controller.summary()
        available = self.footer.winfo_width() - self.actions.winfo_reqwidth() - int(56 * self._scaling())
        self.footer_label.configure(
            text=fit_text(text, max(40, available), scaled_measure(self.footer, self._note_font))
        )

    # -- events -----------------------------------------------------------------------------------------

    def set_shown(self, shown: bool) -> None:
        """Called by the main window when the page is switched to or away from."""
        self._shown = shown
        if shown and self._poll_job:
            self.after_cancel(self._poll_job)
            self._poll_job = self.after(1, self._poll)

    def on_show(self) -> None:
        self._notice = ""
        self.controller.message = ""
        self.controller.refresh()
        self._sync()

    def _poll(self) -> None:
        self._poll_job = None
        try:
            if self.controller.poll():
                self._sync()
        except Exception as e:
            logger.error("下載紀錄頁更新失敗: %s", type(e).__name__)
        finally:
            if not self._closed:
                self._poll_job = self.after(POLL_MS if self._shown else HIDDEN_POLL_MS, self._poll)

    def _begin_action(self) -> None:
        self._notice = ""
        self.controller.message = ""

    def _on_search_key(self, event: Any = None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(SEARCH_DELAY_MS, self._apply_search)

    def _apply_search(self) -> None:
        self._search_job = None
        self._begin_action()
        self.controller.set_text(self.search_entry.get().strip())
        self._sync()

    def _on_filter(self, key: str) -> None:
        self._begin_action()
        self.controller.set_status(key)
        self._sync()

    def _on_more(self) -> None:
        self._begin_action()
        self.controller.load_more()
        self._sync()

    def _on_remove(self) -> None:
        record = self.selected()
        if record is None:
            return
        self._begin_action()
        if self.ask_yes_no("移除紀錄", f"{record.title or record.url}\n\n{REMOVE_NOTE}"):
            self.controller.remove(record.id)
        self._sync()

    def _on_clear(self) -> None:
        self._begin_action()
        if self.ask_yes_no("清除全部下載紀錄", f"要清除全部的下載紀錄嗎？（包含目前沒有顯示的）\n\n{CLEAR_NOTE}"):
            self.controller.clear_all()
        self._sync()

    def _on_open_folder(self) -> None:
        record = self.selected()
        if record is None:
            return
        self._begin_action()
        ok, message = (False, "")
        if record.saved_filepath:
            ok, message = shell_actions.reveal_file(record.saved_filepath)
        if not ok and record.output_path:
            ok, message = shell_actions.open_folder(record.output_path)
        if not ok:
            message = message or "找不到檔案或資料夾"
        # Also when the folder was opened: the file itself may be gone
        self._notice = message
        self._sync()

    def _on_again(self) -> None:
        record = self.selected()
        if record is not None and record.video_id:
            self._begin_action()
            self.on_download_again(record)

    def get_smoke_targets(self) -> Dict[str, Any]:
        return {
            "history_header": self.header_card,
            "history_search": self.search_entry,
            "history_clear": self.clear_button,
            "history_table": self.table,
            "history_again": self.again_button,
            "history_folder": self.folder_button,
            "history_remove": self.remove_button,
            "history_more": self.more_button,
        }

    def shutdown(self) -> None:
        self._closed = True
        for job in (self._poll_job, self._search_job, self._resize_job):
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
        self._poll_job = self._search_job = self._resize_job = None
        self.controller.shutdown()

    def destroy(self) -> None:
        self.shutdown()
        super().destroy()
