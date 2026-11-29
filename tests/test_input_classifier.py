# -*- coding: utf-8 -*-
"""
Tests for input_classifier module: URL classification and batch filtering.
Offline pure functions test - no I/O, no network.
"""

from ytdlp_gui.core.input_classifier import (
    ClassifiedInput,
    BatchFilterResult,
    classify_youtube_input,
    filter_batch_input,
)


def test_classify_empty():
    assert classify_youtube_input("").kind == "empty"
    assert classify_youtube_input("   \t\n  ").kind == "empty"
    assert classify_youtube_input(None).kind == "empty"


def test_classify_keyword():
    res = classify_youtube_input("Jay Chou 稻香")
    assert res.kind == "keyword"
    assert res.query == "Jay Chou 稻香"

    res_ws = classify_youtube_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ with extra words")
    assert res_ws.kind == "keyword"
    assert res_ws.query == "https://www.youtube.com/watch?v=dQw4w9WgXcQ with extra words"

    # Domain without slash is treated as keyword, not URL
    res_domain_only = classify_youtube_input("youtube.com")
    assert res_domain_only.kind == "keyword"


def test_classify_missing_scheme():
    # youtu.be/<id>
    r1 = classify_youtube_input("youtu.be/dQw4w9WgXcQ")
    assert r1.kind == "single_url"
    assert r1.url == "https://youtu.be/dQw4w9WgXcQ"
    assert r1.video_id == "dQw4w9WgXcQ"

    # youtube.com/watch?v=...
    r2 = classify_youtube_input("youtube.com/watch?v=dQw4w9WgXcQ")
    assert r2.kind == "single_url"
    assert r2.url == "https://youtube.com/watch?v=dQw4w9WgXcQ"
    assert r2.video_id == "dQw4w9WgXcQ"

    # www.youtube.com/watch?v=...
    r3 = classify_youtube_input("www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert r3.kind == "single_url"
    assert r3.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert r3.video_id == "dQw4w9WgXcQ"

    # m.youtube.com/watch?v=...
    r4 = classify_youtube_input("m.youtube.com/watch?v=dQw4w9WgXcQ")
    assert r4.kind == "single_url"
    assert r4.url == "https://m.youtube.com/watch?v=dQw4w9WgXcQ"
    assert r4.video_id == "dQw4w9WgXcQ"

    # music.youtube.com/watch?v=...
    r5 = classify_youtube_input("music.youtube.com/watch?v=dQw4w9WgXcQ")
    assert r5.kind == "single_url"
    assert r5.url == "https://music.youtube.com/watch?v=dQw4w9WgXcQ"
    assert r5.video_id == "dQw4w9WgXcQ"


def test_classify_video_id_variants():
    # shorts
    r_shorts = classify_youtube_input("https://www.youtube.com/shorts/dQw4w9WgXcQ")
    assert r_shorts.kind == "single_url"
    assert r_shorts.video_id == "dQw4w9WgXcQ"

    # live
    r_live = classify_youtube_input("https://www.youtube.com/live/dQw4w9WgXcQ")
    assert r_live.kind == "single_url"
    assert r_live.video_id == "dQw4w9WgXcQ"

    # embed
    r_embed = classify_youtube_input("https://www.youtube.com/embed/dQw4w9WgXcQ")
    assert r_embed.kind == "single_url"
    assert r_embed.video_id == "dQw4w9WgXcQ"

    # embed videoseries is NOT video_id
    r_series = classify_youtube_input("https://www.youtube.com/embed/videoseries?list=PL1234567890")
    assert r_series.kind == "playlist_url"
    assert r_series.video_id == ""
    assert r_series.list_id == "PL1234567890"


def test_classify_radio_url():
    # watch?v=...&list=RD...
    r = classify_youtube_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ")
    assert r.kind == "radio_url"
    assert r.video_id == "dQw4w9WgXcQ"
    assert r.list_id == "RDdQw4w9WgXcQ"
    assert r.single_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert r.url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ"

    # youtu.be/<id>?list=RD...
    r2 = classify_youtube_input("https://youtu.be/dQw4w9WgXcQ?list=RDMM")
    assert r2.kind == "radio_url"
    assert r2.video_id == "dQw4w9WgXcQ"
    assert r2.list_id == "RDMM"
    assert r2.single_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_classify_playlist_url():
    # playlist?list=PL...
    r1 = classify_youtube_input("https://www.youtube.com/playlist?list=PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl")
    assert r1.kind == "playlist_url"
    assert r1.video_id == ""
    assert r1.list_id == "PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl"

    # watch?v=...&list=PL... (PL playlist, not RD radio)
    r2 = classify_youtube_input("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl")
    assert r2.kind == "playlist_url"
    assert r2.video_id == "dQw4w9WgXcQ"
    assert r2.list_id == "PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl"

    # youtu.be/<id>?list=PL...
    r3 = classify_youtube_input("youtu.be/dQw4w9WgXcQ?list=PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl")
    assert r3.kind == "playlist_url"
    assert r3.video_id == "dQw4w9WgXcQ"
    assert r3.list_id == "PLrEnWoR732-DN6gk744rkJcr0GPyW_mfl"

    # playlist?list=RD... (no video ID, so playlist_url, not radio_url)
    r4 = classify_youtube_input("https://www.youtube.com/playlist?list=RDCLAK5uy_kset8DisdE7LSD4TNJEVvrKfrevGbpask")
    assert r4.kind == "playlist_url"
    assert r4.video_id == ""
    assert r4.list_id.startswith("RD")

    # watch?v=&list=PL... (empty v)
    r5 = classify_youtube_input("https://www.youtube.com/watch?v=&list=PL123456789")
    assert r5.kind == "playlist_url"
    assert r5.video_id == ""
    assert r5.list_id == "PL123456789"

    # watch?v=&list=RD... (empty v, so no video ID -> playlist_url)
    r6 = classify_youtube_input("https://www.youtube.com/watch?v=&list=RD123456789")
    assert r6.kind == "playlist_url"
    assert r6.video_id == ""
    assert r6.list_id == "RD123456789"


def test_classify_fake_domains_and_non_youtube():
    # Phishing / fake domains
    r_evil1 = classify_youtube_input("https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ")
    assert r_evil1.kind == "single_url"
    assert r_evil1.video_id == ""

    r_evil2 = classify_youtube_input("https://notyoutube.com/watch?v=dQw4w9WgXcQ")
    assert r_evil2.kind == "single_url"
    assert r_evil2.video_id == ""

    # Non-YouTube URL
    r_other = classify_youtube_input("https://example.com/audio.mp3")
    assert r_other.kind == "single_url"
    assert r_other.video_id == ""
    assert r_other.url == "https://example.com/audio.mp3"


def test_batch_filter_counts_and_separation():
    batch_text = (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"  # valid 1
        "https://youtu.be/oHg5SJYRHA0\n"                  # valid 2
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"  # duplicate of 1
        "https://youtu.be/dQw4w9WgXcQ?feature=share\n"   # duplicate of 1
        "not a url at all\n"                              # not_url
        "https://example.com/music/track1\n"             # non_youtube
        "https://www.youtube.com/playlist?list=PL123\n"  # playlist_only
        "https://www.youtube.com/@ArtistChannel\n"        # no_video
        "https://www.youtube.com/watch?v=invalid_id\n"    # no_video (id not 11 chars)
    )
    res = filter_batch_input(batch_text)
    assert res.urls == [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=oHg5SJYRHA0",
    ]
    assert res.duplicate_count == 2
    assert res.not_url_count == 1
    assert res.non_youtube_count == 1
    assert res.playlist_only_count == 1
    assert res.no_video_count == 2
    assert res.over_limit_count == 0
    assert res.invalid_count == 1 + 1 + 1 + 2


def test_batch_filter_crlf_and_empty_lines():
    text_crlf = (
        "   \r\n"
        "https://www.youtube.com/watch?v=11111111111\r\n"
        "\r\n"
        "   \t  \r\n"
        "https://www.youtube.com/watch?v=22222222222\r\n"
        "\r\n"
    )
    res = filter_batch_input(text_crlf)
    assert len(res.urls) == 2
    assert res.not_url_count == 0
    assert res.duplicate_count == 0


def test_batch_filter_missing_scheme():
    text = (
        "youtu.be/11111111111\n"
        "www.youtube.com/watch?v=22222222222\n"
        "music.youtube.com/watch?v=33333333333\n"
    )
    res = filter_batch_input(text)
    assert res.urls == [
        "https://www.youtube.com/watch?v=11111111111",
        "https://www.youtube.com/watch?v=22222222222",
        "https://www.youtube.com/watch?v=33333333333",
    ]
    assert res.invalid_count == 0


def test_batch_filter_deduplication_different_url_formats():
    vid = "dQw4w9WgXcQ"
    text = (
        f"https://www.youtube.com/watch?v={vid}\n"
        f"https://youtu.be/{vid}\n"
        f"https://m.youtube.com/watch?v={vid}\n"
        f"https://www.youtube.com/shorts/{vid}\n"
        f"https://www.youtube.com/embed/{vid}\n"
        f"https://www.youtube.com/watch?v={vid}&list=RD{vid}\n"
    )
    res = filter_batch_input(text)
    assert len(res.urls) == 1
    assert res.urls[0] == f"https://www.youtube.com/watch?v={vid}"
    assert res.duplicate_count == 5


def test_batch_filter_limit_and_over_limit():
    lines = [f"https://www.youtube.com/watch?v={i:011d}" for i in range(55)]
    text = "\n".join(lines)
    res = filter_batch_input(text, limit=50)
    assert len(res.urls) == 50
    assert res.over_limit_count == 5
    assert res.duplicate_count == 0
    assert res.invalid_count == 0


def test_batch_filter_channels_and_handles_excluded():
    text = (
        "https://www.youtube.com/@Adele\n"
        "https://www.youtube.com/channel/UC-9-kyTW8ZkZNDHQJ6FgpwQ\n"
        "https://www.youtube.com/c/TaylorSwift\n"
        "https://www.youtube.com/user/maroon5\n"
        "https://www.youtube.com/\n"
        "https://www.youtube.com/results?search_query=hello\n"
    )
    res = filter_batch_input(text)
    assert len(res.urls) == 0
    assert res.no_video_count == 6
    assert res.playlist_only_count == 0
    assert res.invalid_count == 6
