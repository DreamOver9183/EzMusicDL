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
    get_logical_work_area,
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
