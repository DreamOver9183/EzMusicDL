# -*- coding: utf-8 -*-
"""
Audio Formats - Format specifications, quality labels, and CLI argument mapping
for EasyMusicDL (MP3 320k, M4A, OPUS).
"""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

COVER_ARGS: Tuple[str, ...] = ("--embed-thumbnail", "--convert-thumbnails", "jpg")
DEFAULT_AUDIO_FORMAT: str = "mp3_320"


@dataclass(frozen=True)
class AudioFormat:
    key: str
    label: str
    ext: str
    format_spec: str
    extract_args: Tuple[str, ...]
    stored_quality: str


_MP3_320 = AudioFormat(
    key="mp3_320",
    label="MP3 320k",
    ext="mp3",
    format_spec="bestaudio/best",
    extract_args=("--extract-audio", "--audio-format", "mp3", "--audio-quality", "320K"),
    stored_quality="320K",
)

_M4A = AudioFormat(
    key="m4a",
    label="M4A",
    ext="m4a",
    format_spec="bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best",
    extract_args=("--extract-audio", "--audio-format", "m4a", "--audio-quality", "0"),
    stored_quality="0",
)

_OPUS = AudioFormat(
    key="opus",
    label="OPUS",
    ext="opus",
    format_spec="bestaudio[acodec=opus]/bestaudio/best",
    extract_args=("--extract-audio", "--audio-format", "opus"),
    stored_quality="",
)


AUDIO_FORMATS: Dict[str, AudioFormat] = {
    _MP3_320.key: _MP3_320,
    _M4A.key: _M4A,
    _OPUS.key: _OPUS,
}


def get_audio_format(key: Optional[str] = None) -> AudioFormat:
    """Return AudioFormat for given key. If unknown or empty, return default format."""
    if not key:
        return AUDIO_FORMATS[DEFAULT_AUDIO_FORMAT]
    return AUDIO_FORMATS.get(key, AUDIO_FORMATS[DEFAULT_AUDIO_FORMAT])
