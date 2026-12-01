# -*- coding: utf-8 -*-
"""File and folder names from text written by somebody else. Pure functions."""

import re
import unicodedata
from typing import Optional

# The same look-alikes yt-dlp uses with --windows-filenames
_REPLACEMENTS = str.maketrans(
    {"<": "＜", ">": "＞", ":": "：", '"': "＂", "/": "⧸", "\\": "⧹", "|": "｜", "?": "？", "*": "＊"}
)
# Invisible direction marks can make "song<reversed>3pm.exe" look like something it is not
_INVISIBLE = {
    0x00AD, 0x061C, 0x180E, 0x200B, 0x200E, 0x200F, 0x2028, 0x2029, 0xFEFF,
    *range(0x202A, 0x202F), *range(0x2060, 0x2070), *range(0xE0000, 0xE0080),
}
_RESERVED = re.compile(r"(con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", re.IGNORECASE)
MAX_NAME = 180
_MAX_PATH = 255
_MIN_NAME = 20


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _shorten(text: str, limit: int) -> str:
    """Windows counts UTF-16 units; a character outside the BMP is never cut in half."""
    while text and _utf16_length(text) > limit:
        text = text[:-1]
    return text


def sanitize_name(text: str, fallback: str = "未命名", limit: int = MAX_NAME) -> str:
    """One name (no separators) that Windows accepts and that cannot leave its folder."""
    text = unicodedata.normalize("NFC", str(text or ""))
    text = "".join(
        c for c in text.translate(_REPLACEMENTS)
        if ord(c) not in _INVISIBLE and not unicodedata.category(c) in ("Cc", "Cs")
    )
    text = re.sub(r"\s+", " ", text).strip(" .")
    text = _shorten(text, limit).strip(" .")
    if not text:
        text = fallback
    return f"_{text}" if _RESERVED.fullmatch(text) else text


def final_stem(
    original: str, folder: str, extension: str, title: str = "", track_number: int = 0, digits: int = 2
) -> Optional[str]:
    """
    File name (without extension) for a song whose name the user changed or numbered; None when the
    name that yt-dlp chose is to be kept. Leaves room for " (999)" below the path limit of Windows.
    """
    if not title and track_number <= 0:
        return None
    room = _MAX_PATH - _utf16_length(str(folder)) - 1 - _utf16_length(extension) - len(" (999)")
    limit = max(_MIN_NAME, min(MAX_NAME, room))
    prefix = f"{track_number:0{max(2, digits)}d} - " if track_number > 0 else ""
    name = sanitize_name(title or original, limit=limit - len(prefix))
    return f"{prefix}{name}"
