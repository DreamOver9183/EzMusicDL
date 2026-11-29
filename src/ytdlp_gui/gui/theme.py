# -*- coding: utf-8 -*-
"""
Native Windows 11 Fluent Design Tokens, Fonts, and DWM Titlebar Integration.
Single Dark Theme System (M4).
"""

import ctypes
import platform
from typing import Dict, List, Optional, Tuple

import customtkinter as ctk

FONT_FAMILY = "Microsoft JhengHei UI"

ColorToken = str

COLORS: Dict[str, str] = {
    "bg_canvas": "#0F0F11",
    "bg_chrome": "#141417",
    "bg_surface": "#18181C",
    "bg_elevated": "#222228",
    "bg_input": "#121215",
    "bg_control_hover": "#2C2C34",
    "thumb_bg": "#222228",
    "border_hairline": "#2A2A32",
    "border_input": "#363642",
    "text_primary": "#F4F4F6",
    "text_secondary": "#9CA3AF",
    "text_muted": "#969CA8",
    "accent_text": "#FFFFFF",
    "danger_text": "#FF8A8A",
    "brand_fill": "#E03131",
    "brand_hover": "#C92A2A",
    "brand_accent": "#FF4545",
    "brand_subtle": "#2B1719",
    "status_downloading": "#38BDF8",
    "status_converting": "#F59E0B",
    "status_success": "#10B981",
    "status_danger": "#EF4444",
    "status_neutral": "#6B7280",
    "danger_bg": "#331A1A",
    "danger_border": "#6E2B2A",
}

# ---------------------------------------------------------------------------
# 舊鍵名別名（舊畫面仍在使用，M11 才移除；值必須引用上表的值）
# ---------------------------------------------------------------------------
_LEGACY_COLOR_ALIASES: Dict[str, str] = {
    "accent": COLORS["brand_fill"],
    "accent_hover": COLORS["brand_hover"],
    "accent_subtle": COLORS["brand_subtle"],
    "accent_border": COLORS["brand_accent"],
    "bg_control": COLORS["bg_elevated"],
    "bg_surface_subtle": COLORS["bg_elevated"],
    "danger": COLORS["danger_text"],
}
COLORS.update(_LEGACY_COLOR_ALIASES)

# ---------------------------------------------------------------------------
# 合法文字配對矩陣 (文字鍵, 底色鍵)，供畫面排版與 WCAG 對比測試使用
# ---------------------------------------------------------------------------
TEXT_PAIRS: List[Tuple[str, str]] = [
    # text_primary, text_secondary, text_muted, danger_text, status_downloading, status_converting, status_success
    # × bg_canvas, bg_chrome, bg_surface, bg_elevated, bg_input, bg_control_hover
    ("text_primary", "bg_canvas"),
    ("text_primary", "bg_chrome"),
    ("text_primary", "bg_surface"),
    ("text_primary", "bg_elevated"),
    ("text_primary", "bg_input"),
    ("text_primary", "bg_control_hover"),
    ("text_secondary", "bg_canvas"),
    ("text_secondary", "bg_chrome"),
    ("text_secondary", "bg_surface"),
    ("text_secondary", "bg_elevated"),
    ("text_secondary", "bg_input"),
    ("text_secondary", "bg_control_hover"),
    ("text_muted", "bg_canvas"),
    ("text_muted", "bg_chrome"),
    ("text_muted", "bg_surface"),
    ("text_muted", "bg_elevated"),
    ("text_muted", "bg_input"),
    ("text_muted", "bg_control_hover"),
    ("danger_text", "bg_canvas"),
    ("danger_text", "bg_chrome"),
    ("danger_text", "bg_surface"),
    ("danger_text", "bg_elevated"),
    ("danger_text", "bg_input"),
    ("danger_text", "bg_control_hover"),
    ("status_downloading", "bg_canvas"),
    ("status_downloading", "bg_chrome"),
    ("status_downloading", "bg_surface"),
    ("status_downloading", "bg_elevated"),
    ("status_downloading", "bg_input"),
    ("status_downloading", "bg_control_hover"),
    ("status_converting", "bg_canvas"),
    ("status_converting", "bg_chrome"),
    ("status_converting", "bg_surface"),
    ("status_converting", "bg_elevated"),
    ("status_converting", "bg_input"),
    ("status_converting", "bg_control_hover"),
    ("status_success", "bg_canvas"),
    ("status_success", "bg_chrome"),
    ("status_success", "bg_surface"),
    ("status_success", "bg_elevated"),
    ("status_success", "bg_input"),
    ("status_success", "bg_control_hover"),
    # text_primary, danger_text × danger_bg
    ("text_primary", "danger_bg"),
    ("danger_text", "danger_bg"),
    # text_primary × brand_subtle
    ("text_primary", "brand_subtle"),
    # accent_text × brand_fill, brand_hover
    ("accent_text", "brand_fill"),
    ("accent_text", "brand_hover"),
]

RADIUS = {
    "control": 6,
    "panel": 8,
}


def font(size: int = 16, bold: bool = False) -> ctk.CTkFont:
    """Create a Microsoft JhengHei UI font with consistent sizing."""
    return ctk.CTkFont(
        family=FONT_FAMILY,
        size=size,
        weight="bold" if bold else "normal",
    )


def pick_mono_family(available) -> str:
    """Return 'Cascadia Mono' if available, otherwise fallback to 'Consolas'."""
    if available and "Cascadia Mono" in available:
        return "Cascadia Mono"
    return "Consolas"


_MONO_FAMILY: Optional[str] = None


def _get_mono_family() -> str:
    global _MONO_FAMILY
    if _MONO_FAMILY is not None:
        return _MONO_FAMILY
    try:
        import tkinter.font as tkfont
        fams = tkfont.families()
        _MONO_FAMILY = pick_mono_family(fams)
        return _MONO_FAMILY
    except Exception:
        return "Consolas"


def mono_font(size: int = 14, bold: bool = False) -> ctk.CTkFont:
    """Create a monospace font (Cascadia Mono or Consolas) with consistent sizing."""
    family = _get_mono_family()
    return ctk.CTkFont(
        family=family,
        size=size,
        weight="bold" if bold else "normal",
    )


def _hex_to_colorref(hex_color: str) -> int:
    """Convert #RRGGBB string to Windows COLORREF (0x00BBGGRR)."""
    h = hex_color.lstrip("#")
    r = int(h[0:2], 16)
    g = int(h[2:4], 16)
    b = int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def apply_windows_titlebar(window) -> None:
    """Synchronize native Windows 11 titlebar dark mode and caption color."""
    if platform.system() != "Windows":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        if not hwnd:
            return

        dwmapi = ctypes.windll.dwmapi

        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        val_dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val_dark), ctypes.sizeof(val_dark))

        # DWMWA_CAPTION_COLOR = 35, DWMWA_TEXT_COLOR = 36 (Windows 11 22000+)
        caption_hex = COLORS["bg_canvas"]
        text_hex = COLORS["text_primary"]

        val_cap = ctypes.c_int(_hex_to_colorref(caption_hex))
        val_txt = ctypes.c_int(_hex_to_colorref(text_hex))
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(val_cap), ctypes.sizeof(val_cap))
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(val_txt), ctypes.sizeof(val_txt))
    except Exception:
        pass
