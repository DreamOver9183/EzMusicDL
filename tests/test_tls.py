# -*- coding: utf-8 -*-
"""Certificates are always verified; a rejected certificate is retried once with the Windows store (M14)."""

import subprocess
import sys
import threading
import time

import pytest

from ytdlp_gui.core import process_tracker, ytdlp_wrapper
from ytdlp_gui.utils.error_translations import analyze_error

CERT_ERROR = (
    "ERROR: [youtube] abc: Unable to download robots page: [SSL: CERTIFICATE_VERIFY_FAILED] "
    "certificate verify failed: unable to get local issuer certificate (_ssl.c:1085) (caused by "
    "CertificateVerifyError(...)); please report this issue on https://github.com/yt-dlp/yt-dlp/issues "
    "Confirm you are on the latest version using yt-dlp -U"
)

FAKE = r"""
import json, sys
mode = sys.argv[1]
args = sys.argv[2:]
system = "no-certifi" in args
if mode == "ok" or (mode == "system_ok" and system):
    if "--print-to-file" not in args:
        print(json.dumps({"_type": "playlist", "title": "t", "entries": [
            {"id": "abcdefghijk", "title": "song", "url": "https://www.youtube.com/watch?v=abcdefghijk"}]}))
    sys.exit(0)
if mode == "other" or (mode == "other_after_system" and system):
    sys.stderr.write("ERROR: HTTP Error 429: Too Many Requests\n")
else:
    sys.stderr.write(CERT + "\n")
sys.exit(1)
""".replace("CERT + ", repr(CERT_ERROR) + " + ")


@pytest.fixture
def fake_ytdlp(tmp_path, monkeypatch, original_wrapper_functions):
    script, calls = tmp_path / "fake.py", []
    script.write_text(FAKE, encoding="utf-8")
    state = {"mode": "ok"}
    real_spawn = process_tracker.tracker.spawn

    def spawn(cmd, **kwargs):
        # Recorded here: several processes appending to one file overwrite each other on Windows
        proc = real_spawn([sys.executable, "-I", str(script), state["mode"], *cmd[1:]], **kwargs)
        calls.append(list(cmd[1:]))
        return proc

    monkeypatch.setattr(process_tracker.tracker, "spawn", spawn)
    monkeypatch.setattr(ytdlp_wrapper, "_prefer_system_store", False)
    for name in ("search_youtube", "extract_info", "extract_playlist_entries", "download"):
        monkeypatch.setattr(ytdlp_wrapper, name, getattr(original_wrapper_functions, name))

    state["calls"] = lambda: list(calls)
    return state


URL = "https://www.youtube.com/watch?v=abcdefghijk"
CALLS = {
    "search": lambda: bool(ytdlp_wrapper.search_youtube("song")),
    "info": lambda: bool(ytdlp_wrapper.extract_info(URL)),
    "playlist": lambda: not ytdlp_wrapper.extract_playlist_entries(URL).error,
    "download": lambda: ytdlp_wrapper.download(URL, "%(title)s.%(ext)s", "bestaudio") == 0,
}


@pytest.mark.parametrize("name", CALLS)
def test_verification_is_never_turned_off(fake_ytdlp, name):
    assert CALLS[name]()
    [args] = fake_ytdlp["calls"]()
    assert "no-certifi" not in args and not [a for a in args if "check-certificate" in a]


@pytest.mark.parametrize("name", CALLS)
def test_rejected_certificate_is_retried_once_with_the_system_store(fake_ytdlp, name):
    fake_ytdlp["mode"] = "system_ok"
    assert CALLS[name]()
    first, second = fake_ytdlp["calls"]()
    assert "no-certifi" not in first
    assert second[second.index("--compat-options") + 1] == "no-certifi"
    # Later calls start with the store that works instead of failing first every time
    assert CALLS[name]()
    assert len(fake_ytdlp["calls"]()) == 3 and "no-certifi" in fake_ytdlp["calls"]()[2]


@pytest.mark.parametrize("name", CALLS)
def test_both_stores_reject(fake_ytdlp, name):
    fake_ytdlp["mode"] = "cert"
    assert not CALLS[name]()
    assert len(fake_ytdlp["calls"]()) == 2
    assert analyze_error(ytdlp_wrapper.get_last_error()).code == "NET_SSL"
    assert ytdlp_wrapper._prefer_system_store is False
    assert ytdlp_wrapper._tls_args() == []


