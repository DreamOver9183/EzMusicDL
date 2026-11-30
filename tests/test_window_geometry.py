# -*- coding: utf-8 -*-
"""
Tests for window geometry and work area calculation (Milestone M7).
Offline verification with zero Tkinter window instantiation.
"""

import ast
from pathlib import Path
import pytest

from ytdlp_gui.gui.window_geometry import (
    WindowGeometry,
    compute_window_geometry,
    compute_window_position,
    get_logical_work_area,
    get_work_area_rect,
)


def test_standard_work_area_1920x1040():
    """1920x1040 work area produces preferred (1200x760) and minimum (1020x660)."""
    geom = compute_window_geometry(1920, 1040)
    assert isinstance(geom, WindowGeometry)
    assert geom.width == 1200
    assert geom.height == 760
    assert geom.min_width == 1020
    assert geom.min_height == 660


def test_constrained_height_work_area_1280x672():
    """1280x672 work area clamps height to available height (672 - 40 = 632)."""
    geom = compute_window_geometry(1280, 672)
    assert geom.width == 1200
    assert geom.height == 632
    assert geom.min_width == 1020
    assert geom.min_height == 632
    assert geom.width <= 1280
    assert geom.height <= 672 - 40
    assert geom.min_width <= geom.width
    assert geom.min_height <= geom.height


def test_small_work_area_800x500():
    """800x500 work area clamps both width and height to available boundaries."""
    geom = compute_window_geometry(800, 500)
    assert geom.width == 800
    assert geom.height == 460
    assert geom.min_width == 800
    assert geom.min_height == 460
    assert geom.width <= 800
    assert geom.height <= 500 - 40
    assert geom.min_width <= geom.width
    assert geom.min_height <= geom.height
    assert geom.width >= 1
    assert geom.height >= 1


def test_invalid_work_area_values():
    """Invalid, zero, negative, or None work area values gracefully fallback to preferred."""
    for w, h in [(0, 0), (-100, -200), (0, 800), (1200, 0), (None, None), (-50, 1000)]:
        geom = compute_window_geometry(w, h)
        assert geom.width == 1200
        assert geom.height == 760
        assert geom.min_width == 1020
        assert geom.min_height == 660


