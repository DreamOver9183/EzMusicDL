# -*- coding: utf-8 -*-
"""
Tests for single-dark theme foundation (M4 milestone):
1. COLORS hex format, exact base values, and legacy aliases.
2. TEXT_PAIRS matrix completeness and WCAG contrast (>= 4.5:1).
3. Static scan of src/ytdlp_gui/**/*.py (keys exist, text_color rules, no theme_mode, no #RRGGBB in target files).
4. Fluent icons, GLYPHS, and semantic variants.
5. pick_mono_family behavior.
6. Pillow image rendering and CTkImage creation without Tk window.
7. SettingsManager defaults, persistence, and legacy settings.json compatibility.
"""

import json
from pathlib import Path
import re
from typing import Dict, List, Set, Tuple

import pytest
from PIL import Image

from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.gui import icons
from ytdlp_gui.gui.icons import GLYPHS, _VARIANT_COLORS, get_icon, get_placeholder_thumb
from ytdlp_gui.gui.theme import COLORS, TEXT_PAIRS, pick_mono_family

HEX_COLOR_PATTERN = re.compile(r"^#[0-9A-Fa-f]{6}$")

EXPECTED_BASE_COLORS: Dict[str, str] = {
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

REMOVED_LEGACY_ALIASES: Set[str] = {
    "accent",
    "accent_hover",
    "accent_subtle",
    "accent_border",
    "bg_control",
    "bg_surface_subtle",
    "danger",
}

FORBIDDEN_TEXT_COLOR_KEYS = {
    "accent",
    "accent_hover",
    "brand_fill",
    "brand_hover",
    "brand_accent",
    "status_danger",
}


# --- WCAG Relative Luminance & Contrast Calculation ---


def _srgb_channel_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_str: str) -> float:
    h = hex_str.lstrip("#")
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (
        0.2126 * _srgb_channel_to_linear(r)
        + 0.7152 * _srgb_channel_to_linear(g)
        + 0.0722 * _srgb_channel_to_linear(b)
    )


