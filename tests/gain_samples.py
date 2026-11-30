# -*- coding: utf-8 -*-
"""
Synthetic MP3 and Ogg Opus files for the volume adjustment tests.
Written independently of the code under test (bit strings, bitwise CRCs) on purpose.
"""

import random
import struct
from typing import List, Optional, Tuple

BITRATE_INDEX = 9  # MPEG1: 128 kbps, MPEG2/2.5: 80 kbps
_SIDE = {(3, 1): 17, (3, 2): 32, (2, 1): 9, (2, 2): 17, (0, 1): 9, (0, 2): 17}
_RATE = {3: 44100, 2: 22050, 0: 11025}


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        for bit in range(7, -1, -1):
            top = (crc >> 15) & 1
            crc = (crc << 1) & 0xFFFF
            if top != ((byte >> bit) & 1):
                crc ^= 0x8005
    return crc


def mp3_frame(
    rng: random.Random,
    version: int = 3,
    channels: int = 2,
    crc: bool = False,
    gains: Optional[List[int]] = None,
    lengths: Optional[List[int]] = None,
) -> bytes:
    """One Layer III frame. gains / lengths give global_gain / part2_3_length per granule-channel."""
    granules = 2 if version == 3 else 1
    count = granules * channels
    gains = gains or [rng.randint(60, 200) for _ in range(count)]
    lengths = lengths or [rng.randint(1, 4095) for _ in range(count)]

    if version == 3:
        head_bits = 9 + (5 if channels == 1 else 3) + 4 * channels
        rest = 59 - 12 - 9 - 8
    else:
        head_bits = 8 + (1 if channels == 1 else 2)
        rest = 63 - 12 - 9 - 8

    def noise(n: int) -> str:
        return "".join(rng.choice("01") for _ in range(n))

    bits = noise(head_bits)
    for i in range(count):
        bits += f"{lengths[i]:012b}" + noise(9) + f"{gains[i]:08b}" + noise(rest)
    side_size = _SIDE[(version, channels)]
    assert len(bits) <= side_size * 8
    bits = bits.ljust(side_size * 8, "0")
    side = int(bits, 2).to_bytes(side_size, "big")

    header = bytes(
        [
            0xFF,
            0xE0 | (version << 3) | (1 << 1) | (0 if crc else 1),
            (BITRATE_INDEX << 4),
            0xC0 if channels == 1 else 0x40,
        ]
    )
    kbps = 128 if version == 3 else 80
    size = (144000 if version == 3 else 72000) * kbps // _RATE[version]
    check = struct.pack(">H", crc16(header[2:4] + side)) if crc else b""
    # 0xFF followed by a sync-like byte inside the payload must not confuse the parser
    payload = bytes(rng.choice((0xFF, 0xFB, 0x90, 0x00, 0x55)) for _ in range(size))
    return (header + check + side + payload)[:size]


def mp3_audio(frames: int = 12, seed: int = 1, **kwargs) -> bytes:
    rng = random.Random(seed)
    return b"".join(mp3_frame(rng, **kwargs) for _ in range(frames))


def id3v2(body: bytes = b"TIT2 pretend tag \xff\xfb\x90\x40", padding: int = 50) -> bytes:
    size = len(body) + padding
    sync = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x04\x00\x00" + sync + body + bytes(padding)


def id3v1() -> bytes:
    return b"TAG" + b"Title".ljust(125, b"\0")


def ape_tag(items: List[Tuple[str, bytes, int]], header: bool = True) -> bytes:
    body = b"".join(
        struct.pack("<II", len(v), flags) + k.encode("ascii") + b"\0" + v for k, v, flags in items
    )

    def edge(flags: int) -> bytes:
        return b"APETAGEX" + struct.pack("<IIII", 2000, len(body) + 32, len(items), flags) + bytes(8)

    has = 0x80000000 if header else 0
    return (edge(has | 0x20000000) if header else b"") + body + edge(has)


def ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


def ogg_page(
    body: bytes, table: bytes, sequence: int, granule: int = 0, flags: int = 0, serial: int = 77
) -> bytes:
    raw = b"OggS\x00" + struct.pack("<BqIIIB", flags, granule, serial, sequence, 0, len(table)) + table + body
    return raw[:22] + struct.pack("<I", ogg_crc(raw)) + raw[26:]


def lacing(size: int) -> bytes:
    return b"\xff" * (size // 255) + bytes([size % 255])


def opus_file(
    gain: int = 0,
    comments: Optional[List[bytes]] = None,
    tail: bytes = b"",
    audio_pages: int = 4,
    serial: int = 77,
    first: int = 0,
    segments: int = 255,
) -> bytes:
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, gain, 0)
    comments = [b"title=Song", b"artist=Somebody"] if comments is None else comments
    tags = b"OpusTags" + struct.pack("<I", 6) + b"vendor" + struct.pack("<I", len(comments))
    tags += b"".join(struct.pack("<I", len(c)) + c for c in comments) + tail

    out = [ogg_page(head, lacing(len(head)), first, flags=2, serial=serial)]
    sequence = first + 1
    table = lacing(len(tags))
    for start in range(0, len(table), segments):
        part = table[start : start + segments]
        body = tags[start * 255 : start * 255 + sum(part)]
        last = start + segments >= len(table)
        out.append(
            ogg_page(body, part, sequence, 0 if last else -1, 1 if start else 0, serial=serial)
        )
        sequence += 1
    rng = random.Random(5)
    for i in range(audio_pages):
        packets = [bytes(rng.randrange(256) for _ in range(rng.randint(20, 400))) for _ in range(3)]
        out.append(
            ogg_page(
                b"".join(packets),
                b"".join(lacing(len(p)) for p in packets),
                sequence,
                960 * 3 * (i + 1),
                4 if i == audio_pages - 1 else 0,
                serial=serial,
            )
        )
        sequence += 1
    return b"".join(out)