def test_no_tkinter_imports_in_window_geometry():
    """Verify window_geometry.py does not import tkinter or customtkinter statically."""
    module_path = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "ytdlp_gui"
        / "gui"
        / "window_geometry.py"
    )
    assert module_path.exists(), f"Source file {module_path} not found"
    tree = ast.parse(module_path.read_text(encoding="utf-8"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "tkinter" not in alias.name.lower(), (
                    f"Forbidden import '{alias.name}' in window_geometry.py"
                )
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                assert "tkinter" not in node.module.lower(), (
                    f"Forbidden from-import '{node.module}' in window_geometry.py"
                )


def test_get_logical_work_area_scaling(monkeypatch: pytest.MonkeyPatch):
    """Verify get_logical_work_area divides physical dimensions by scaling factor."""
    import ctypes
    from ytdlp_gui.gui import window_geometry

    def fake_spi(action, param, ref, winini):
        rect = ref._obj
        rect.left = 0
        rect.top = 0
        rect.right = 1920
        rect.bottom = 1040
        return 1

    monkeypatch.setattr(window_geometry.platform, "system", lambda: "Windows")
    monkeypatch.setattr(ctypes.windll.user32, "SystemParametersInfoW", fake_spi)

    # 1.0x scaling
    res_1 = get_logical_work_area(1.0)
    assert res_1 == (1920, 1040)

    # 1.25x scaling
    res_125 = get_logical_work_area(1.25)
    assert res_125 == (int(1920 / 1.25), int(1040 / 1.25))

    # Zero or negative scaling falls back to 1.0
    res_neg = get_logical_work_area(0.0)
    assert res_neg == (1920, 1040)


def test_get_logical_work_area_non_windows(monkeypatch: pytest.MonkeyPatch):
    """get_logical_work_area returns None on non-Windows platforms."""
    from ytdlp_gui.gui import window_geometry

    system_called = False

    def fake_system():
        nonlocal system_called
        system_called = True
        return "Linux"

    monkeypatch.setattr(window_geometry.platform, "system", fake_system)

    res = get_logical_work_area(1.0)
    assert system_called is True
    assert res is None


def test_get_logical_work_area_spi_failure(monkeypatch: pytest.MonkeyPatch):
    """get_logical_work_area returns None when SystemParametersInfoW returns 0."""
    import ctypes
    from ytdlp_gui.gui import window_geometry

    spi_calls = 0

    def fake_spi_failure(action, param, ref, winini):
        nonlocal spi_calls
        spi_calls += 1
        return 0

    monkeypatch.setattr(window_geometry.platform, "system", lambda: "Windows")
    monkeypatch.setattr(ctypes.windll.user32, "SystemParametersInfoW", fake_spi_failure)

    res = get_logical_work_area(1.0)
    assert spi_calls == 1
    assert res is None


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_compute_window_position_1920x1020_scales(scale: float):
    """
    (0, 0, 1920, 1020) work area at 1.0, 1.25, 1.5 scales:
    window bottom (y + round((h+40)*s)) <= 1020 and window is centered.
    """
    work_rect = (0, 0, 1920, 1020)
    logical_w = int(1920 / scale)
    logical_h = int(1020 / scale)
    geom = compute_window_geometry(logical_w, logical_h)
    x, y = compute_window_position(work_rect, geom.width, geom.height, scale)

    frame_w = round((geom.width + 16) * scale)
    frame_h = round((geom.height + 40) * scale)

    # 1. Must fit within bottom boundary <= 1020
    assert y + frame_h <= 1020
    assert x + frame_w <= 1920

    # 2. Must be centered
    expected_x = (1920 - frame_w) // 2
    expected_y = (1020 - frame_h) // 2
    assert x == expected_x
    assert y == expected_y


def test_compute_window_position_taskbar_top_or_left():
    """
    Work area with taskbar at top or left (non-zero left/top):
    window positions within work area without covering taskbars.
    """
    # Taskbar at top (height 40): left=0, top=40, right=1920, bottom=1080
    top_taskbar_rect = (0, 40, 1920, 1080)
    geom_top = compute_window_geometry(1920, 1040)
    x1, y1 = compute_window_position(top_taskbar_rect, geom_top.width, geom_top.height, 1.0)
    frame_w1 = round((geom_top.width + 16) * 1.0)
    frame_h1 = round((geom_top.height + 40) * 1.0)
    assert x1 >= 0 and y1 >= 40
    assert x1 + frame_w1 <= 1920
    assert y1 + frame_h1 <= 1080
    assert y1 == 40 + (1080 - 40 - frame_h1) // 2

    # Taskbar at left (width 60): left=60, top=0, right=1920, bottom=1080
    left_taskbar_rect = (60, 0, 1920, 1080)
    geom_left = compute_window_geometry(1860, 1080)
    x2, y2 = compute_window_position(left_taskbar_rect, geom_left.width, geom_left.height, 1.0)
    frame_w2 = round((geom_left.width + 16) * 1.0)
    frame_h2 = round((geom_left.height + 40) * 1.0)
    assert x2 >= 60 and y2 >= 0
    assert x2 + frame_w2 <= 1920
    assert y2 + frame_h2 <= 1080
    assert x2 == 60 + (1920 - 60 - frame_w2) // 2


def test_compute_window_position_larger_than_work_area():
    """
    When window is larger than available work area, it aligns to work area top-left.
    """
    # Small work area: left=50, top=60, right=850, bottom=660 (width 800, height 600)
    small_rect = (50, 60, 850, 660)
    x, y = compute_window_position(small_rect, 1200, 760, 1.0)
    assert x == 50
    assert y == 60


def test_get_work_area_rect_behavior(monkeypatch: pytest.MonkeyPatch):
    """Verify get_work_area_rect returns physical rectangle on Windows and None on failure or non-Windows."""
    import ctypes
    from ytdlp_gui.gui import window_geometry

    def fake_spi(action, param, ref, winini):
        rect = ref._obj
        rect.left = 10
        rect.top = 20
        rect.right = 1910
        rect.bottom = 1030
        return 1

    monkeypatch.setattr(window_geometry.platform, "system", lambda: "Windows")
    monkeypatch.setattr(ctypes.windll.user32, "SystemParametersInfoW", fake_spi)

    res = get_work_area_rect()
    assert res == (10, 20, 1910, 1030)

    # SPI failure
    monkeypatch.setattr(ctypes.windll.user32, "SystemParametersInfoW", lambda *args: 0)
    assert get_work_area_rect() is None

    # Non-Windows
    monkeypatch.setattr(window_geometry.platform, "system", lambda: "Darwin")
    assert get_work_area_rect() is None


def test_compute_window_position_invalid_scaling():
    """Verify compute_window_position treats 0, negative, or None scaling as 1.0."""
    work_rect = (0, 0, 1920, 1020)
    expected = compute_window_position(work_rect, 1200, 760, 1.0)
    for bad_scaling in (0, 0.0, -1.0, -0.5, None):
        res = compute_window_position(work_rect, 1200, 760, bad_scaling)
        assert res == expected
