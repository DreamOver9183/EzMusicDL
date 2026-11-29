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


def get_logical_work_area(scaling: float = 1.0) -> Optional[Tuple[int, int]]:
    """
    Retrieve current monitor work area in logical pixels via Windows API.

    Returns None on non-Windows platforms or if the Windows API call fails.
    """
    if platform.system() != "Windows":
        return None

    safe_scaling = scaling if scaling and scaling > 0 else 1.0

    try:
        rect = _RECT()
        # SPI_GETWORKAREA = 0x0030 (48)
        success = ctypes.windll.user32.SystemParametersInfoW(
            0x0030, 0, ctypes.byref(rect), 0
        )
        if not success:
            return None

        phys_width = rect.right - rect.left
        phys_height = rect.bottom - rect.top
        if phys_width <= 0 or phys_height <= 0:
            return None

        logical_width = int(phys_width / safe_scaling)
        logical_height = int(phys_height / safe_scaling)
        return (logical_width, logical_height)
    except Exception:
        return None
