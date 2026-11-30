# -*- coding: utf-8 -*-
"""
Static source code rules verification (M11b):
(a) No emoji characters (U+1F000–U+1FAFF, U+2600–U+27BF).
(b) No forbidden obsolete phrases ('設定與修復', '協助與修復', '純 MP3', '下載 MP3', '已存成 MP3', '轉換 MP3').
(c) No legacy module import paths or hiddenimports in src, main.py, build.py.
(d) No 'theme_mode' and no theme switching (set_appearance_mode only allows fixed 'dark').
All rules include in-memory self-validation on synthetic inputs.
"""

from pathlib import Path
import re
from typing import List, Tuple
import pytest

EMOJI_PATTERN = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]")

FORBIDDEN_PHRASES = (
    "設定與修復",
    "協助與修復",
    "純 MP3",
    "下載 MP3",
    "已存成 MP3",
    "轉換 MP3",
)

LEGACY_COMPONENT_NAMES = (
    "help_dialog",
    "music_search_view",
    "download_options",
    "download_queue",
    "progress_display",
    "simple_url_input",
    "video_preview",
    "placeholder_views",
)

_COMP_RE = re.compile(
    r"\bcomponents\.(?:" + "|".join(LEGACY_COMPONENT_NAMES) + r")\b"
)
_FROM_REL_RE = re.compile(
    r"\bfrom\s+\.[A-Za-z0-9_.]*\s+import\s+[^#\n]*\b(?:" + "|".join(LEGACY_COMPONENT_NAMES) + r")\b"
)
_FROM_REL_MODULE_RE = re.compile(
    r"\bfrom\s+\.[A-Za-z0-9_.]*(?<![A-Za-z0-9_])(?:" + "|".join(LEGACY_COMPONENT_NAMES) + r")\s+import\b"
)
_FORMAT_DETECTOR_RE = re.compile(r"\bformat_detector\b")

_THEME_MODE_RE = re.compile(r"\btheme_mode\b")
_SET_APPEARANCE_RE = re.compile(r"set_appearance_mode\s*\(([^)]*)\)")


def check_rule_a_emojis(content: str) -> List[Tuple[int, str]]:
    """Return list of (line_no, matched_emoji) for any forbidden emoji characters."""
    results = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        matches = EMOJI_PATTERN.findall(line)
        for m in matches:
            results.append((line_no, m))
    return results


def check_rule_b_forbidden_phrases(content: str) -> List[Tuple[int, str]]:
    """Return list of (line_no, phrase) for any forbidden phrases."""
    results = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        for phrase in FORBIDDEN_PHRASES:
            if phrase in line:
                results.append((line_no, phrase))
    return results


def check_rule_c_legacy_imports(content: str) -> List[Tuple[int, str]]:
    """Check for legacy component import paths, relative imports, and format_detector."""
    results = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        m1 = _COMP_RE.findall(line)
        if m1:
            for m in m1:
                results.append((line_no, m))
        m2 = _FROM_REL_RE.findall(line)
        if m2:
            for m in m2:
                results.append((line_no, m))
        m2b = _FROM_REL_MODULE_RE.findall(line)
        if m2b:
            for m in m2b:
                results.append((line_no, m))
        m3 = _FORMAT_DETECTOR_RE.findall(line)
        if m3:
            for m in m3:
                results.append((line_no, m))
    return results


def check_rule_d_theme(content: str) -> List[Tuple[int, str]]:
    """Check that theme_mode is absent and set_appearance_mode only uses fixed 'dark'."""
    results = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if _THEME_MODE_RE.search(line):
            results.append((line_no, "found 'theme_mode'"))
        for m in _SET_APPEARANCE_RE.finditer(line):
            arg = m.group(1).strip()
            if arg not in ('"dark"', "'dark'"):
                results.append((line_no, f"set_appearance_mode({arg}) != 'dark'"))
    return results


# --- Self-validation Tests on In-Memory Synthetic Data ---


def test_rule_a_self_validation():
    """Verify rule (a) catches emoji violations on synthetic in-memory strings."""
    assert len(check_rule_a_emojis("Clean text 這是正常文字")) == 0
    assert len(check_rule_a_emojis("Sample \U0001F600 smiley")) == 1
    assert len(check_rule_a_emojis("Warning \u26A0 alert")) == 1
    assert len(check_rule_a_emojis("\u2705 Checkmark")) == 1


def test_rule_b_self_validation():
    """Verify rule (b) catches forbidden phrase violations on synthetic in-memory strings."""
    assert len(check_rule_b_forbidden_phrases("正常繁體中文介面文案")) == 0
    for phrase in FORBIDDEN_PHRASES:
        bad_text = f"前置文字 {phrase} 後續文字"
        res = check_rule_b_forbidden_phrases(bad_text)
        assert len(res) == 1
        assert res[0][1] == phrase


def test_rule_c_self_validation():
    """Verify rule (c) catches legacy module imports and does not flag download_queue attributes."""
    assert len(check_rule_c_legacy_imports("from ytdlp_gui.gui.components.help_dialog import HelpDialog")) >= 1
    assert len(check_rule_c_legacy_imports("import ytdlp_gui.gui.components.download_queue")) >= 1
    assert len(check_rule_c_legacy_imports('"ytdlp_gui.gui.components.music_search_view"')) >= 1
    assert len(check_rule_c_legacy_imports("from .components import placeholder_views")) >= 1
    assert len(check_rule_c_legacy_imports("from ..components import simple_url_input")) >= 1
    assert len(check_rule_c_legacy_imports("from .download_options import DownloadOptions")) >= 1
    assert len(check_rule_c_legacy_imports("from ytdlp_gui.core.format_detector import FormatDetector")) >= 1

    safe_code = """
    from .download_queue_model import X
    self.download_queue = []
    self.download_queue: List[DownloadItem] = []
    for item in self.download_queue:
        if item.id == download_queue_id:
            pass
    queue_file = "download_queue.json"
    """
    assert len(check_rule_c_legacy_imports(safe_code)) == 0


