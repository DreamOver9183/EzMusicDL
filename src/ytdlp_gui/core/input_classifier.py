# -*- coding: utf-8 -*-
"""
Input Classifier - Pure classification and batch filtering for YouTube inputs.
Does not perform any network calls or file I/O.
"""

from dataclasses import dataclass, field
import re
from typing import List, Optional, Set
import urllib.parse

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}

_DOMAIN_PREFIX_RE = re.compile(
    r"^(?:(?:www\.|m\.|music\.)?youtube\.com|youtu\.be)/",
    re.IGNORECASE,
)

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


@dataclass
class ClassifiedInput:
    kind: str
    url: str = ""
    query: str = ""
    video_id: str = ""
    list_id: str = ""
    single_url: str = ""


@dataclass
class BatchFilterResult:
    urls: List[str] = field(default_factory=list)
    duplicate_count: int = 0
    not_url_count: int = 0
    non_youtube_count: int = 0
    playlist_only_count: int = 0
    no_video_count: int = 0
    over_limit_count: int = 0

    @property
    def invalid_count(self) -> int:
        return (
            self.not_url_count
            + self.non_youtube_count
            + self.playlist_only_count
            + self.no_video_count
        )


def _extract_youtube_video_id(parsed: urllib.parse.SplitResult) -> str:
    hostname = (parsed.hostname or "").lower()
    if hostname not in _YOUTUBE_HOSTS:
        return ""

    if hostname == "youtu.be":
        parts = [p for p in parsed.path.split("/") if p]
        if parts and _VIDEO_ID_RE.match(parts[0]):
            return parts[0]
        return ""

    path = parsed.path.rstrip("/")
    if path == "/watch":
        qs = urllib.parse.parse_qs(parsed.query)
        v_list = qs.get("v")
        if v_list and v_list[0] and _VIDEO_ID_RE.match(v_list[0]):
            return v_list[0]
        return ""

    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2:
        prefix = parts[0].lower()
        candidate = parts[1]
        if prefix in ("shorts", "live", "embed"):
            if prefix == "embed" and candidate.lower() == "videoseries":
                return ""
            if _VIDEO_ID_RE.match(candidate):
                return candidate

    return ""


def _extract_youtube_list_id(parsed: urllib.parse.SplitResult) -> str:
    qs = urllib.parse.parse_qs(parsed.query)
    list_vals = qs.get("list")
    if list_vals and list_vals[0]:
        return list_vals[0].strip()
    return ""


def classify_youtube_input(text: str) -> ClassifiedInput:
    """
    Classify user input text into:
    - 'empty': empty string or whitespace
    - 'keyword': search query string
    - 'radio_url': YouTube radio mix (video ID + list starting with 'RD')
    - 'playlist_url': YouTube playlist (non-empty list=)
    - 'single_url': single track or other URL
    """
    if not text:
        return ClassifiedInput(kind="empty")
    stripped = text.strip()
    if not stripped:
        return ClassifiedInput(kind="empty")

    raw = stripped
    if _DOMAIN_PREFIX_RE.match(raw):
        raw = "https://" + raw

    lower_raw = raw.lower()
    if not (lower_raw.startswith("http://") or lower_raw.startswith("https://")) or bool(re.search(r"\s", raw)):
        return ClassifiedInput(kind="keyword", query=stripped)

    try:
        parsed = urllib.parse.urlsplit(raw)
    except Exception:
        return ClassifiedInput(kind="keyword", query=stripped)

    hostname = (parsed.hostname or "").lower()
    if hostname not in _YOUTUBE_HOSTS:
        return ClassifiedInput(kind="single_url", url=raw)

    video_id = _extract_youtube_video_id(parsed)
    list_id = _extract_youtube_list_id(parsed)

    if video_id and list_id.startswith("RD"):
        return ClassifiedInput(
            kind="radio_url",
            url=raw,
            video_id=video_id,
            list_id=list_id,
            single_url=f"https://www.youtube.com/watch?v={video_id}",
        )
    elif list_id:
        return ClassifiedInput(
            kind="playlist_url",
            url=raw,
            video_id=video_id,
            list_id=list_id,
        )
    else:
        return ClassifiedInput(
            kind="single_url",
            url=raw,
            video_id=video_id,
            list_id=list_id,
        )


def filter_batch_input(text: str, limit: int = 50) -> BatchFilterResult:
    """
    Filter batch URL input line by line.
    Returns BatchFilterResult with normalized single URLs and counts of filtered items.
    """
    res = BatchFilterResult()
    if not text:
        return res

    seen_ids: Set[str] = set()

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        raw = stripped
        if _DOMAIN_PREFIX_RE.match(raw):
            raw = "https://" + raw

        lower_raw = raw.lower()
        if not (lower_raw.startswith("http://") or lower_raw.startswith("https://")) or bool(re.search(r"\s", raw)):
            res.not_url_count += 1
            continue

        try:
            parsed = urllib.parse.urlsplit(raw)
        except Exception:
            res.not_url_count += 1
            continue

        hostname = (parsed.hostname or "").lower()
        if hostname not in _YOUTUBE_HOSTS:
            res.non_youtube_count += 1
            continue

        vid = _extract_youtube_video_id(parsed)
        if vid:
            if vid in seen_ids:
                res.duplicate_count += 1
            else:
                seen_ids.add(vid)
                if len(res.urls) < limit:
                    res.urls.append(f"https://www.youtube.com/watch?v={vid}")
                else:
                    res.over_limit_count += 1
        else:
            list_id = _extract_youtube_list_id(parsed)
            if list_id:
                res.playlist_only_count += 1
            else:
                res.no_video_count += 1

    return res
