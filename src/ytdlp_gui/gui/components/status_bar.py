# -*- coding: utf-8 -*-
"""
Status bar component - Bottom bar displaying engine readiness, cookie lamp, and version.
Single Dark Theme System. Height ~44px, no file path display.
"""

from typing import Any, Callable, Dict, Optional, Tuple
import customtkinter as ctk
from PIL import Image, ImageDraw

from ytdlp_gui import __version__
from ytdlp_gui.core.cookie_status import (
    ANONYMOUS,
    ATTENTION,
    COOKIE_STATUS_LABELS,
    LOADED,
)
from ytdlp_gui.gui import icons
from ytdlp_gui.gui.icons import get_icon
from ytdlp_gui.gui.theme import COLORS, font, mono_font


def describe_engine_status(report_or_status_dict: Any) -> Tuple[str, bool, str, bool]:
    """
    Parse engine report or dict into (ytdlp_text, ytdlp_ok, ffmpeg_text, ffmpeg_ok).
    Pure function with zero Tk dependencies.
    """
    if report_or_status_dict is None:
        return ("yt-dlp 未安裝或損壞", False, "FFmpeg 未安裝或損壞", False)

    # 1. Dict format (from binary_manager.get_engine_status())
    if isinstance(report_or_status_dict, dict):
        ytdlp_raw = str(report_or_status_dict.get("ytdlp", "")).strip()
        ffmpeg_raw = str(report_or_status_dict.get("ffmpeg", "")).strip()

        # yt-dlp evaluation
        if (
            not ytdlp_raw
            or "未安裝或損壞" in ytdlp_raw
            or "失敗" in ytdlp_raw
            or "錯誤" in ytdlp_raw
        ):
            ytdlp_ok = False
            ytdlp_text = (
                ytdlp_raw
                if ytdlp_raw.startswith("yt-dlp")
                else f"yt-dlp {ytdlp_raw or '未安裝或損壞'}"
            )
        else:
            ytdlp_ok = True
            ytdlp_text = (
                ytdlp_raw
                if ytdlp_raw.startswith("yt-dlp")
                else f"yt-dlp {ytdlp_raw}"
            )

        # FFmpeg evaluation
        if (
            not ffmpeg_raw
            or "未安裝或損壞" in ffmpeg_raw
            or "失敗" in ffmpeg_raw
            or "錯誤" in ffmpeg_raw
        ):
            ffmpeg_ok = False
            ffmpeg_text = (
                ffmpeg_raw
                if ffmpeg_raw.startswith("FFmpeg")
                else f"FFmpeg {ffmpeg_raw or '未安裝或損壞'}"
            )
        else:
            ffmpeg_ok = True
            clean_ff = ffmpeg_raw
            if clean_ff.endswith("(正常)"):
                clean_ff = clean_ff[:-4].strip()
            if clean_ff.startswith("FFmpeg"):
                clean_ff = clean_ff[6:].strip()

            if len(clean_ff) > 16 or not clean_ff:
                ffmpeg_text = "FFmpeg 就緒"
            else:
                ffmpeg_text = f"FFmpeg {clean_ff}"

        return (ytdlp_text, ytdlp_ok, ffmpeg_text, ffmpeg_ok)

    # 2. BootstrapReport format
    report = report_or_status_dict
    ytdlp_ok = bool(getattr(report, "ytdlp_ok", False))
    ytdlp_ver = str(getattr(report, "ytdlp_version", "") or "").strip()
    if ytdlp_ok:
        ytdlp_text = f"yt-dlp {ytdlp_ver}" if ytdlp_ver else "yt-dlp 就緒"
    else:
        ytdlp_text = f"yt-dlp {ytdlp_ver or '未安裝或損壞'}"

    ffmpeg_ok = bool(getattr(report, "ffmpeg_ok", False))
    ffmpeg_ver = str(getattr(report, "ffmpeg_version", "") or "").strip()
    if ffmpeg_ok:
        clean_ff = ffmpeg_ver
        if clean_ff.startswith("FFmpeg"):
            clean_ff = clean_ff[6:].strip()
        if len(clean_ff) > 16 or not clean_ff:
            ffmpeg_text = "FFmpeg 就緒"
        else:
            ffmpeg_text = f"FFmpeg {clean_ff}"
    else:
        ffmpeg_text = f"FFmpeg {ffmpeg_ver or '未安裝或損壞'}"

    return (ytdlp_text, ytdlp_ok, ffmpeg_text, ffmpeg_ok)


def describe_cookie_status(state: Optional[str]) -> Tuple[str, str, bool]:
    """
    Parse cookie status string into (label, dot_color_key, needs_attention).
    Pure function with zero Tk dependencies.
    """
    if state == LOADED:
        return (COOKIE_STATUS_LABELS[LOADED], "status_success", False)
    if state == ATTENTION:
        return (COOKIE_STATUS_LABELS[ATTENTION], "status_converting", True)
    # Default to anonymous for ANONYMOUS and unknown states
    return (COOKIE_STATUS_LABELS[ANONYMOUS], "status_neutral", False)


_COOKIE_ICON_CACHE: Dict[Tuple[str, bool], ctk.CTkImage] = {}


