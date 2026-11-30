# -*- coding: utf-8 -*-
"""
Lossless MP3 volume adjustment (same principle as MP3Gain).

Only the 8-bit global_gain field of every Layer III granule is changed; one step is about
1.5 dB. The audio is never decoded or re-encoded. The inverse change is stored in an APEv2
tag under MP3GAIN_UNDO, the key MP3Gain itself uses, so either tool can undo the change.

Pure functions on bytes: no file access, no Tk.
"""

from dataclasses import dataclass, field
import math
import re
import struct
from typing import Dict, List, Optional, Tuple

from ytdlp_gui.core.gain_errors import GainError

STEP_DB = 5.0 * math.log10(2.0)

_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_SAMPLE_RATES = {
    3: (44100, 48000, 32000),
    2: (22050, 24000, 16000),
    0: (11025, 12000, 8000),
}

_SYNC_RE = re.compile(rb"\xff[\xe0-\xff]")  # the sync bits of any MPEG audio layer
_MAX_LEADING_JUNK = 64 * 1024
_FRAMES_TO_CONFIRM = 4

_UNDO_KEY = "MP3GAIN_UNDO"
_MINMAX_KEYS = ("MP3GAIN_MINMAX", "MP3GAIN_ALBUM_MINMAX")
_REPLAYGAIN_GAIN_KEYS = ("REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_ALBUM_GAIN")
_REPLAYGAIN_PEAK_KEYS = ("REPLAYGAIN_TRACK_PEAK", "REPLAYGAIN_ALBUM_PEAK")

_APE_TAG_HEADER_FLAG = 1 << 31
_APE_IS_HEADER_FLAG = 1 << 29

MSG_STRUCTURE = "檔案結構異常，無法安全調整"
MSG_TRUNCATED = "檔案結尾不完整，無法安全調整"
MSG_NO_FRAMES = "找不到 MP3 音訊資料"
MSG_TAG = "APE 標籤異常，無法安全調整"
MSG_RANGE = "超出這個檔案可調整的範圍"
MSG_NO_UNDO = "沒有可還原的調整紀錄"
MSG_UNDO_FORMAT = "還原紀錄的格式不支援"


@dataclass(frozen=True)
class _Header:
    size: int
    version: int
    rate_index: int
    channels: int
    has_crc: bool

    @property
    def key(self) -> Tuple[int, int]:
        return (self.version, self.rate_index)


@dataclass
class _ApeItem:
    key: str
    flags: int
    value: bytes

    def text(self) -> Optional[str]:
        if (self.flags >> 1) & 3:
            return None
        try:
            return self.value.decode("utf-8")
        except UnicodeDecodeError:
            return None


@dataclass
class _Layout:
    frames: List[Tuple[int, _Header]] = field(default_factory=list)
    tag_start: int = 0
    tag_end: int = 0
    ape_items: List[_ApeItem] = field(default_factory=list)


@dataclass(frozen=True)
class Mp3Info:
    """min_steps and max_steps bound the exactly reversible changes. undo_steps None = none."""

    min_steps: int
    max_steps: int
    undo_steps: Optional[int]


def _parse_header(data: bytes, pos: int) -> Optional[_Header]:
    if pos + 4 > len(data):
        return None
    b1, b2, b3 = data[pos + 1], data[pos + 2], data[pos + 3]
    if data[pos] != 0xFF or (b1 & 0xE0) != 0xE0:
        return None
    version = (b1 >> 3) & 3
    if version == 1 or ((b1 >> 1) & 3) != 1:  # reserved version, or not Layer III
        return None
    bitrate_index = b2 >> 4
    rate_index = (b2 >> 2) & 3
    if bitrate_index in (0, 15) or rate_index == 3 or (b3 & 3) == 2:
        return None
    bitrate = (_BITRATES_V1 if version == 3 else _BITRATES_V2)[bitrate_index]
    sample_rate = _SAMPLE_RATES[version][rate_index]
    factor = 144000 if version == 3 else 72000
    size = factor * bitrate // sample_rate + ((b2 >> 1) & 1)
    channels = 1 if (b3 >> 6) == 3 else 2
    header = _Header(size, version, rate_index, channels, not (b1 & 1))
    if size < 4 + (2 if header.has_crc else 0) + _side_info_size(header):
        return None
    return header


