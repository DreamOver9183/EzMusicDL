# -*- coding: utf-8 -*-
"""Lossless Opus adjustment through the OpusHead output gain (M13)."""

import random
import struct

import pytest

import gain_samples
from gain_samples import lacing, ogg_page, opus_file
from ytdlp_gui.core import opus_gain
from ytdlp_gui.core.gain_errors import GainError


def _pages(data: bytes):
    """Independent page reader that also verifies every CRC with the bitwise algorithm."""
    pages, pos = [], 0
    while pos < len(data):
        assert data[pos : pos + 5] == b"OggS\x00"
        flags, granule, serial, seq, crc, count = struct.unpack("<BqIIIB", data[pos + 5 : pos + 27])
        table = data[pos + 27 : pos + 27 + count]
        end = pos + 27 + count + sum(table)
        raw = data[pos : pos + 22] + bytes(4) + data[pos + 26 : end]
        assert gain_samples.ogg_crc(raw) == crc
        pages.append((flags, granule, serial, seq, table, data[pos + 27 + count : end]))
        pos = end
    return pages


def _gain(data: bytes) -> int:
    return struct.unpack("<h", _pages(data)[0][5][16:18])[0]


def test_crc_matches_the_bitwise_algorithm():
    rng = random.Random(1)
    for size in (0, 1, 27, 255, 4096):
        data = bytes(rng.randrange(256) for _ in range(size))
        assert opus_gain.ogg_crc(data) == gain_samples.ogg_crc(data)


@pytest.mark.parametrize("units", [-1541, -1, 1, 700])
def test_only_header_changes(units):
    data = opus_file(gain=100)
    result = opus_gain.adjust(data, units)
    old, new = _pages(data), _pages(result)
    assert _gain(result) == 100 + units
    assert [p[:3] + p[4:] for p in new[2:]] == [p[:3] + p[4:] for p in old[2:]]
    assert [p[3] for p in new] == list(range(len(new)))
    assert new[0][5][:16] == old[0][5][:16] and new[0][5][18:] == old[0][5][18:]
    assert b"title=Song" in new[1][5] and b"artist=Somebody" in new[1][5]


@pytest.mark.parametrize("gain", [0, -300, 250])
def test_undo_restores_every_byte(gain):
    data = opus_file(gain=gain)
    changed = opus_gain.adjust(opus_gain.adjust(data, -1000), 300)
    assert opus_gain.inspect(changed).undo_units == 700
    assert opus_gain.undo(changed) == (data, 700)


def test_returning_to_the_original_gain_leaves_no_record():
    data = opus_file(gain=20)
    assert opus_gain.adjust(opus_gain.adjust(data, -50), 50) == data


# 255 * 255 bytes fill exactly one page; sizes around it cover every lacing edge
@pytest.mark.parametrize("size", [65025 - 40, 65025 - 36] + list(range(65025 - 60, 65025 - 20, 7)) + [200000])
def test_large_comment_header_spans_pages(size):
    data = opus_file(comments=[b"METADATA_BLOCK_PICTURE=" + b"A" * size])
    changed = opus_gain.adjust(data, -256)
    pages = _pages(changed)
    assert [p[3] for p in pages] == list(range(len(pages)))
    packet, used = b"", 1
    while True:
        packet += pages[used][5]
        done = pages[used][4][-1] < 255
        assert pages[used][0] == (1 if used > 1 else 0)
        assert pages[used][1] == (0 if done else -1)
        used += 1
        if done:
            break
    assert b"A" * size in packet
    assert b"EZDL_ORIGINAL_OUTPUT_GAIN=0" in packet
    assert [p[5] for p in pages[used:]] == [p[5] for p in _pages(data)[-4:]]
    assert opus_gain.undo(changed)[0] == data


@pytest.mark.parametrize("extra", list(range(0, 4100, 255)) + [4050, 4060, 4079])
def test_page_layout_of_other_muxers_survives_undo(extra):
    """mutagen (yt-dlp covers) writes 4 KB comment pages."""
    data = opus_file(comments=[b"METADATA_BLOCK_PICTURE=" + b"A" * (12000 + extra)], segments=16)
    changed = opus_gain.adjust(opus_gain.adjust(data, -256), 7)
    _pages(changed)
    assert opus_gain.undo(changed) == (data, 249)


@pytest.mark.parametrize("first", [5, 0xFFFFFFFE])
def test_nonzero_first_page_sequence_stays_continuous(first):
    data = opus_file(audio_pages=2, first=5)
    if first != 5:
        data = opus_file(audio_pages=1, first=first - 2)
        assert [p[3] for p in _pages(data)] == [first - 2, first - 1, first]
    changed = opus_gain.adjust(data, -256)
    assert [p[3] for p in _pages(changed)] == [p[3] for p in _pages(data)]
    assert opus_gain.undo(changed)[0] == data


