# -*- coding: utf-8 -*-
"""
Real yt-dlp and FFmpeg from <repo>/bin, no internet: media, cover and page information come from a local
server. Text typed by the user must arrive in the tags exactly, without touching audio or cover (M25).
"""

import http.server
import json
import subprocess
import threading
from pathlib import Path

import pytest

from ytdlp_gui.core.audio_formats import AUDIO_FORMATS, COVER_ARGS
from ytdlp_gui.core.ytdlp_wrapper import metadata_args

pytestmark = pytest.mark.network

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TEXTS = [
    ("夜曲", "周杰倫"),
    ("quotes \" and ' here", "A & B / C"),
    ("100% %(title)s %%s", "%d: colon"),
    ("back\\slash \\: \\1 end\\", "a=b=c=:=x"),
    ("title", "artist"),
    ("emoji \U0001F3B5 RTL שלום", "日本語 — ñ"),
    ("\U0001F468\u200d\U0001F469\u200d\U0001F467 a\u200cb", "A\u00adB"),
    ("(?P<x>.*) [a-z]+ $^", "{braces} |pipe| ~ ; &&"),
    (":starts", "ends:"),
    ("很長" * 100, "x" * 200),
    ("--exec echo", "-o x"),
]


@pytest.fixture(scope="module")
def engines():
    folder = Path(__file__).resolve().parent.parent / "bin"
    found = {n: folder / f"{n}.exe" for n in ("yt-dlp", "ffmpeg", "ffprobe")}
    assert all(p.exists() for p in found.values()), "needs the engines in <repo>/bin"
    return found


def run(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, creationflags=NO_WINDOW, timeout=120)


@pytest.fixture(scope="module")
def site(tmp_path_factory, engines):
    folder = tmp_path_factory.mktemp("site")
    source = "anoisesrc=d=4:c=pink:r=48000:a=0.3"
    run(engines["ffmpeg"], "-v", "error", "-f", "lavfi", "-i", source, "-ac", "2", "-c:a", "libopus", folder / "a.webm")
    run(engines["ffmpeg"], "-v", "error", "-f", "lavfi", "-i", source, "-ac", "2", "-c:a", "aac", folder / "a.m4a")
    run(engines["ffmpeg"], "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:d=0.1", "-frames:v", "1", folder / "t.jpg")

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(folder), **kwargs)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    info = {
        "id": "abcdefghijk", "title": "Original title", "uploader": "Some Channel", "extractor": "youtube",
        "extractor_key": "Youtube", "webpage_url": "https://www.youtube.com/watch?v=abcdefghijk", "duration": 4,
        "ext": "webm", "thumbnail": f"{base}/t.jpg", "thumbnails": [{"url": f"{base}/t.jpg", "id": "0"}],
        "formats": [
            {"format_id": "251", "url": f"{base}/a.webm", "ext": "webm", "acodec": "opus", "vcodec": "none", "protocol": "http"},
            {"format_id": "140", "url": f"{base}/a.m4a", "ext": "m4a", "acodec": "mp4a.40.2", "vcodec": "none", "protocol": "http"},
        ],
    }
    (folder / "info.json").write_text(json.dumps(info), encoding="utf-8")
    yield folder
    server.shutdown()
    server.server_close()


def download(engines, site, out, fmt, extra):
    out.mkdir()
    result = run(
        engines["yt-dlp"], "--ignore-config", "--load-info-json", site / "info.json", "-o", "%(title)s.%(ext)s",
        "-f", fmt.format_spec, "--ffmpeg-location", engines["ffmpeg"].parent, "--paths", f"home:{out}", "--no-playlist",
        *fmt.extract_args, *COVER_ARGS, *extra, "--add-metadata", "--windows-filenames",
    )
    files = [p for p in out.iterdir() if p.suffix == f".{fmt.ext}"]
    assert len(files) == 1, result.stderr.decode("utf-8", "replace")[-500:]
    probe = json.loads(run(engines["ffprobe"], "-v", "error", "-show_format", "-show_streams", "-of", "json", files[0]).stdout)
    tags = {k.lower(): v for k, v in probe["format"].get("tags", {}).items()}
    for stream in probe["streams"]:
        for key, value in stream.get("tags", {}).items():
            tags.setdefault(key.lower(), value)
    covers = sum(1 for s in probe["streams"] if s["codec_type"] == "video")
    audio = run(engines["ffmpeg"], "-v", "error", "-i", files[0], "-map", "0:a", "-c", "copy", "-f", "md5", "-").stdout
    assert audio.startswith(b"MD5=")
    return files[0].name, tags, covers, audio


@pytest.mark.parametrize("key", list(AUDIO_FORMATS))
def test_text_of_the_user_is_written_exactly(engines, site, tmp_path, key):
    fmt = AUDIO_FORMATS[key]
    name, tags, covers, audio = download(engines, site, tmp_path / "reference", fmt, [])
    assert tags["title"] == "Original title" and tags["artist"] == "Some Channel" and covers == 1
    for number, (title, artist) in enumerate(TEXTS):
        extra = metadata_args(title=title, artist=artist, track="7")
        result = download(engines, site, tmp_path / str(number), fmt, extra)
        assert result[0] == name, "the file is renamed later, not by yt-dlp"
        assert (result[1]["title"], result[1]["artist"]) == (title, artist)
        assert result[1].get("track") == "7" or key == "m4a" and result[1].get("track", "").startswith("7")
        assert result[2:] == (covers, audio), "audio or cover changed"
    # Only the artist: the title stays
    _, tags, _, _ = download(engines, site, tmp_path / "artist", fmt, metadata_args(title="", artist="X"))
    assert (tags["title"], tags["artist"]) == ("Original title", "X")