def _side_info_size(header: _Header) -> int:
    if header.version == 3:
        return 17 if header.channels == 1 else 32
    return 9 if header.channels == 1 else 17


def _build_field_offsets(version: int, channels: int) -> List[Tuple[int, int]]:
    """Bit offsets (part2_3_length, global_gain) inside the side info of one frame."""
    if version == 3:
        base = 9 + (5 if channels == 1 else 3) + 4 * channels
        granules, length = 2, 59
    else:
        base = 8 + (1 if channels == 1 else 2)
        granules, length = 1, 63
    return [
        (base + i * length, base + i * length + 12 + 9)
        for i in range(granules * channels)
    ]


_FIELD_OFFSETS: Dict[Tuple[int, int], List[Tuple[int, int]]] = {
    (v, c): _build_field_offsets(v, c) for v in (0, 2, 3) for c in (1, 2)
}


def _build_crc_table() -> List[int]:
    table = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x8005) if crc & 0x8000 else (crc << 1)
        table.append(crc & 0xFFFF)
    return table


_CRC_TABLE = _build_crc_table()


def _frame_crc(data, pos: int, side_size: int) -> int:
    crc = 0xFFFF
    for b in (data[pos + 2], data[pos + 3]):
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[(crc >> 8) ^ b]
    for b in data[pos + 6 : pos + 6 + side_size]:
        crc = ((crc << 8) & 0xFFFF) ^ _CRC_TABLE[(crc >> 8) ^ b]
    return crc


def _skip_id3v2(data: bytes) -> int:
    pos = 0
    while data[pos : pos + 3] == b"ID3" and pos + 10 <= len(data):
        raw = data[pos + 6 : pos + 10]
        if any(b & 0x80 for b in raw):
            raise GainError(MSG_STRUCTURE)
        size = (raw[0] << 21) | (raw[1] << 14) | (raw[2] << 7) | raw[3]
        pos += 10 + size + (10 if data[pos + 5] & 0x10 else 0)
    return pos


def _parse_ape(data: bytes, end: int) -> Tuple[int, List[_ApeItem]]:
    """Return (start of the APE tag ending at `end`, items). No tag gives (end, [])."""
    if end < 32 or data[end - 32 : end - 24] != b"APETAGEX":
        return end, []
    version, size, count, flags = struct.unpack("<IIII", data[end - 24 : end - 8])
    if version not in (1000, 2000) or flags & _APE_IS_HEADER_FLAG or size < 32 or size > end:
        raise GainError(MSG_TAG)
    pos = end - size
    start = pos
    if flags & _APE_TAG_HEADER_FLAG:
        start -= 32
        if start < 0 or data[start : start + 8] != b"APETAGEX":
            raise GainError(MSG_TAG)
    items: List[_ApeItem] = []
    limit = end - 32
    for _ in range(count):
        if pos + 8 > limit:
            raise GainError(MSG_TAG)
        length, item_flags = struct.unpack("<II", data[pos : pos + 8])
        key_end = data.find(b"\0", pos + 8, limit)
        if key_end < 0 or key_end + 1 + length > limit:
            raise GainError(MSG_TAG)
        try:
            key = data[pos + 8 : key_end].decode("ascii")
        except UnicodeDecodeError:
            raise GainError(MSG_TAG)
        items.append(_ApeItem(key, item_flags, data[key_end + 1 : key_end + 1 + length]))
        pos = key_end + 1 + length
    if pos != limit:
        raise GainError(MSG_TAG)
    return start, items


def _build_ape(items: List[_ApeItem]) -> bytes:
    if not items:
        return b""
    body = b"".join(
        struct.pack("<II", len(i.value), i.flags) + i.key.encode("ascii") + b"\0" + i.value
        for i in items
    )

    def edge(flags: int) -> bytes:
        return b"APETAGEX" + struct.pack("<IIII", 2000, len(body) + 32, len(items), flags) + bytes(8)

    return (
        edge(_APE_TAG_HEADER_FLAG | _APE_IS_HEADER_FLAG)
        + body
        + edge(_APE_TAG_HEADER_FLAG)
    )