def _create_cookie_icon(dot_color_key: str, needs_attention: bool) -> ctk.CTkImage:
    cache_key = (dot_color_key, needs_attention)
    if cache_key in _COOKIE_ICON_CACHE:
        return _COOKIE_ICON_CACHE[cache_key]

    dot_hex = COLORS.get(dot_color_key, COLORS["status_neutral"])
    scale = 2

    if needs_attention:
        w_logical = 28
        h_logical = 14
        w_px = w_logical * scale
        h_px = h_logical * scale
        img = Image.new("RGBA", (w_px, h_px), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        # Dot on left
        draw.ellipse((2 * scale, 3 * scale, 10 * scale, 11 * scale), fill=dot_hex)
        # Warning glyph on right
        warning_img = icons._render_glyph_image("warning", 14 * scale, dot_hex)
        img.paste(warning_img, (14 * scale, 0), warning_img)
        rendered = img.resize((w_logical, h_logical), Image.Resampling.LANCZOS)
        icon = ctk.CTkImage(
            light_image=rendered, dark_image=rendered, size=(w_logical, h_logical)
        )
    else:
        sz_logical = 12
        s_px = sz_logical * scale
        img = Image.new("RGBA", (s_px, s_px), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        pad = 2 * scale
        draw.ellipse((pad, pad, s_px - pad, s_px - pad), fill=dot_hex)
        rendered = img.resize((sz_logical, sz_logical), Image.Resampling.LANCZOS)
        icon = ctk.CTkImage(
            light_image=rendered, dark_image=rendered, size=(sz_logical, sz_logical)
        )

    _COOKIE_ICON_CACHE[cache_key] = icon
    return icon


class StatusBar(ctk.CTkFrame):
    """
    Bottom status bar component.

    Displays yt-dlp version, FFmpeg status, clickable Cookie lamp, and app version.
    """

    def __init__(
        self, parent, on_cookie_click: Optional[Callable[[], None]] = None
    ):
        super().__init__(
            parent,
            fg_color=COLORS["bg_chrome"],
            corner_radius=0,
            height=44,
        )
        self.pack_propagate(False)
        self.grid_propagate(False)
        self.on_cookie_click = on_cookie_click

        # 1px top hairline divider
        ctk.CTkFrame(
            self,
            height=1,
            fg_color=COLORS["border_hairline"],
            corner_radius=0,
        ).pack(side="top", fill="x")

        bar_body = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        bar_body.pack(side="top", fill="both", expand=True, padx=16)

        left_box = ctk.CTkFrame(bar_body, fg_color="transparent")
        left_box.pack(side="left", fill="y")

        self.ytdlp_lbl = ctk.CTkLabel(
            left_box,
            text="yt-dlp",
            image=get_icon("check", size=14, variant="emerald"),
            compound="left",
            font=mono_font(13),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.ytdlp_lbl.pack(side="left", padx=(0, 6))

        ctk.CTkLabel(
            left_box,
            text="·",
            font=font(13),
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=(0, 6))

        self.ffmpeg_lbl = ctk.CTkLabel(
            left_box,
            text="FFmpeg",
            image=get_icon("check", size=14, variant="emerald"),
            compound="left",
            font=mono_font(13),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.ffmpeg_lbl.pack(side="left", padx=(0, 10))

        ctk.CTkLabel(
            left_box,
            text="·",
            font=font(13),
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=(0, 8))

        # Clickable Cookie lamp button (height >= 38)
        self.cookie_lamp = ctk.CTkButton(
            left_box,
            text=COOKIE_STATUS_LABELS[ANONYMOUS],
            image=_create_cookie_icon("status_neutral", False),
            compound="left",
            width=60,
            height=38,
            font=font(13),
            fg_color="transparent",
            hover_color=COLORS["bg_control_hover"],
            text_color=COLORS["text_secondary"],
            corner_radius=6,
            command=self._handle_cookie_click,
        )
        self.cookie_lamp.pack(side="left")

        # Right side: App version
        right_box = ctk.CTkFrame(bar_body, fg_color="transparent")
        right_box.pack(side="right", fill="y")

        self.version_lbl = ctk.CTkLabel(
            right_box,
            text=f"v{__version__}",
            font=mono_font(13),
            text_color=COLORS["text_secondary"],
            anchor="e",
        )
        self.version_lbl.pack(side="right")

    def _handle_cookie_click(self) -> None:
        if self.on_cookie_click:
            self.on_cookie_click()

    def set_engine(self, report_or_status_dict: Any) -> None:
        """Update engine status displays based on report or status dict."""
        ytdlp_text, ytdlp_ok, ffmpeg_text, ffmpeg_ok = describe_engine_status(
            report_or_status_dict
        )

        y_img = (
            get_icon("check", size=14, variant="emerald")
            if ytdlp_ok
            else get_icon("warning", size=14, variant="amber")
        )
        self.ytdlp_lbl.configure(text=f" {ytdlp_text}", image=y_img)

        f_img = (
            get_icon("check", size=14, variant="emerald")
            if ffmpeg_ok
            else get_icon("warning", size=14, variant="amber")
        )
        self.ffmpeg_lbl.configure(text=f" {ffmpeg_text}", image=f_img)

    def set_engine_busy(self, ytdlp_ready: bool = False) -> None:
        """Engines are being checked or installed for the first time."""
        pending = get_icon("info", size=14, variant="muted")
        if not ytdlp_ready:
            self.ytdlp_lbl.configure(text=" yt-dlp 準備中", image=pending)
        self.ffmpeg_lbl.configure(text=" FFmpeg 準備中", image=pending)

    def set_cookie(self, state: Optional[str]) -> None:
        """Update cookie lamp button status dot, warning icon, and text."""
        label, dot_color_key, needs_attention = describe_cookie_status(state)
        icon = _create_cookie_icon(dot_color_key, needs_attention)
        self.cookie_lamp.configure(text=label, image=icon)