def test_comment_padding_is_kept():
    data = opus_file(tail=b"\x01binary suppl")
    changed = opus_gain.adjust(data, 10)
    assert _pages(changed)[1][5].endswith(b"\x01binary suppl")
    assert opus_gain.undo(changed)[0] == data


def test_r128_tags_move_against_the_output_gain():
    data = opus_file(comments=[b"R128_TRACK_GAIN=-512", b"r128_album_gain=100", b"R128_TRACK_GAIN=oops"])
    body = _pages(opus_gain.adjust(data, -256))[1][5]
    assert b"R128_TRACK_GAIN=-256" in body
    assert b"r128_album_gain=356" in body
    assert b"R128_TRACK_GAIN=oops" in body


@pytest.mark.parametrize("value", [b"", b"abc", b"99999", b"-40000"])
def test_untrusted_undo_record_refuses_every_change(value):
    data = opus_file(comments=[b"EZDL_ORIGINAL_OUTPUT_GAIN=" + value])
    for call in (opus_gain.inspect, opus_gain.undo, lambda d: opus_gain.adjust(d, 1)):
        with pytest.raises(GainError, match=opus_gain.MSG_UNDO_FORMAT):
            call(data)


def test_undo_without_record():
    with pytest.raises(GainError, match=opus_gain.MSG_NO_UNDO):
        opus_gain.undo(opus_file())


def test_range_limits():
    data = opus_file(gain=32000)
    info = opus_gain.inspect(data)
    assert (info.min_units, info.max_units) == (-64768, 767)
    assert _gain(opus_gain.adjust(data, 767)) == 32767
    with pytest.raises(GainError, match=opus_gain.MSG_RANGE):
        opus_gain.adjust(data, 768)


def test_chained_and_multiplexed_streams_are_refused():
    for other in (opus_file(), opus_file(serial=5)):
        with pytest.raises(GainError, match=opus_gain.MSG_STRUCTURE):
            opus_gain.inspect(opus_file() + other)


def test_page_of_another_stream_without_start_flag_is_refused():
    foreign = ogg_page(b"foreign", lacing(7), 9, 100, 0, serial=5)
    with pytest.raises(GainError, match=opus_gain.MSG_STRUCTURE):
        opus_gain.inspect(opus_file() + foreign)


def test_damaged_page_truncation_and_trailing_junk_are_refused():
    data = opus_file()
    damaged = bytearray(data)
    damaged[-5] ^= 1
    for bad in (bytes(damaged), data[:-3], data + b"junk", data + b"OggS"):
        with pytest.raises(GainError, match=opus_gain.MSG_STRUCTURE):
            opus_gain.adjust(bad, 1)


@pytest.mark.parametrize("data", [b"", b"DUMMY" * 20, b"OggS", opus_file().replace(b"OpusHead", b"OpusHeaX")])
def test_not_opus_is_refused(data):
    with pytest.raises(GainError):
        opus_gain.inspect(data)


def test_vorbis_in_an_opus_file_name_is_refused():
    body = b"\x01vorbis" + bytes(30)
    with pytest.raises(GainError, match=opus_gain.MSG_NOT_OPUS):
        opus_gain.inspect(ogg_page(body, lacing(len(body)), 0, flags=2))


@pytest.mark.parametrize("field", ["vendor", "count", "comment"])
def test_lengths_outside_the_comment_header_are_refused(field):
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0)
    huge = struct.pack("<I", 0x7FFFFFFF)
    tags = {
        "vendor": b"OpusTags" + huge + b"x",
        "count": b"OpusTags" + struct.pack("<I", 1) + b"v" + huge,
        "comment": b"OpusTags" + struct.pack("<I", 1) + b"v" + struct.pack("<I", 1) + huge + b"a=b",
    }[field]
    data = ogg_page(head, lacing(len(head)), 0, flags=2) + ogg_page(tags, lacing(len(tags)), 1)
    with pytest.raises(GainError, match=opus_gain.MSG_STRUCTURE):
        opus_gain.inspect(data)


def test_audio_sharing_the_comment_page_is_refused():
    head = b"OpusHead" + struct.pack("<BBHIhB", 1, 2, 312, 48000, 0, 0)
    tags = b"OpusTags" + struct.pack("<I", 0) + struct.pack("<I", 0)
    audio = b"audio packet"
    data = ogg_page(head, lacing(len(head)), 0, flags=2) + ogg_page(
        tags + audio, lacing(len(tags)) + lacing(len(audio)), 1
    )
    with pytest.raises(GainError, match=opus_gain.MSG_STRUCTURE):
        opus_gain.inspect(data)