def test_other_errors_are_not_retried(fake_ytdlp):
    fake_ytdlp["mode"] = "other"
    assert not CALLS["search"]()
    assert len(fake_ytdlp["calls"]()) == 1


def test_store_is_not_remembered_after_an_unrelated_failure(fake_ytdlp):
    fake_ytdlp["mode"] = "other_after_system"
    assert not CALLS["search"]()
    assert len(fake_ytdlp["calls"]()) == 2
    assert ytdlp_wrapper._prefer_system_store is False


@pytest.mark.parametrize("mode, stages", [("system_ok", ["completed"]), ("cert", ["failed"])])
def test_download_reports_only_the_final_result(fake_ytdlp, mode, stages):
    fake_ytdlp["mode"] = mode
    seen = []
    ytdlp_wrapper.download(URL, "o", "bestaudio", progress_callback=lambda p: seen.append(p["stage"]))
    assert seen == stages


def test_cancelled_download_is_not_retried(fake_ytdlp, monkeypatch):
    fake_ytdlp["mode"] = "cert"
    event = threading.Event()
    original = ytdlp_wrapper._extract_primary_error

    def cancel_while_failing(lines, fallback=""):
        event.set()
        return original(lines, fallback=fallback)

    monkeypatch.setattr(ytdlp_wrapper, "_extract_primary_error", cancel_while_failing)
    assert ytdlp_wrapper.download(URL, "o", "bestaudio", cancel_event=event) != 0
    # process_tracker refuses to start anything for a cancelled task
    assert event.is_set() and len(fake_ytdlp["calls"]()) == 1
    assert ytdlp_wrapper._prefer_system_store is False, "a cancelled retry proves nothing"


def test_system_store_of_one_thread_does_not_affect_another():
    seen = []
    ytdlp_wrapper._tls_attempt.system_store = True
    try:
        assert ytdlp_wrapper._prefer_system_store is False
        thread = threading.Thread(target=lambda: seen.append(ytdlp_wrapper._tls_args()))
        thread.start()
        thread.join(5)
        assert seen == [[]] and ytdlp_wrapper._tls_args()
    finally:
        ytdlp_wrapper._tls_attempt.system_store = None


def test_call_that_began_before_another_one_found_the_store_is_still_retried(fake_ytdlp, monkeypatch):
    fake_ytdlp["mode"] = "system_ok"
    original = ytdlp_wrapper._extract_primary_error

    def other_thread_succeeds_meanwhile(lines, fallback=""):
        ytdlp_wrapper._prefer_system_store = True
        return original(lines, fallback=fallback)

    monkeypatch.setattr(ytdlp_wrapper, "_extract_primary_error", other_thread_succeeds_meanwhile)
    seen = []
    code = ytdlp_wrapper.download(URL, "o", "bestaudio", progress_callback=lambda p: seen.append(p["stage"]))
    assert code == 0 and seen == ["completed"]
    assert len(fake_ytdlp["calls"]()) == 2


