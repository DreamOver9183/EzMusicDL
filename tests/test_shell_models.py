# -*- coding: utf-8 -*-
"""
Tests for shell status models, cookie state representations, and smoke validation rules (M7).
Offline verification without Tk root window creation.
"""

from pathlib import Path
import pytest

from ytdlp_gui.core.binary_manager import BootstrapReport
from ytdlp_gui.core.cookie_status import (
    ANONYMOUS,
    ATTENTION,
    COOKIE_STATUS_LABELS,
    LOADED,
)
from ytdlp_gui.gui.components.status_bar import (
    describe_cookie_status,
    describe_engine_status,
)
from ytdlp_gui.gui.theme import COLORS
from tools.ui_smoke import (
    check_font_size_rule,
    check_text_width_rule,
    check_widget_height_rule,
    check_widget_in_bounds,
)


def test_describe_engine_status_bootstrap_report():
    """Verify describe_engine_status handles BootstrapReport for success and failure."""
    # 1. Success report
    rep_ok = BootstrapReport(
        ok=True,
        ytdlp_ok=True,
        ytdlp_version="2024.03.10",
        ffmpeg_ok=True,
        ffmpeg_version="6.0",
    )
    y_txt, y_ok, f_txt, f_ok = describe_engine_status(rep_ok)
    assert y_ok is True
    assert "2024.03.10" in y_txt
    assert f_ok is True
    assert "6.0" in f_txt

    # 2. Failure report
    rep_fail = BootstrapReport(
        ok=False,
        ytdlp_ok=False,
        ytdlp_version="",
        ffmpeg_ok=False,
        ffmpeg_version="",
    )
    y_txt_f, y_ok_f, f_txt_f, f_ok_f = describe_engine_status(rep_fail)
    assert y_ok_f is False
    assert "未安裝或損壞" in y_txt_f
    assert f_ok_f is False
    assert "未安裝或損壞" in f_txt_f


def test_describe_engine_status_dict():
    """Verify describe_engine_status handles dict from binary_manager.get_engine_status()."""
    # 1. Normal dict
    dict_ok = {
        "bin_dir": "bin",
        "ytdlp": "2024.03.10",
        "ffmpeg": "6.0 (正常)",
        "deno": "1.40.0",
    }
    y_txt, y_ok, f_txt, f_ok = describe_engine_status(dict_ok)
    assert y_ok is True
    assert "2024.03.10" in y_txt
    assert f_ok is True
    assert "6.0" in f_txt

    # 2. Failure dict
    dict_fail = {
        "bin_dir": "bin",
        "ytdlp": "未安裝或損壞",
        "ffmpeg": "未安裝或損壞",
    }
    y_txt_f, y_ok_f, f_txt_f, f_ok_f = describe_engine_status(dict_fail)
    assert y_ok_f is False
    assert "未安裝或損壞" in y_txt_f
    assert f_ok_f is False
    assert "未安裝或損壞" in f_txt_f


def test_describe_engine_status_long_ffmpeg_string():
    """Excessively long FFmpeg version strings are condensed to 'FFmpeg 就緒'."""
    long_ver = "6.0-git-20240310-full_build-www.gyan.dev-extra-long"
    rep_long = BootstrapReport(
        ok=True,
        ytdlp_ok=True,
        ytdlp_version="2024.03.10",
        ffmpeg_ok=True,
        ffmpeg_version=long_ver,
    )
    _, _, f_txt, f_ok = describe_engine_status(rep_long)
    assert f_ok is True
    assert f_txt == "FFmpeg 就緒"

    dict_long = {
        "ytdlp": "2024.03.10",
        "ffmpeg": f"{long_ver} (正常)",
    }
    _, _, f_txt_d, f_ok_d = describe_engine_status(dict_long)
    assert f_ok_d is True
    assert f_txt_d == "FFmpeg 就緒"


def test_describe_cookie_status_states_and_color_keys():
    """Verify cookie state translations, labels, and existence of returned color keys."""
    # 1. Anonymous state
    lbl, color_key, attention = describe_cookie_status(ANONYMOUS)
    assert lbl == COOKIE_STATUS_LABELS[ANONYMOUS]
    assert color_key == "status_neutral"
    assert attention is False
    assert color_key in COLORS

    # 2. Loaded state
    lbl, color_key, attention = describe_cookie_status(LOADED)
    assert lbl == COOKIE_STATUS_LABELS[LOADED]
    assert color_key == "status_success"
    assert attention is False
    assert color_key in COLORS

    # 3. Attention state
    lbl, color_key, attention = describe_cookie_status(ATTENTION)
    assert lbl == COOKIE_STATUS_LABELS[ATTENTION]
    assert color_key == "status_converting"
    assert attention is True
    assert color_key in COLORS

    # 4. Unknown or None states fall back to anonymous
    for unknown in [None, "unknown", "invalid", "", 123]:
        lbl_u, key_u, att_u = describe_cookie_status(unknown)
        assert lbl_u == COOKIE_STATUS_LABELS[ANONYMOUS]
        assert key_u == "status_neutral"
        assert att_u is False
        assert key_u in COLORS


def test_ui_smoke_pure_functions():
    """Verify pure geometry and sizing rule validation functions in tools.ui_smoke."""
    # 1. Bounds check
    assert check_widget_in_bounds(10, 10, 100, 100, 500, 500)[0] is True
    assert check_widget_in_bounds(-1, -1, 501, 501, 500, 500)[0] is True  # within margin 2
    assert check_widget_in_bounds(-5, 10, 100, 100, 500, 500)[0] is False
    assert check_widget_in_bounds(10, -5, 100, 100, 500, 500)[0] is False
    assert check_widget_in_bounds(10, 10, 505, 100, 500, 500)[0] is False
    assert check_widget_in_bounds(10, 10, 100, 505, 500, 500)[0] is False

    # 2. Font size rule (12-18 pt)
    for valid_sz in [12, 13, 14, 15, 16, 17, 18]:
        assert check_font_size_rule(valid_sz)[0] is True
    for invalid_sz in [10, 11, 19, 20, 24, 8]:
        assert check_font_size_rule(invalid_sz)[0] is False

    # 3. Control height rule (>=38 standard, >=44 primary, with 1px tolerance)
    assert check_widget_height_rule(38.0, is_primary=False)[0] is True
    assert check_widget_height_rule(37.0, is_primary=False)[0] is True
    assert check_widget_height_rule(36.5, is_primary=False)[0] is False
    assert check_widget_height_rule(44.0, is_primary=True)[0] is True
    assert check_widget_height_rule(43.0, is_primary=True)[0] is True
    assert check_widget_height_rule(42.5, is_primary=True)[0] is False

    # 4. Text width rule (reqwidth <= width + 2)
    assert check_text_width_rule(100, 100)[0] is True
    assert check_text_width_rule(102, 100)[0] is True
    assert check_text_width_rule(103, 100)[0] is False


def test_ui_smoke_import_isolation():
    """Verify importing tools.ui_smoke does not alter app_root or instantiate windows."""
    import ytdlp_gui.utils.paths as paths_mod
    original_root = paths_mod.get_app_root()

    import tools.ui_smoke as smoke_mod

    # Confirm module was imported and exposed functions
    assert hasattr(smoke_mod, "check_widget_in_bounds")
    assert hasattr(smoke_mod, "run_smoke_tests")

    # Confirm paths did not change at import time
    assert paths_mod.get_app_root() == original_root
