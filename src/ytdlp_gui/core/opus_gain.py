# -*- coding: utf-8 -*-
"""
Lossless Opus volume adjustment.

Changes the output gain field of the OpusHead packet (units of 1/256 dB), which every Opus
decoder has to apply (RFC 7845). The audio packets are never touched. The original value is
kept in the comment header so the change can be undone.

Pure functions on bytes: no file access, no Tk.
"""

from dataclasses import dataclass
import struct
from typing import List, Optional, Tuple
import zlib

from ytdlp_gui.core.gain_errors import GainError

UNITS_PER_DB = 256

_ORIGINAL_KEY = b"EZDL_ORIGINAL_OUTPUT_GAIN"
_R128_KEYS = (b"R128_TRACK_GAIN", b"R128_ALBUM_GAIN")

MSG_STRUCTURE = "檔案結構異常，無法安全調整"
MSG_NOT_OPUS = "找不到 OPUS 音訊資料"
MSG_RANGE = "超出這個檔案可調整的範圍"
MSG_NO_UNDO = "沒有可還原的調整紀錄"
MSG_UNDO_FORMAT = "還原紀錄的格式不支援"

_BIT_REVERSE = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def ogg_crc(page: bytes) -> int:
    """
    Ogg CRC-32 (polynomial 0x04C11DB7, MSB first, no inversion), computed with zlib by
    reversing the bit order of input and output.
    """
    reflected = zlib.crc32(page.translate(_BIT_REVERSE), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return int(f"{reflected:032b}"[::-1], 2)


@dataclass
class _Page:
    flags: int
    granule: int
    sequence: int
    table: bytes
    body: bytes


@dataclass
class _Stream:
    serial: int
    head: bytes
    vendor: bytes
    comments: List[bytes]
    comment_tail: bytes
    header_pages: int
    pages: List[_Page]

    @property
    def gain(self) -> int:
        return struct.unpack("<h", self.head[16:18])[0]


@dataclass(frozen=True)
class OpusInfo:
    """min_units and max_units bound the possible changes. undo_units None = nothing to undo."""

    min_units: int
    max_units: int
    undo_units: Optional[int]


def _read_pages(data: bytes) -> Tuple[int, List[_Page]]:
    pages: List[_Page] = []
    pos, serial = 0, 0
    while pos < len(data):
        if pos + 27 > len(data) or data[pos : pos + 5] != b"OggS\x00":
            raise GainError(MSG_STRUCTURE if pages else MSG_NOT_OPUS)
        flags, granule, page_serial, sequence, crc, count = struct.unpack(
            "<BqIIIB", data[pos + 5 : pos + 27]
        )
        table = data[pos + 27 : pos + 27 + count]
        end = pos + 27 + count + sum(table)
        if len(table) != count or end > len(data):
            raise GainError(MSG_STRUCTURE)
        if not pages:
            serial = page_serial
        # Multiplexed or chained streams are refused
        if page_serial != serial or bool(flags & 2) != (not pages):
            raise GainError(MSG_STRUCTURE)
        raw = data[pos : pos + 22] + bytes(4) + data[pos + 26 : end]
        if ogg_crc(raw) != crc:
            raise GainError(MSG_STRUCTURE)
        pages.append(_Page(flags, granule, sequence, table, data[pos + 27 + count : end]))
        pos = end
    if not pages:
        raise GainError(MSG_NOT_OPUS)
    return serial, pages


def _parse(data: bytes) -> _Stream:
    serial, pages = _read_pages(data)
    head = pages[0].body
    table = pages[0].table
    if len(head) < 19 or head[:8] != b"OpusHead":
        raise GainError(MSG_NOT_OPUS)
    if not table or table[-1] == 255 or sum(1 for x in table if x < 255) != 1:
        raise GainError(MSG_STRUCTURE)

    packet = b""
    used = 1
    while True:
        if used >= len(pages):
            raise GainError(MSG_STRUCTURE)
        page = pages[used]
        ends = [i for i, lace in enumerate(page.table) if lace < 255]
        packet += page.body
        used += 1
        if ends:
            # The comment header must finish its page; audio starts on a fresh one
            if ends != [len(page.table) - 1]:
                raise GainError(MSG_STRUCTURE)
            break

    try:
        if packet[:8] != b"OpusTags":
            raise GainError(MSG_STRUCTURE)
        size = struct.unpack_from("<I", packet, 8)[0]
        pos = 12 + size
        vendor = packet[12:pos]
        count = struct.unpack_from("<I", packet, pos)[0]
        pos += 4
        comments = []
        for _ in range(count):
            size = struct.unpack_from("<I", packet, pos)[0]
            pos += 4
            if pos + size > len(packet):
                raise GainError(MSG_STRUCTURE)
            comments.append(packet[pos : pos + size])
            pos += size
    except struct.error:
        raise GainError(MSG_STRUCTURE)
    return _Stream(serial, head, vendor, comments, packet[pos:], used, pages)


def _split_comment(comment: bytes) -> Tuple[bytes, bytes]:
    key, _, value = comment.partition(b"=")
    return key.upper(), value


def _original_gain(stream: _Stream) -> Optional[int]:
    """Output gain before the first adjustment. Raises when the record cannot be trusted."""
    for comment in stream.comments:
        key, value = _split_comment(comment)
        if key == _ORIGINAL_KEY:
            try:
                original = int(value)
            except ValueError:
                raise GainError(MSG_UNDO_FORMAT)
            if not -32768 <= original <= 32767:
                raise GainError(MSG_UNDO_FORMAT)
            return original
    return None


def _write_page(serial: int, page: _Page, sequence: int) -> bytes:
    raw = (
        b"OggS\x00"
        + struct.pack("<BqIIIB", page.flags, page.granule, serial, sequence, 0, len(page.table))
        + page.table
        + page.body
    )
    return raw[:22] + struct.pack("<I", ogg_crc(raw)) + raw[26:]


def _comment_pages(packet: bytes, layout: List[int]) -> List[_Page]:
    """
    Split the comment packet into pages of the original sizes (`layout`, in segments); the last
    one takes the difference. This keeps undo byte exact for files written by other muxers.
    """
    lacing = b"\xff" * (len(packet) // 255) + bytes([len(packet) % 255])
    pages: List[_Page] = []
    start = 0
    while start < len(lacing):
        number = len(pages)
        size = layout[number] if number < len(layout) - 1 else 255
        table = lacing[start : start + size]
        offset = start * 255
        last = start + size >= len(lacing)
        pages.append(
            _Page(
                flags=1 if start else 0,
                granule=0 if last else -1,
                sequence=0,
                table=table,
                body=packet[offset : offset + sum(table)],
            )
        )
        start += size
    return pages


def inspect(data: bytes) -> OpusInfo:
    """Check that the file can be adjusted and report how far. Raises GainError."""
    stream = _parse(data)
    original = _original_gain(stream)
    undo_units = None if original is None else original - stream.gain
    return OpusInfo(-32768 - stream.gain, 32767 - stream.gain, undo_units)


def adjust(data: bytes, units: int) -> bytes:
    """Return the file with the output gain changed by `units`/256 dB. Raises GainError."""
    stream = _parse(data)
    gain = stream.gain + units
    if not -32768 <= gain <= 32767:
        raise GainError(MSG_RANGE)
    original = _original_gain(stream)
    if original is None:
        original = stream.gain

    comments = []
    for comment in stream.comments:
        key, value = _split_comment(comment)
        if key == _ORIGINAL_KEY:
            continue
        if key in _R128_KEYS:  # relative to the output gain, so it moves the other way
            try:
                moved = max(-32768, min(32767, int(value) - units))
                comment = comment[: len(key)] + b"=" + str(moved).encode("ascii")
            except ValueError:
                pass
        comments.append(comment)
    if gain != original:
        comments.append(_ORIGINAL_KEY + b"=" + str(original).encode("ascii"))

    packet = b"OpusTags" + struct.pack("<I", len(stream.vendor)) + stream.vendor
    packet += struct.pack("<I", len(comments))
    packet += b"".join(struct.pack("<I", len(c)) + c for c in comments)
    packet += stream.comment_tail

    first = stream.pages[0]
    head = stream.head[:16] + struct.pack("<h", gain) + stream.head[18:]
    audio = stream.pages[stream.header_pages :]
    tag_pages = _comment_pages(packet, [len(p.table) for p in stream.pages[1 : stream.header_pages]])
    base = first.sequence
    out = [_write_page(stream.serial, _Page(first.flags, first.granule, 0, first.table, head), base)]
    for number, page in enumerate(tag_pages, start=base + 1):
        out.append(_write_page(stream.serial, page, number & 0xFFFFFFFF))
    # Keep gaps in the original numbering: only shift by the change in header page count
    shift = len(tag_pages) + 1 - stream.header_pages
    for page in audio:
        out.append(_write_page(stream.serial, page, (page.sequence + shift) & 0xFFFFFFFF))
    result = b"".join(out)

    check = _parse(result)
    written = check.pages[check.header_pages :]
    if check.gain != gain or [(p.flags, p.granule, p.table, p.body) for p in audio] != [
        (p.flags, p.granule, p.table, p.body) for p in written
    ]:
        raise GainError(MSG_STRUCTURE)
    return result


def undo(data: bytes) -> Tuple[bytes, int]:
    """Restore the original output gain. Returns (file content, units applied)."""
    units = inspect(data).undo_units
    if not units:
        raise GainError(MSG_NO_UNDO)
    return adjust(data, units), units
