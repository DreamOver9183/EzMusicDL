# -*- coding: utf-8 -*-
"""
Suggestions for song title and artist from the title of a video. Pure functions.

Only suggestions: the user decides. Anything that says something about the version of a song (live,
remix, cover, acoustic, ...) is kept, and when nothing is recognised the title stays as it is.
"""

import re
from typing import NamedTuple, Tuple


class Suggestion(NamedTuple):
    title: str
    artist: str


# A bracket or a trailing part is dropped only when it consists of nothing but these
_NOISE_WORDS = tuple(
    "official music video videoclip clip audio lyric lyrics visualizer visualiser mv m/v pv hd hq uhd fhd 4k 8k 1080p "
    "720p 60fps full version ver with in high quality colorcoded performance teaser "
    "官方 完整 高清 高畫質 高音質 無損 歌詞 歌词 動態歌詞 动态歌词 中文字幕 字幕 音樂錄影帶 音乐录影带 影片 視頻 视频 "
    "正式版 首播 原版 版".split()
) + ("color coded",)
_NOISE_SEPARATORS = frozenset("-–—_/|｜·・,，:：!！.~")
_MAX_NOISE = 200
_WORD = re.compile(r"\w", re.UNICODE)
_BRACKETS: Tuple[Tuple[str, str], ...] = (("(", ")"), ("[", "]"), ("（", "）"), ("【", "】"), ("「", "」"), ("『", "』"), ("《", "》"), ("<", ">"), ("{", "}"))
_QUOTES: Tuple[Tuple[str, str], ...] = (("《", "》"), ("【", "】"), ("「", "」"), ("『", "』"))
_DASH = re.compile(r"\s+[-–—－]\s+|\s*[–—]\s*|\s+[-－]|[-－]\s+")
_CHANNEL_SUFFIX = re.compile(
    r"\s*(?:-\s*topic|vevo|official(?:\s+(?:artist\s+)?channel)?|官方頻道|官方频道|官方專屬頻道|頻道)\s*$", re.IGNORECASE
)


def _is_noise(text: str) -> bool:
    """
    Nothing but the words above and separators. Not a regular expression: the uploader chooses the text, and
    words that overlap (版 and 完整版) would let a title keep the program busy for hours.
    """
    text = text.strip().lower()
    if not _WORD.search(text) or len(text) > _MAX_NOISE:
        return False
    reachable = {0}
    for position in range(len(text)):
        if position in reachable:
            if text[position].isspace() or text[position] in _NOISE_SEPARATORS:
                reachable.add(position + 1)
            reachable.update(position + len(word) for word in _NOISE_WORDS if text.startswith(word, position))
    return len(text) in reachable


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text)
    return text.strip(" \t-–—－_|｜·・,，:：~")


def _drop_noise(text: str) -> str:
    for opening, closing in _BRACKETS:
        pattern = re.compile(re.escape(opening) + r"([^" + re.escape(opening + closing) + r"]*)" + re.escape(closing))
        text = pattern.sub(lambda m: " " if _is_noise(m.group(1)) or not m.group(1).strip() else m.group(0), text)
    text = re.sub(r"([\]\)）】」』》])(?=\S)", r"\1 ", text)
    # Trailing parts such as "| Official Video" or "- MV"
    while True:
        match = re.search(r"^(.*\S)\s*(?:[|｜/]|\s[-–—－])\s*([^|｜/]+)$", text)
        if not match or not _is_noise(match.group(2)):
            break
        text = match.group(1)
    # ... and "Song Official Video" without any separator
    words = text.split(" ")
    cut = len(words)
    while cut > 1 and _is_noise(words[cut - 1]):
        cut -= 1
    # One word alone can be part of the name ("Video", "Full"); two in a row are not
    if len(words) - cut >= 2:
        text = " ".join(words[:cut])
    return _tidy(text)


def clean_channel(name: str) -> str:
    cleaned = _CHANNEL_SUFFIX.sub("", name or "").strip()
    return cleaned or (name or "").strip()


def suggest(title: str, uploader: str = "") -> Suggestion:
    original = (title or "").strip()
    cleaned = _drop_noise(original)
    if not _WORD.search(cleaned):
        return Suggestion(original, "")

    parts = [_tidy(p) for p in _DASH.split(cleaned)]
    if len(parts) == 2 and all(_WORD.search(p) for p in parts):
        return Suggestion(parts[1], parts[0])

    if len(parts) == 1:
        for opening, closing in sorted(_QUOTES, key=lambda q: cleaned.find(q[0]) % 10000):
            # Artist《Title》 or Artist《Title》 (Live)
            match = re.fullmatch(
                rf"([^{opening}{closing}]+){re.escape(opening)}([^{opening}{closing}]+){re.escape(closing)}(.*)", cleaned
            )
            if match and all(_WORD.search(_tidy(match.group(i))) for i in (1, 2)):
                rest = match.group(3).strip()
                return Suggestion(_tidy(f"{match.group(2)} {rest}") if rest else _tidy(match.group(2)), _tidy(match.group(1)))

    # YouTube's own "Artist - Topic" channels name the artist; other channels may be anybody
    if re.search(r"-\s*topic\s*$", uploader or "", re.IGNORECASE):
        return Suggestion(cleaned, clean_channel(uploader))
    return Suggestion(cleaned, "")