def _confirm_sync(data: bytes, pos: int, end: int) -> bool:
    """True when several consistent frames follow each other, or the audio ends exactly."""
    first = _parse_header(data, pos)
    if first is None:
        return False
    for _ in range(_FRAMES_TO_CONFIRM):
        header = _parse_header(data, pos)
        if header is None or header.key != first.key:
            return False
        pos += header.size
        if pos == end:
            return True
        if pos > end:
            return False
    return True


def _find_first_frame(data: bytes, start: int, end: int) -> int:
    pos = start
    while pos < end and data[pos] == 0:  # ID3v2 padding of any length
        pos += 1
    limit = min(end, pos + _MAX_LEADING_JUNK)
    while True:
        pos = data.find(b"\xff", pos, limit)
        if pos < 0:
            raise GainError(MSG_NO_FRAMES)
        if _confirm_sync(data, pos, end):
            _refuse_skipped_audio(data, start, pos)
            return pos
        pos += 1


def _refuse_skipped_audio(data: bytes, start: int, first: int) -> None:
    """Junk before the audio is skipped, but not when frames in it would be played unadjusted."""
    pos = data.find(b"\xff", start, first)
    while pos >= 0:
        header = _parse_header(data, pos)
        if header is not None:
            following = pos + header.size
            if following == first or (following < first and _parse_header(data, following)):
                raise GainError(MSG_STRUCTURE)
        pos = data.find(b"\xff", pos + 1, first)


def _check_trailing(data: bytes, pos: int, end: int) -> None:
    """
    Data after the last frame stays as it is. Refused when a decoder could find audio in it, or
    when it is a tag whose position relative to ID3v1 matters (a new APE tag goes in between).
    """
    rest = data[pos:end]
    if b"APETAGEX" in rest or rest.endswith((b"LYRICS200", b"LYRICSEND")) or rest[-227:-223] == b"TAG+":
        raise GainError(MSG_STRUCTURE)
    # A leftover sync fragment can form a header with the APE tag an adjustment puts behind it.
    # Decoders also play Layer I and II, so any sync pattern is refused, not only Layer III.
    if _SYNC_RE.search(rest):
        raise GainError(MSG_STRUCTURE)


def _parse_layout(data: bytes) -> _Layout:
    """
    Locate every frame. Anything unexpected between or after the frames is refused: guessing
    where audio resumes could change bytes that are not a gain field.
    """
    layout = _Layout()
    layout.tag_end = len(data)
    # The header of an APE tag of exactly 131 bytes ("APETAGEX") looks like ID3v1 ("TAG")
    if data[-128:-125] == b"TAG" and len(data) >= 128 and data[-131:-123] != b"APETAGEX":
        layout.tag_end -= 128
    layout.tag_start, layout.ape_items = _parse_ape(data, layout.tag_end)

    end = layout.tag_start
    pos = _find_first_frame(data, _skip_id3v2(data), end)
    first = _parse_header(data, pos)
    while pos < end:
        header = _parse_header(data, pos)
        if header is None or header.key != first.key:
            _check_trailing(data, pos, end)
            break
        # Decoders play a truncated last frame and would take the new APE tag for its audio data
        if pos + header.size > end:
            raise GainError(MSG_TRUNCATED)
        layout.frames.append((pos, header))
        pos += header.size
    if not layout.frames:
        raise GainError(MSG_NO_FRAMES)
    return layout


def _undo_steps(items: List[_ApeItem]) -> Optional[int]:
    """Steps that restore the original volume. Raises when the record cannot be trusted."""
    for item in items:
        if item.key.upper() != _UNDO_KEY:
            continue
        parts = (item.text() or "").strip("\0 ").split(",")
        try:
            left, right = int(parts[0]), int(parts[1])
            wrapped = parts[2].strip().upper()
        except (IndexError, ValueError):
            raise GainError(MSG_UNDO_FORMAT)
        # Different channel gains and wrapped values are MP3Gain options this module lacks
        if left != right or wrapped != "N":
            raise GainError(MSG_UNDO_FORMAT)
        return left
    return None


