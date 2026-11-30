# -*- coding: utf-8 -*-
"""
Window geometry calculation and Windows logical work area detection.
Pure functional module with zero Tk/CustomTkinter dependencies.
"""

import ctypes
from ctypes import wintypes
import platform
from typing import NamedTuple, Optional, Tuple


class WindowGeometry(NamedTuple):
    """Calculated window dimensions and minimum constraints in logical pixels."""

    width: int
    height: int
    min_width: int
    min_height: int


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def compute_window_geometry(
    work_width: Optional[int],
    work_height: Optional[int],
    preferred: Tuple[int, int] = (1200, 760),
    minimum: Tuple[int, int] = (1020, 660),
    title_bar_reserve: int = 40,
) -> WindowGeometry:
    """
    Compute initial and minimum window geometry clamped to available work area.

    Args:
        work_width: Usable work area width in logical pixels.
        work_height: Usable work area height in logical pixels.
        preferred: Target (width, height) in logical pixels.
        minimum: Baseline minimum (width, height) in logical pixels.
        title_bar_reserve: Vertical space reserved for title bar / taskbar margin.

    Returns:
        WindowGeometry with clamped (width, height, min_width, min_height).
    """
    pref_w, pref_h = preferred
    min_w, min_h = minimum

    # Check for invalid work area values (None, non-positive)
    if (
        work_width is None
        or work_height is None
        or work_width <= 0
        or work_height <= 0
    ):
        clamped_min_w = max(1, min(min_w, pref_w))
        clamped_min_h = max(1, min(min_h, pref_h))
        return WindowGeometry(
            width=max(1, pref_w),
            height=max(1, pref_h),
            min_width=clamped_min_w,
            min_height=clamped_min_h,
        )

    available_h = max(1, work_height - title_bar_reserve)

    width = max(1, min(pref_w, work_width))
    height = max(1, min(pref_h, available_h))

    clamped_min_w = max(1, min(min_w, width))
    clamped_min_h = max(1, min(min_h, height))

    return WindowGeometry(
        width=width,
        height=height,
        min_width=clamped_min_w,
        min_height=clamped_min_h,
    )


def get_work_area_rect() -> Optional[Tuple[int, int, int, int]]:
    """
    Retrieve current monitor work area rectangle in physical pixels via Windows API.

    Returns (left, top, right, bottom) or None on non-Windows / failure.
    """
    if platform.system() != "Windows":
        return None

    try:
        rect = _RECT()
        # SPI_GETWORKAREA = 0x0030 (48)
        success = ctypes.windll.user32.SystemParametersInfoW(
            0x0030, 0, ctypes.byref(rect), 0
        )
        if not success:
            return None

        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None

        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def get_logical_work_area(scaling: float = 1.0) -> Optional[Tuple[int, int]]:
    """
    Retrieve current monitor work area in logical pixels via Windows API.

    Returns None on non-Windows platforms or if the Windows API call fails.
    """
    rect = get_work_area_rect()
    if not rect:
        return None

    left, top, right, bottom = rect
    safe_scaling = scaling if scaling and scaling > 0 else 1.0
    phys_width = right - left
    phys_height = bottom - top
    if phys_width <= 0 or phys_height <= 0:
        return None

    logical_width = int(phys_width / safe_scaling)
    logical_height = int(phys_height / safe_scaling)
    return (logical_width, logical_height)


def compute_window_position(
    work_rect: Tuple[int, int, int, int],
    width: int,
    height: int,
    scaling: Optional[float] = 1.0,
    title_bar_reserve: int = 40,
    side_reserve: int = 16,
) -> Tuple[int, int]:
    """
    Compute centered window top-left position (x, y) in physical pixels within work_rect.

    Args:
        work_rect: Physical work area rectangle (left, top, right, bottom).
        width: Client window width in logical pixels.
        height: Client window height in logical pixels.
        scaling: Display scaling factor.
        title_bar_reserve: Reserve for title bar in logical pixels.
        side_reserve: Reserve for window borders in logical pixels.

    Returns:
        (x, y) in physical pixels.
    """
    left, top, right, bottom = work_rect
    safe_scaling = scaling if scaling and scaling > 0 else 1.0
    frame_w = round((width + side_reserve) * safe_scaling)
    frame_h = round((height + title_bar_reserve) * safe_scaling)
    x = left + max(0, (right - left - frame_w) // 2)
    y = top + max(0, (bottom - top - frame_h) // 2)
    return (x, y)