def test_rule_d_self_validation():
    """Verify rule (d) catches theme_mode and non-dark appearance modes."""
    assert len(check_rule_d_theme('val = settings["theme_mode"]')) == 1
    assert len(check_rule_d_theme('ctk.set_appearance_mode("light")')) == 1
    assert len(check_rule_d_theme('ctk.set_appearance_mode("system")')) == 1
    assert len(check_rule_d_theme('ctk.set_appearance_mode(user_mode)')) == 1
    assert len(check_rule_d_theme('ctk.set_appearance_mode("dark")')) == 0
    assert len(check_rule_d_theme("ctk.set_appearance_mode('dark')")) == 0


# --- Codebase Scans ---


def _get_repo_files() -> List[Path]:
    repo_root = Path(__file__).resolve().parent.parent
    files: List[Path] = []
    for name in ("main.py", "build.py", "README.md", "pyproject.toml"):
        p = repo_root / name
        if p.exists():
            files.append(p)
    src_dir = repo_root / "src"
    if src_dir.exists():
        for p in sorted(src_dir.rglob("*.py")):
            files.append(p)
    tools_dir = repo_root / "tools"
    if tools_dir.exists():
        files.extend(sorted(tools_dir.rglob("*.py")))
    return files


def test_scanned_files_list_non_empty_and_known_files():
    """Verify file list is non-empty and contains expected known files."""
    repo_root = Path(__file__).resolve().parent.parent
    files = _get_repo_files()
    assert len(files) >= 15, f"Scanned files count too low: {len(files)}"

    expected_known = [
        repo_root / "main.py",
        repo_root / "build.py",
        repo_root / "README.md",
        repo_root / "pyproject.toml",
        repo_root / "src" / "ytdlp_gui" / "main.py",
        repo_root / "src" / "ytdlp_gui" / "gui" / "theme.py",
        repo_root / "src" / "ytdlp_gui" / "gui" / "main_window.py",
        repo_root / "tools" / "ui_smoke.py",
    ]
    for k in expected_known:
        assert k in files, f"Expected known file {k} missing from scan list"


def test_rule_a_no_emojis_in_codebase():
    """Verify rule (a): no emoji characters in scanned files."""
    violations = []
    for file_path in _get_repo_files():
        content = file_path.read_text(encoding="utf-8", errors="replace")
        matches = check_rule_a_emojis(content)
        for line_no, emoji_char in matches:
            violations.append(f"{file_path}:{line_no} contains emoji '{emoji_char}'")
    assert not violations, f"Emoji violations found:\n" + "\n".join(violations)


def test_rule_b_no_forbidden_phrases_in_codebase():
    """Verify rule (b): no forbidden obsolete phrases in scanned files."""
    violations = []
    for file_path in _get_repo_files():
        content = file_path.read_text(encoding="utf-8", errors="replace")
        matches = check_rule_b_forbidden_phrases(content)
        for line_no, phrase in matches:
            violations.append(f"{file_path}:{line_no} contains forbidden phrase '{phrase}'")
    assert not violations, f"Forbidden phrase violations found:\n" + "\n".join(violations)


def test_rule_c_no_legacy_imports_in_codebase():
    """Verify rule (c): no legacy module imports or hiddenimports in src, main.py, build.py."""
    repo_root = Path(__file__).resolve().parent.parent
    target_files = []
    for name in ("main.py", "build.py"):
        p = repo_root / name
        if p.exists():
            target_files.append(p)
    src_dir = repo_root / "src"
    if src_dir.exists():
        for p in sorted(src_dir.rglob("*.py")):
            target_files.append(p)

    assert len(target_files) >= 10, "Target files for import rule check too few"
    violations = []
    for file_path in target_files:
        content = file_path.read_text(encoding="utf-8", errors="replace")
        matches = check_rule_c_legacy_imports(content)
        for line_no, token in matches:
            violations.append(f"{file_path}:{line_no} references legacy module '{token}'")
    assert not violations, f"Legacy module reference violations found:\n" + "\n".join(violations)


def test_rule_d_theme_mode_and_appearance_mode_in_codebase():
    """Verify rule (d): no theme_mode and set_appearance_mode only uses fixed 'dark'."""
    violations = []
    for file_path in _get_repo_files():
        content = file_path.read_text(encoding="utf-8", errors="replace")
        matches = check_rule_d_theme(content)
        for line_no, desc in matches:
            violations.append(f"{file_path}:{line_no} {desc}")
    assert not violations, f"Theme rule violations found:\n" + "\n".join(violations)


def test_certificate_verification_is_not_turned_off_anywhere():
    """Rule (e): no option or keyword that disables HTTPS verification. yt-dlp accepts any unique prefix."""
    pattern = re.compile(
        r"no-check-c|nocheckcert|verify\s*=\s*(False|0)|CERT_NONE|_create_unverified_context"
        r"|tls_verify\W+0|check_hostname\s*=\s*False|disable_warnings",
        re.IGNORECASE,
    )
    for bad in ("--no-check-certificates", "--no-check-cert", "verify=0", "verify=False", "ssl.CERT_NONE", "-tls_verify 0", "'-tls_verify', '0'"):
        assert pattern.search(bad), bad
    hits = [
        (str(p), n)
        for p in _get_repo_files()
        if p.suffix == ".py"
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if pattern.search(line)
    ]
    assert hits == []
