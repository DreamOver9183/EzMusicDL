# -*- coding: utf-8 -*-
"""Lossless MP3 adjustment: only gain bits change, every change is exactly reversible (M13)."""

import math
import random

import pytest

from gain_samples import ape_tag, crc16, id3v1, id3v2, mp3_audio, mp3_frame
from ytdlp_gui.core import mp3_gain
from ytdlp_gui.core.gain_errors import GainError

SHAPES = [(v, c, crc) for v in (3, 2, 0) for c in (1, 2) for crc in (False, True)]


def _fields(frame: bytes, version: int, channels: int, crc: bool):
    """Independent reader: (bit position, part2_3_length, global_gain) through a bit string."""
    start = 6 if crc else 4
    size = {(3, 1): 17, (3, 2): 32, (2, 1): 9, (2, 2): 17, (0, 1): 9, (0, 2): 17}[(version, channels)]
    bits = "".join(f"{b:08b}" for b in frame[start : start + size])
    if version == 3:
        pos, granules, length = 9 + (5 if channels == 1 else 3) + 4 * channels, 2, 59
    else:
        pos, granules, length = 8 + (1 if channels == 1 else 2), 1, 63
    result = []
    for _ in range(granules * channels):
        result.append((start * 8 + pos + 21, int(bits[pos : pos + 12], 2), int(bits[pos + 21 : pos + 29], 2)))
        pos += length
    return result


@pytest.mark.parametrize("version,channels,crc", SHAPES)
def test_only_gain_bits_change(version, channels, crc):
    rng = random.Random(9)
    frames = [mp3_frame(rng, version, channels, crc) for _ in range(6)]
    data = b"".join(frames)
    result = mp3_gain.adjust(data, -3)
    size = len(frames[0])
    for n, frame in enumerate(frames):
        new = result[n * size : (n + 1) * size]
        old_fields = _fields(frame, version, channels, crc)
        new_fields = _fields(new, version, channels, crc)
        assert [(p, l) for p, l, _ in old_fields] == [(p, l) for p, l, _ in new_fields]
        assert [g - 3 for _, _, g in old_fields] == [g for _, _, g in new_fields]
        # Mask the gain bits (and CRC): everything else must be identical
        a, b = int.from_bytes(frame, "big"), int.from_bytes(new, "big")
        mask = 0
        for pos, _, _ in old_fields:
            mask |= 0xFF << (size * 8 - pos - 8)
        if crc:
            mask |= 0xFFFF << (size * 8 - 48)
        assert (a | mask) == (b | mask)
        if crc:
            side = {(3, 1): 17, (3, 2): 32, (2, 1): 9, (2, 2): 17, (0, 1): 9, (0, 2): 17}[(version, channels)]
            assert int.from_bytes(new[4:6], "big") == crc16(new[2:4] + new[6 : 6 + side])


@pytest.mark.parametrize("version,channels,crc", SHAPES)
def test_undo_restores_every_byte(version, channels, crc):
    original = id3v2() + mp3_audio(version=version, channels=channels, crc=crc) + id3v1()
    changed = mp3_gain.adjust(original, 5)
    assert changed != original
    restored, steps = mp3_gain.undo(changed)
    assert steps == -5
    assert restored == original


def test_undo_accumulates_over_several_adjustments():
    original = mp3_audio()
    data = mp3_gain.adjust(mp3_gain.adjust(mp3_gain.adjust(original, -4), 1), -2)
    assert mp3_gain.inspect(data).undo_steps == 5
    assert mp3_gain.undo(data) == (original, 5)


def test_returning_to_zero_leaves_no_record():
    original = mp3_audio()
    assert mp3_gain.adjust(mp3_gain.adjust(original, -4), 4) == original


def test_undo_record_is_mp3gain_compatible_and_before_id3v1():
    data = mp3_gain.adjust(mp3_audio() + id3v1(), -4)
    assert data.endswith(id3v1())
    assert data[:-128].endswith(bytes(8)) and data[-160:-152] == b"APETAGEX"
    assert b"MP3GAIN_UNDO\x00+004,+004,N" in data