def _contrast_ratio(hex1: str, hex2: str) -> float:
    l1 = _relative_luminance(hex1)
    l2 = _relative_luminance(hex2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


# --- Test 1: Colors format and values ---


def test_colors_format_and_values():
    """Verify that all COLORS values match #RRGGBB, base tokens match spec, and aliases resolve."""
    for key, value in COLORS.items():
        assert isinstance(value, str), f"COLORS[{key!r}] is not a string: {value!r}"
        assert HEX_COLOR_PATTERN.match(value), f"COLORS[{key!r}]={value!r} does not match ^#[0-9A-Fa-f]{{6}}$"

    for key, expected_val in EXPECTED_BASE_COLORS.items():
        assert key in COLORS, f"Base token {key!r} missing from COLORS"
        assert COLORS[key] == expected_val, f"COLORS[{key!r}]={COLORS[key]!r}, expected {expected_val!r}"

    for alias in REMOVED_LEGACY_ALIASES:
        assert alias not in COLORS, f"Legacy alias {alias!r} must not exist in COLORS"


# --- Test 2: TEXT_PAIRS matrix completeness and WCAG contrast ---


def test_text_pairs_and_wcag_contrast():
    """Verify that TEXT_PAIRS contains the exact specification matrix and passes WCAG AA contrast (>= 4.5)."""
    texts_standard = [
        "text_primary",
        "text_secondary",
        "text_muted",
        "danger_text",
        "status_downloading",
        "status_converting",
        "status_success",
    ]
    bgs_standard = [
        "bg_canvas",
        "bg_chrome",
        "bg_surface",
        "bg_elevated",
        "bg_input",
        "bg_control_hover",
    ]

    expected_pairs: Set[Tuple[str, str]] = set()
    for t in texts_standard:
        for b in bgs_standard:
            expected_pairs.add((t, b))
    expected_pairs.add(("text_primary", "danger_bg"))
    expected_pairs.add(("danger_text", "danger_bg"))
    expected_pairs.add(("text_primary", "brand_subtle"))
    expected_pairs.add(("accent_text", "brand_fill"))
    expected_pairs.add(("accent_text", "brand_hover"))

    actual_pairs = set(TEXT_PAIRS)
    assert actual_pairs == expected_pairs, f"TEXT_PAIRS mismatch: diff={actual_pairs ^ expected_pairs}"
    assert len(TEXT_PAIRS) == len(expected_pairs), "TEXT_PAIRS contains duplicate entries"

    for fg_key, bg_key in expected_pairs:
        fg_hex = COLORS[fg_key]
        bg_hex = COLORS[bg_key]
        ratio = _contrast_ratio(fg_hex, bg_hex)
        assert ratio >= 4.5, (
            f"WCAG contrast violation: pair ({fg_key}, {bg_key}) -> "
            f"({fg_hex}, {bg_hex}) contrast is {ratio:.2f} < 4.5:1"
        )


# --- Test 3: Static scan of src/ytdlp_gui/**/*.py ---


def test_static_scan_color_usages():
    """
    Statically scan src/ytdlp_gui/**/*.py (excluding logger.py and legacy components):
    1. Every referenced COLORS key exists (found references > 50).
    2. No text_color uses forbidden keys.
    3. No theme_mode, set_appearance_mode("light"), or multi-arg apply_windows_titlebar.
    4. Selected target files have zero #RRGGBB literals.
    """
    repo_root = Path(__file__).resolve().parent.parent
    src_dir = repo_root / "src" / "ytdlp_gui"
    assert src_dir.exists(), f"Source directory {src_dir} does not exist"

    excluded_rel_paths = {
        Path("utils/logger.py"),
    }

    all_py_files = [
        p for p in src_dir.rglob("*.py")
        if p.relative_to(src_dir) not in excluded_rel_paths
    ]
    assert len(all_py_files) >= 10, "Static scanner found too few python files"

    color_key_pattern = re.compile(r"(?<![A-Za-z0-9_])COLORS\[['\"]([a-zA-Z0-9_]+)['\"]\]")
    total_color_refs = 0

    for py_file in all_py_files:
        content = py_file.read_text(encoding="utf-8")
        lines = content.splitlines()

        # 1. Verify COLORS keys and ensure no legacy aliases are used
        for key in color_key_pattern.findall(content):
            total_color_refs += 1
            assert key in COLORS, f"Undefined color key {key!r} referenced in {py_file}"
            assert key not in REMOVED_LEGACY_ALIASES, f"Legacy color alias {key!r} referenced in {py_file}"

        # 2. Verify text_color rules
        for line_no, line in enumerate(lines, start=1):
            if "text_color" in line:
                for forbidden in FORBIDDEN_TEXT_COLOR_KEYS:
                    pattern = rf"text_color\s*=.*(?<![A-Za-z0-9_])COLORS\[['\"]{forbidden}['\"]\]"
                    assert not re.search(pattern, line), (
                        f"Forbidden text_color {forbidden!r} on line {line_no} in {py_file}: {line.strip()}"
                    )

        # 3. Verify no theme_mode, no set_appearance_mode("light"), no multi-arg apply_windows_titlebar
        assert "theme_mode" not in content, f"Deprecated 'theme_mode' found in {py_file}"
        assert 'set_appearance_mode("light")' not in content, f"set_appearance_mode('light') found in {py_file}"
        assert "set_appearance_mode('light')" not in content, f"set_appearance_mode('light') found in {py_file}"

        titlebar_calls = re.findall(r"apply_windows_titlebar\(([^)]*)\)", content)
        for args in titlebar_calls:
            # Arguments should be just window/self/root, no comma separating a second mode arg
            assert "," not in args, f"apply_windows_titlebar called with multiple arguments ({args}) in {py_file}"

    # Also verify tools and main.py have no legacy color alias references
    for root_file in [repo_root / "main.py", repo_root / "build.py"]:
        if root_file.exists():
            fc = root_file.read_text(encoding="utf-8")
            for key in color_key_pattern.findall(fc):
                assert key in COLORS, f"Undefined color key {key!r} in {root_file}"
                assert key not in REMOVED_LEGACY_ALIASES, f"Legacy color alias {key!r} in {root_file}"
    tools_dir = repo_root / "tools"
    if tools_dir.exists():
        for tf in tools_dir.rglob("*.py"):
            fc = tf.read_text(encoding="utf-8")
            for key in color_key_pattern.findall(fc):
                assert key in COLORS, f"Undefined color key {key!r} in {tf}"
                assert key not in REMOVED_LEGACY_ALIASES, f"Legacy color alias {key!r} in {tf}"

    assert total_color_refs > 50, f"Expected > 50 COLORS references, found {total_color_refs}"

    # 4. Check target files for zero #RRGGBB literals
    target_rel_files = [
        Path("main.py"),
        Path("gui/main_window.py"),
        Path("utils/notifications.py"),
        Path("gui/components/my_music_view.py"),
        Path("gui/components/settings_view.py"),
        Path("gui/components/parser_workbench_view.py"),
    ]

    for rel_path in target_rel_files:
        target_file = src_dir / rel_path
        assert target_file.exists(), f"Target file {target_file} not found"
        file_content = target_file.read_text(encoding="utf-8")
        hex_matches = re.findall(r"#[0-9A-Fa-f]{6}\b", file_content)
        assert not hex_matches, f"Found hardcoded #RRGGBB in {target_file}: {hex_matches}"


# --- Test 4: Icons, GLYPHS, and semantic variants ---


def test_icons_glyphs_and_variants():
    """Verify that all used variants and glyphs exist, _VARIANT_COLORS are single hex strings, and new tokens exist."""
    new_glyphs = ["queue", "batch", "image", "clear", "open_external", "filter"]
    for g in new_glyphs:
        assert g in GLYPHS, f"New glyph {g!r} missing from GLYPHS"

    new_variants = ["brand", "cyan", "amber", "emerald"]
    for v in new_variants:
        assert v in _VARIANT_COLORS, f"New variant {v!r} missing from _VARIANT_COLORS"

    for var_name, color_val in _VARIANT_COLORS.items():
        assert isinstance(color_val, str), f"_VARIANT_COLORS[{var_name!r}] is not a string: {color_val!r}"
        assert HEX_COLOR_PATTERN.match(color_val), f"_VARIANT_COLORS[{var_name!r}] is not a valid hex string: {color_val!r}"

    # Scan src for all get_icon calls
    repo_root = Path(__file__).resolve().parent.parent
    src_dir = repo_root / "src" / "ytdlp_gui"

    variant_pattern = re.compile(r"get_icon\([^)]*variant=['\"]([a-zA-Z0-9_]+)['\"]")
    name_pattern = re.compile(r"get_icon\(['\"]([a-zA-Z0-9_]+)['\"]")

    total_variant_refs = 0
    total_name_refs = 0

    for py_file in src_dir.rglob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        variants = variant_pattern.findall(content)
        total_variant_refs += len(variants)
        for v in variants:
            assert v in _VARIANT_COLORS, f"Icon variant {v!r} used in {py_file} not found in _VARIANT_COLORS"
        names = name_pattern.findall(content)
        total_name_refs += len(names)
        for n in names:
            assert n in GLYPHS, f"Icon glyph {n!r} used in {py_file} not found in GLYPHS"

    assert total_variant_refs > 20, f"Expected > 20 variant references, found {total_variant_refs}"
    assert total_name_refs > 20, f"Expected > 20 name references, found {total_name_refs}"


# --- Test 5: pick_mono_family ---


def test_pick_mono_family():
    """Verify pick_mono_family selects Cascadia Mono when available, and Consolas otherwise."""
    assert pick_mono_family(["Arial", "Cascadia Mono", "Segoe UI"]) == "Cascadia Mono"
    assert pick_mono_family({"Cascadia Mono", "Consolas"}) == "Cascadia Mono"
    assert pick_mono_family(["Arial", "Consolas", "Courier New"]) == "Consolas"
    assert pick_mono_family([]) == "Consolas"
    assert pick_mono_family(set()) == "Consolas"
    assert pick_mono_family(None) == "Consolas"


# --- Test 6: Pillow image rendering & CTkImage creation without root window ---


def test_image_rendering_level():
    """Verify image rendering and CTkImage instantiation without creating a Tk window."""
    # Test internal rendering functions
    img_fallback = icons._render_fallback_glyph("play", 18, "#FFFFFF")
    assert isinstance(img_fallback, Image.Image)
    assert img_fallback.size == (18, 18)

    img_check = icons._render_fallback_glyph("check", 18, "#10B981")
    assert isinstance(img_check, Image.Image)
    assert img_check.size == (18, 18)

    img_glyph = icons._render_glyph_image("music", 18, "#F4F4F6")
    assert isinstance(img_glyph, Image.Image)
    assert img_glyph.size == (18, 18)

    # Test get_icon for every defined variant and unknown variant
    for var in list(_VARIANT_COLORS.keys()) + ["nonexistent_variant"]:
        icon_obj = get_icon("music", size=18, variant=var)
        assert icon_obj is not None

    # Test placeholder thumbnail
    thumb = get_placeholder_thumb(120, 68)
    assert thumb is not None


# --- Test 7: SettingsManager defaults, persistence, and legacy settings.json ---


def test_settings_manager_defaults_and_persistence(app_root: Path):
    """Verify SettingsManager defaults, file persistence, and backward compatibility with theme_mode."""
    sm = SettingsManager()

    # 1. Clean defaults
    assert "theme_mode" not in sm.DEFAULT_SETTINGS, "theme_mode should not be in DEFAULT_SETTINGS"
    assert sm.get("default_audio_format") == "mp3_320"
    assert sm.get("embed_thumbnail") is True

    # 2. Persistence
    sm.set("default_audio_format", "opus_160")
    sm.set("embed_thumbnail", False)
    sm.save_settings()

    sm2 = SettingsManager()
    assert sm2.get("default_audio_format") == "opus_160"
    assert sm2.get("embed_thumbnail") is False

    # 3. Legacy settings.json with theme_mode: "light" loads gracefully without breaking new defaults
    legacy_file = sm.settings_file
    legacy_payload = {
        "output_directory": sm.get_output_directory(),
        "max_concurrent_downloads": 3,
        "theme_mode": "light",
    }
    with open(legacy_file, "w", encoding="utf-8") as f:
        json.dump(legacy_payload, f)

    sm3 = SettingsManager()
    assert sm3.get("max_concurrent_downloads") == 3
    assert sm3.get("default_audio_format") == "mp3_320"
    assert sm3.get("embed_thumbnail") is True
    # theme_mode remains present in dictionary if loaded from file, but ignored by app
    assert sm3.get("theme_mode") == "light"