def _iter_gains(data, layout: _Layout):
    """Yield (byte index, bit shift, value) of every global_gain that affects sound."""
    for pos, header in layout.frames:
        base = (pos + 4 + (2 if header.has_crc else 0)) * 8
        for length_bit, gain_bit in _FIELD_OFFSETS[(header.version, header.channels)]:
            bit = base + length_bit
            i = bit >> 3
            word = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2]
            if not (word >> (12 - (bit & 7))) & 0xFFF:
                continue  # empty granule (also the Xing/Info header frame)
            bit = base + gain_bit
            i = bit >> 3
            shift = 8 - (bit & 7)
            value = (((data[i] << 8) | data[i + 1]) >> shift) & 0xFF
            if value:
                yield i, shift, value


def inspect(data: bytes) -> Mp3Info:
    """Check that the file can be adjusted and report how far. Raises GainError."""
    layout = _parse_layout(data)
    for pos, header in layout.frames:
        if header.has_crc:
            stored = (data[pos + 4] << 8) | data[pos + 5]
            if stored != _frame_crc(data, pos, _side_info_size(header)):
                raise GainError(MSG_STRUCTURE)
    values = [v for _, _, v in _iter_gains(data, layout)]
    low, high = (min(values), max(values)) if values else (1, 255)
    return Mp3Info(1 - low, 255 - high, _undo_steps(layout.ape_items))


def _shift_audio(data: bytes, layout: _Layout, steps: int) -> bytearray:
    out = bytearray(data)
    for i, shift, value in _iter_gains(data, layout):
        new = value + steps
        if not 1 <= new <= 255:
            raise GainError(MSG_RANGE)
        word = (out[i] << 8) | out[i + 1]
        word = (word & ~(0xFF << shift)) | (new << shift)
        out[i] = word >> 8
        out[i + 1] = word & 0xFF
    for pos, header in layout.frames:
        if header.has_crc:
            crc = _frame_crc(out, pos, _side_info_size(header))
            out[pos + 4] = crc >> 8
            out[pos + 5] = crc & 0xFF
    return out


def _updated_items(items: List[_ApeItem], steps: int, undo_steps: int) -> List[_ApeItem]:
    """Record the undo steps and keep other volume information in the tag consistent."""
    result: List[_ApeItem] = []
    for item in items:
        key = item.key.upper()
        if key == _UNDO_KEY or key in _MINMAX_KEYS:
            continue
        text = item.text()
        try:
            if key in _REPLAYGAIN_GAIN_KEYS and text is not None:
                gain = float(text.strip("\0 ").split()[0]) - steps * STEP_DB
                item = _ApeItem(item.key, item.flags, f"{gain:+.6f} dB".encode("ascii"))
            elif key in _REPLAYGAIN_PEAK_KEYS and text is not None:
                peak = float(text.strip("\0 ")) * 2.0 ** (steps / 4.0)
                item = _ApeItem(item.key, item.flags, f"{peak:.6f}".encode("ascii"))
        except (ValueError, IndexError):
            pass
        result.append(item)
    if undo_steps:
        value = f"{undo_steps:+04d},{undo_steps:+04d},N".encode("ascii")
        result.append(_ApeItem(_UNDO_KEY, 0, value))
    return result


def adjust(data: bytes, steps: int) -> bytes:
    """Return the file with every granule shifted by `steps`. Raises GainError."""
    layout = _parse_layout(data)
    undo_steps = (_undo_steps(layout.ape_items) or 0) - steps
    changed = _shift_audio(data, layout, steps)
    # Prove the change is reversible before anyone writes it to disk
    if _shift_audio(bytes(changed), layout, -steps) != data:
        raise GainError(MSG_STRUCTURE)
    items = _updated_items(layout.ape_items, steps, undo_steps)
    result = bytes(changed[: layout.tag_start]) + _build_ape(items) + bytes(changed[layout.tag_end :])
    # The complete result must still be readable and carry the right undo record
    check = _parse_layout(result)
    if (
        check.frames != layout.frames
        or check.tag_start != layout.tag_start
        or (_undo_steps(check.ape_items) or 0) != undo_steps
    ):
        raise GainError(MSG_STRUCTURE)
    return result


def undo(data: bytes) -> Tuple[bytes, int]:
    """Restore the original volume. Returns (file content, steps applied)."""
    layout = _parse_layout(data)
    steps = _undo_steps(layout.ape_items)
    if not steps:
        raise GainError(MSG_NO_UNDO)
    return adjust(data, steps), steps