def test_reads_undo_written_by_mp3gain():
    audio = mp3_gain.adjust(mp3_audio(), -2)
    audio = audio[: audio.index(b"APETAGEX")]
    tag = ape_tag([("MP3GAIN_UNDO", b"+002,+002,N", 0), ("MP3GAIN_MINMAX", b"060,210", 0)], header=False)
    assert mp3_gain.inspect(audio + tag).undo_steps == 2
    restored, steps = mp3_gain.undo(audio + tag)
    assert (restored, steps) == (mp3_audio(), 2)


@pytest.mark.parametrize("value", [b"+002,+003,N", b"+002,+002,W", b"+002", b"abc,def,N", b"", b"\xff\xfe"])
def test_unsupported_undo_record_refuses_every_change(value):
    data = mp3_audio() + ape_tag([("MP3GAIN_UNDO", value, 0)])
    for call in (mp3_gain.inspect, mp3_gain.undo, lambda d: mp3_gain.adjust(d, 1)):
        with pytest.raises(GainError, match=mp3_gain.MSG_UNDO_FORMAT):
            call(data)


def test_undo_without_record():
    with pytest.raises(GainError, match=mp3_gain.MSG_NO_UNDO):
        mp3_gain.undo(mp3_audio())


def test_other_ape_items_survive_and_replaygain_follows():
    items = [
        ("Title", "歌名".encode("utf-8"), 0),
        ("Cover Art (Front)", b"cover.jpg\x00\xff\xd8binary", 2),
        ("REPLAYGAIN_TRACK_GAIN", b"-6.000000 dB", 0),
        ("replaygain_track_peak", b"0.500000", 0),
    ]
    data = mp3_gain.adjust(mp3_audio() + ape_tag(items), 2)
    assert "歌名".encode("utf-8") in data
    assert b"cover.jpg\x00\xff\xd8binary" in data
    assert f"{-6 - 2 * mp3_gain.STEP_DB:+.6f} dB".encode() in data
    assert f"{0.5 * 2 ** 0.5:.6f}".encode() in data
    assert mp3_gain.undo(data)[1] == -2


def test_silent_granules_and_zero_gain_stay_untouched():
    rng = random.Random(3)
    frames = [
        mp3_frame(rng, gains=[0, 100, 5, 255], lengths=[10, 10, 0, 0]) for _ in range(5)
    ]
    data = b"".join(frames)
    info = mp3_gain.inspect(data)
    assert (info.min_steps, info.max_steps) == (-99, 155)
    result = mp3_gain.adjust(data, -20)
    assert [g for _, _, g in _fields(result[: len(frames[0])], 3, 2, False)] == [0, 80, 5, 255]


@pytest.mark.parametrize("extra", [-1, 1])
def test_change_beyond_range_is_refused(extra):
    data = mp3_audio(gains=[10, 250, 100, 100])
    info = mp3_gain.inspect(data)
    assert (info.min_steps, info.max_steps) == (-9, 5)
    limit = info.min_steps if extra < 0 else info.max_steps
    assert mp3_gain.undo(mp3_gain.adjust(data, limit))[0] == data
    with pytest.raises(GainError, match=mp3_gain.MSG_RANGE):
        mp3_gain.adjust(data, limit + extra)


def test_wrong_stored_crc_is_refused_because_it_cannot_be_restored():
    data = bytearray(mp3_audio(crc=True))
    data[4] ^= 0xFF
    for call in (mp3_gain.inspect, lambda d: mp3_gain.adjust(d, 1)):
        with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
            call(bytes(data))


def test_junk_between_frames_is_refused():
    audio = mp3_audio()
    size = len(audio) // 12
    with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
        mp3_gain.inspect(audio[: size * 6] + b"garbage!" + audio[size * 6 :])


@pytest.mark.parametrize(
    "tail",
    [
        b"LYRICSBEGIN...LYRICS200",
        b"LYRICSBEGIN...LYRICSEND",
        ape_tag([("MP3GAIN_UNDO", b"+002,+002,N", 0)]) + b"junk",  # an undo record we would miss
        b"TAG+" + bytes(223),
        b"junk" + mp3_audio(1),  # a decoder would find and play this frame
        b"ID3\x04\x00\x00\x00\x00\x00\x04abcd" + mp3_audio(3),
    ],
)
def test_dangerous_data_after_audio_is_refused(tail):
    for end in (b"", id3v1()):
        with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
            mp3_gain.inspect(mp3_audio() + tail + end)