def test_concurrent_downloads_are_all_retried(fake_ytdlp):
    fake_ytdlp["mode"] = "system_ok"
    codes = []
    threads = [
        threading.Thread(target=lambda: codes.append(ytdlp_wrapper.download(URL, "o", "bestaudio"))) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert codes == [0, 0, 0, 0]


def _manager_with_every_browser(monkeypatch):
    from ytdlp_gui.core.cookie_manager import CookieManager
    from ytdlp_gui.core.download_manager import DownloadManager
    from ytdlp_gui.core.settings_manager import SettingsManager

    monkeypatch.setattr(
        CookieManager, "get_cookie_options", lambda self, url=None, browser=None: {"cookiesfrombrowser": (browser,)}
    )
    return DownloadManager(SettingsManager())


def test_untrusted_connection_does_not_read_browser_cookies(fake_ytdlp, monkeypatch):
    fake_ytdlp["mode"] = "cert"
    manager = _manager_with_every_browser(monkeypatch)
    # First the lookup of a waiting item, then the download
    manager.engine_gate = lambda: False
    [item_id] = manager.add_batch_downloads([URL])
    item = manager.get_download_item(item_id)
    try:
        end = time.monotonic() + 30
        while time.monotonic() < end and len(fake_ytdlp["calls"]()) < 2:
            time.sleep(0.05)
        time.sleep(0.3)
        assert len(fake_ytdlp["calls"]()) == 2
        manager.engine_gate = lambda: True
        manager.on_engine_changed()
        end = time.monotonic() + 30
        while time.monotonic() < end and (item_id in manager.active_downloads or len(fake_ytdlp["calls"]()) < 4):
            time.sleep(0.05)
        time.sleep(0.5)
        calls = fake_ytdlp["calls"]()
        # Information and download, each with both certificate sources
        assert len(calls) == 4 and not [c for c in calls if "--cookies-from-browser" in c]
        assert item.error_code == "NET_SSL"
        # The older synchronous path has its own loop over the browsers
        manager._get_video_info(item)
        calls = fake_ytdlp["calls"]()
        assert len(calls) == 6 and not [c for c in calls if "--cookies-from-browser" in c]
    finally:
        manager.stop_all_downloads()


def test_download_arguments_do_not_touch_verification(monkeypatch, tmp_path):
    from ytdlp_gui.core.audio_formats import AUDIO_FORMATS
    from ytdlp_gui.core.download_manager import DownloadItem

    manager = _manager_with_every_browser(monkeypatch)
    for key in (*AUDIO_FORMATS, ""):
        args, _, _ = manager._prepare_ydl_options(DownloadItem(url=URL, audio_format=key, embed_thumbnail=True), tmp_path)
        assert not [a for a in args if a.startswith(("--no-check", "--compat", "--legacy", "--no-c"))], args


@pytest.mark.parametrize("text", [CERT_ERROR, "curl: (60) SSL certificate problem: self-signed certificate"])
def test_certificate_errors_have_the_ssl_explanation(text):
    error = analyze_error(text)
    assert error.code == "NET_SSL" and "HTTPS 掃描" in error.suggestion


# ---- real yt-dlp against a self-signed local server ----


@pytest.fixture
def https_server(tmp_path):
    import datetime
    import http.server
    import ipaddress
    import ssl

    x509 = pytest.importorskip("cryptography.x509", reason="cryptography is needed to create the test certificate")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    address = x509.IPAddress(ipaddress.ip_address("127.0.0.1"))
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([address]), False)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.end_headers()
            self.wfile.write(b"\xff\xfb\x90\x00" + bytes(413))

        do_HEAD = do_GET

        def log_message(self, *args):
            pass

    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, *args):
            pass

    server = Server(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_file, key_file)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{server.server_port}/a.mp3", hits
    server.shutdown()
    server.server_close()


@pytest.mark.network
@pytest.mark.parametrize("name", ["search", "info", "playlist", "download", "control"])
def test_real_engine_sends_nothing_to_an_untrusted_server(
    name, https_server, real_bin_dir, tmp_path, monkeypatch
):
    url, hits = https_server
    exe = real_bin_dir / "yt-dlp.exe"
    assert exe.exists(), "needs the engine in <repo>/bin"
    if name == "control":
        # The same server is reachable once verification is off, so an empty list below means something
        option = "--no-check-" + "certificates"
        subprocess.run([str(exe), "--ignore-config", "-s", option, url], timeout=60, check=True)
        assert hits
        return
    monkeypatch.setattr(ytdlp_wrapper, "find_ytdlp", lambda: str(exe))
    monkeypatch.setattr(ytdlp_wrapper, "_prefer_system_store", False)
    if name == "search":
        assert ytdlp_wrapper.search_youtube(url) == []
    elif name == "info":
        assert ytdlp_wrapper.extract_info(url) is None
    elif name == "playlist":
        assert ytdlp_wrapper.extract_playlist_entries(url).error
    else:
        assert ytdlp_wrapper.download(url, str(tmp_path / "out.%(ext)s"), "best") != 0
    assert hits == []
    assert analyze_error(ytdlp_wrapper.get_last_error()).code == "NET_SSL"