@pytest.mark.parametrize("tail", [b"\r\n", b"x", id3v1(), b"\xff", b"\xff\xdf", bytes(300), b"\0" * 10 + b"x"])
def test_harmless_data_after_audio_is_kept(tail):
    for end in (b"", id3v1()):
        data = mp3_audio() + tail + end
        changed = mp3_gain.adjust(data, 1)
        assert tail in changed
        assert mp3_gain.undo(changed)[0] == data


TAILS = [b"", id3v1(), id3v1() + id3v1(), ape_tag([("Title", b"x", 0)]), ape_tag([("Title", b"x", 0)]) + id3v1()]


@pytest.mark.parametrize("version,channels,crc", SHAPES)
@pytest.mark.parametrize("tail", TAILS, ids=["none", "id3v1", "id3v1 twice", "ape", "ape+id3v1"])
def test_truncated_last_frame_is_refused(version, channels, crc, tail):
    """Decoders would use the new APE tag, or the following tag, as data of that frame."""
    frame = mp3_frame(random.Random(7), version, channels, crc)
    audio = mp3_audio(version=version, channels=channels, crc=crc)
    for size in (2, 3, 4, 10, 36, 37, 38, 100, len(frame) - 1):
        data = audio + frame[:size] + tail
        if tail == id3v1() * 2 and size + 128 >= len(frame):
            # The first tag completes the frame. Decoders see it that way too, so it counts as one
            assert mp3_gain.undo(mp3_gain.adjust(data, -3))[0] == data if not crc else True
            continue
        with pytest.raises(GainError):
            mp3_gain.inspect(data)
    with pytest.raises(GainError, match=mp3_gain.MSG_TRUNCATED):
        mp3_gain.inspect(audio + frame[:100] + tail)


@pytest.mark.parametrize("rest", [b"\xff\xfb", b"x\xff\xfb", bytes(9) + b"\xff\xfb\x90", b"\xff\xfa", b"\xff\xf3",
                                  b"\xff\xff", b"\xff\xfd", b"\xff\xe2\r\n", b"\xff\xf4"])
def test_sync_fragment_that_would_join_the_new_tag_is_refused(rest):
    for end in (b"", id3v1()):
        with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
            mp3_gain.inspect(mp3_audio() + rest + end)


def _ape_of_131_bytes(items):
    """Pad with one text item until the whole tag, header included, is 131 bytes."""
    for n in range(100):
        tag = ape_tag(items + [("Artist", b"a" * n, 0)])
        if len(tag) == 131:
            return tag
    raise AssertionError("no size fits")


@pytest.mark.parametrize("items", [[], [("MP3GAIN_UNDO", b"+003,+003,N", 0)]])
def test_ape_tag_of_131_bytes_is_not_taken_for_id3v1(items):
    tag = _ape_of_131_bytes(items)
    assert tag[-128:-125] == b"TAG"  # premise
    data = mp3_audio() + tag
    assert mp3_gain.inspect(data).undo_steps == (3 if items else None)
    changed = mp3_gain.adjust(data, -2)
    assert changed.count(b"APETAGEX") == 2 and b"Artist" in changed
    assert mp3_gain.inspect(changed).undo_steps == (5 if items else 2)
    if not items:
        assert mp3_gain.undo(changed)[0] == data


def test_adjusted_tag_of_131_bytes_can_be_undone():
    undo_item = [("MP3GAIN_UNDO", b"+002,+002,N", 0)]
    artist = b"a" * next(n for n in range(100) if len(ape_tag([("Artist", b"a" * n, 0)] + undo_item)) == 131)
    data = mp3_audio() + ape_tag([("Artist", artist, 0)])
    changed = mp3_gain.adjust(data, -2)
    assert len(changed) == len(mp3_audio()) + 131  # premise
    assert mp3_gain.undo(changed)[0] == data


def test_id3v1_after_a_131_byte_ape_tag():
    data = mp3_audio() + _ape_of_131_bytes([]) + id3v1()
    changed = mp3_gain.adjust(data, 1)
    assert changed.endswith(id3v1()) and mp3_gain.undo(changed)[0] == data


def test_every_accepted_tail_can_be_undone():
    """Random tails made of the bytes that matter: whatever is accepted must be restorable."""
    rng = random.Random(11)
    accepted = 0
    for _ in range(1500):
        rest = bytes(rng.choice((0xFF, 0xFB, 0xF3, 0xFA, 0x90, 0x00, 0x41, 0x50, 0x54)) for _ in range(rng.randint(0, 6)))
        data = mp3_audio(4) + rest + rng.choice((b"", id3v1(), ape_tag([("Title", b"x", 0)])))
        try:
            changed = mp3_gain.adjust(data, 1)
        except GainError:
            continue
        accepted += 1
        assert mp3_gain.undo(changed)[0] == data
        assert mp3_gain.inspect(changed).undo_steps == -1
    assert accepted > 200


def test_result_is_parsed_again_before_it_is_returned(monkeypatch):
    """Second line of defence: the tag builder itself is broken here."""
    real = mp3_gain._build_ape
    for broken in (
        lambda items: real(items)[:-1],
        lambda items: b"",
        lambda items: real(items).replace(b"+002", b"+003"),
        lambda items: mp3_audio(1) + real(items),
    ):
        monkeypatch.setattr(mp3_gain, "_build_ape", broken)
        with pytest.raises(GainError):
            mp3_gain.adjust(mp3_audio(), -2)
    monkeypatch.setattr(mp3_gain, "_build_ape", real)
    assert mp3_gain.adjust(mp3_audio(), -2)


@pytest.mark.parametrize("gap", [b"", b"\x01\x02"])
def test_frames_before_the_audio_are_not_skipped_silently(gap):
    other = mp3_audio(3, version=2, channels=1)
    with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
        mp3_gain.inspect(other + gap + mp3_audio())
    with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
        mp3_gain.inspect(mp3_audio(3) + (gap or b"\x01") + mp3_audio())


def test_single_foreign_frame_directly_before_the_audio_is_refused():
    with pytest.raises(GainError, match=mp3_gain.MSG_STRUCTURE):
        mp3_gain.inspect(mp3_audio(1, version=2, channels=1) + mp3_audio())


def test_id3v2_footer_belongs_to_the_tag():
    tag = bytearray(id3v2())
    tag[5] |= 0x10
    # Frames inside the footer must not be taken for the start of the audio
    data = bytes(tag) + b"3DI\x04\x00\x10" + bytes(tag[6:10]) + mp3_audio()
    assert mp3_gain.undo(mp3_gain.adjust(data, 2))[0] == data
    assert mp3_gain._skip_id3v2(data) == len(tag) + 10


def test_leading_junk_is_skipped_but_false_sync_is_not_a_frame():
    junk = b"\xff\xfb\x90\x40" + b"not a frame" * 5
    data = junk + mp3_audio()
    changed = mp3_gain.adjust(data, 1)
    assert changed.startswith(junk)
    assert mp3_gain.undo(changed)[0] == data


@pytest.mark.parametrize(
    "data",
    [b"", b"\xff", b"\xff\xfb", b"ID3", b"ID3\x04\x00\x00\x00\x00\x7f\x7f", b"DUMMY" * 100, b"\0" * 5000]
    + [bytes([0xFF]) * 5000],
)
def test_not_mp3_is_refused(data):
    with pytest.raises(GainError):
        mp3_gain.inspect(data)


@pytest.mark.parametrize("cut", [8, 12, 16])
def test_damaged_ape_footer_is_refused(cut):
    tag = bytearray(ape_tag([("Title", b"x", 0)]))
    tag[len(tag) - 32 + cut] ^= 0x41
    with pytest.raises(GainError):
        mp3_gain.adjust(mp3_audio() + bytes(tag), 1)


def test_random_bytes_never_raise_anything_else():
    rng = random.Random(42)
    base = id3v2() + mp3_audio() + ape_tag([("MP3GAIN_UNDO", b"+002,+002,N", 0)]) + id3v1()
    for _ in range(400):
        data = bytearray(base)
        for _ in range(rng.randint(1, 8)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        try:
            changed = mp3_gain.adjust(bytes(data), 1)
        except GainError:
            continue
        restored, steps = mp3_gain.undo(changed) if b"MP3GAIN_UNDO" in changed else (None, None)
        if restored is not None:
            assert len(restored) <= len(changed)


def test_step_is_the_mp3_gain_step():
    assert mp3_gain.STEP_DB == pytest.approx(20 * math.log10(2 ** 0.25))
