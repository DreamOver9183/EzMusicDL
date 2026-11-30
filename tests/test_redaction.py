# -*- coding: utf-8 -*-
"""
Proxy credentials must not reach any log file or the diagnostic report (M12).
Fake credentials are generated at run time; sockets are blocked by the offline guard.
"""

import json
import logging
from pathlib import Path
import socket
import uuid

import pytest
import requests

from ytdlp_gui.core import binary_manager
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.utils import logger as logger_mod
from ytdlp_gui.utils import paths, redaction
from ytdlp_gui.utils.redaction import (
    OMITTED,
    error_for_log,
    proxy_secrets,
    scrub_log_text,
)


def _password() -> str:
    return f"Zq{uuid.uuid4().hex[:12]}"


# Shapes for which the real requests library echoes the whole proxy URL
_ECHOING_PROXIES = {
    "slash": "http://alice:{pw}/x@127.0.0.1:9",
    "hash": "http://alice:{pw}#x@127.0.0.1:9",
    "bad-port": "http://alice:{pw}@127.0.0.1:abc",
}


@pytest.fixture
def file_logging(app_root: Path):
    """Real LogManager writing into the temporary root; restores the loggers afterwards."""
    root = logging.getLogger()
    downloads = logging.getLogger("downloads")
    saved = (list(root.handlers), root.level, list(downloads.handlers), downloads.propagate)
    previous_manager = logger_mod._log_manager
    # setup_logging closes existing handlers, so detach pytest's handlers first
    root.handlers.clear()
    downloads.handlers.clear()

    manager = logger_mod.init_logging(log_dir=paths.get_logs_dir())

    def read_all() -> str:
        logger_mod.flush_logs()
        return "\n".join(
            p.read_text(encoding="utf-8") for p in sorted(manager.log_dir.glob("*.log"))
        )

    yield read_all

    for target in (root, downloads):
        for handler in list(target.handlers):
            handler.close()
        target.handlers.clear()
    root.handlers.extend(saved[0])
    root.setLevel(saved[1])
    downloads.handlers.extend(saved[2])
    downloads.propagate = saved[3]
    logger_mod._log_manager = previous_manager


def _set_env_proxy(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    for key in ("HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)


@pytest.mark.parametrize("shape", sorted(_ECHOING_PROXIES))
def test_version_check_never_logs_a_malformed_proxy_password(
    shape: str, monkeypatch: pytest.MonkeyPatch, file_logging
):
    password = _password()
    _set_env_proxy(monkeypatch, _ECHOING_PROXIES[shape].format(pw=password))

    # Premise: the real library puts the password into its exception text.
    # urllib3 2.8 (the version CI ships) names only the address for an invalid port.
    with pytest.raises(requests.RequestException) as raised:
        requests.get(binary_manager.YTDLP_LATEST_API, timeout=2)
    assert password in str(raised.value) or shape == "bad-port"

    assert binary_manager.fetch_latest_ytdlp_tag(timeout=2) is None
    text = file_logging()
    report = logger_mod.get_diagnostic_report()

    assert "檢查 yt-dlp 最新版本失敗" in text
    assert "檢查 yt-dlp 最新版本失敗" in report
    assert password not in text
    assert password not in report


@pytest.mark.parametrize("shape", sorted(_ECHOING_PROXIES))
def test_call_site_is_safe_without_the_formatter_layer(
    shape: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """caplog has its own formatter, so this checks the first layer on its own."""
    password = _password()
    _set_env_proxy(monkeypatch, _ECHOING_PROXIES[shape].format(pw=password))

    binary_manager.fetch_latest_ytdlp_tag(timeout=2)

    assert "檢查 yt-dlp 最新版本失敗" in caplog.text
    assert password not in caplog.text
    for record in caplog.records:
        assert password not in repr(record.args)
        assert record.exc_info is None


def _raise_with(message: str):
    def fail(*args, **kwargs):
        raise requests.exceptions.InvalidURL(message)

    return fail


@pytest.mark.parametrize(
    "run, marker",
    [
        (lambda d: binary_manager._download_and_extract_ffmpeg(d, lambda m, p: None), "下載 FFmpeg 失敗"),
        (lambda d: binary_manager._download_and_extract_deno(d, lambda m, p: None), "Deno 下載失敗"),
    ],
    ids=["ffmpeg", "deno"],
)
def test_engine_download_failures_log_stack_but_not_the_message(
    run, marker: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    password = _password()
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        # no "@", so only the exception-type rule can keep this out of the log
        raise requests.exceptions.InvalidURL(f"Failed to parse: http://alice:{password}")

    monkeypatch.setattr(binary_manager, "_download_file", fail)

    assert run(tmp_path) is False

    assert calls
    assert marker in caplog.text
    assert OMITTED in caplog.text
    # the stack is still there for troubleshooting
    assert 'File "' in caplog.text
    assert password not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_ytdlp_download_failure_in_bootstrap_does_not_log_the_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    password = _password()
    attempted = []

    def fail(url, target):
        attempted.append(url)
        raise requests.exceptions.InvalidURL(f"Failed to parse: http://alice:{password}")

    monkeypatch.setattr(binary_manager, "_download_ytdlp_to", fail)
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: None)
    monkeypatch.setattr(binary_manager, "_download_and_extract_ffmpeg", lambda *a, **k: False)
    monkeypatch.setattr(binary_manager, "_download_and_extract_deno", lambda *a, **k: False)
    monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda *a, **k: None)

    binary_manager.run_environment_bootstrap(downloads_dir=tmp_path / "dl")

    assert len(attempted) == 2
    assert "下載 yt-dlp" in caplog.text
    assert password not in caplog.text


def test_formatter_covers_exc_info_and_error_log_repr(
    monkeypatch: pytest.MonkeyPatch, file_logging
):
    password = _password()
    _set_env_proxy(monkeypatch, f"http://alice:{password}/x@127.0.0.1:9")
    log = logging.getLogger("ytdlp_gui.some_module_without_redaction")

    try:
        raise RuntimeError(f"Failed to parse: http://alice:{password}/x@127.0.0.1:9")
    except RuntimeError as exc:
        log.error("出錯了: %s", exc, exc_info=True)
    logging.getLogger("downloads").info("[FAILED] proxy alice:%s/x", password)

    text = file_logging()

    assert "出錯了" in text
    assert "Traceback" in text
    assert "Exception: (" in text  # the error.log format that writes repr(exc_info)
    assert "[FAILED] proxy" in text
    assert password not in text


def test_formatter_covers_the_proxy_stored_in_settings(app_root: Path, file_logging):
    password = _password()
    settings_file = paths.get_data_dir() / "settings.json"
    settings_file.write_text(
        json.dumps({"proxy_enabled": True, "proxy_url": f"http://alice:{password}@127.0.0.1:9"}),
        encoding="utf-8",
    )
    SettingsManager()

    logging.getLogger("x").warning("proxy rejected user info alice:%s", password)
    text = file_logging()

    assert "proxy rejected user info" in text
    assert password not in text


def test_settings_set_registers_a_new_proxy():
    password = _password()
    SettingsManager().set("proxy_url", f"socks5://bob:{password}@10.0.0.1:1080")

    assert password not in scrub_log_text(f"auth failed for {password}")


def test_diagnostic_report_scrubs_older_log_files(app_root: Path, monkeypatch: pytest.MonkeyPatch):
    password = _password()
    other = _password()
    logs = paths.get_logs_dir()
    logs.mkdir(parents=True, exist_ok=True)
    # written by an earlier version or by the PowerShell updater, never formatted by us
    (logs / "latest.log").write_text(
        f"old-latest Failed to parse: http://alice:{password}#x@127.0.0.1:9\n", encoding="utf-8"
    )
    (logs / "updater.log").write_text(
        f"old-updater http://carol:{other}@proxy.local:8080 refused\n", encoding="utf-8"
    )
    _set_env_proxy(monkeypatch, f"http://alice:{password}#x@127.0.0.1:9")

    report = logger_mod.get_diagnostic_report()

    assert "old-latest" in report
    assert "old-updater http://***@proxy.local:8080 refused" in report
    assert password not in report
    assert other not in report


@pytest.mark.parametrize(
    "line",
    [
        "解析 https://www.youtube.com/@SomeChannel/videos",
        "聯絡人 someone@example.invalid 的歌單",
        "[download] Destination: D:\\Music\\live @ Tokyo.m4a",
        "GET https://api.github.com/repos/a/b/releases/latest 200",
        "代理 http://127.0.0.1:7890",
    ],
)
def test_ordinary_log_lines_are_kept_unchanged(line: str, monkeypatch: pytest.MonkeyPatch):
    _set_env_proxy(monkeypatch, "http://127.0.0.1:7890")

    assert scrub_log_text(line) == line


@pytest.mark.parametrize(
    "value",
    [
        "",
        "127.0.0.1:7890",
        "http://127.0.0.1:7890",
        "http://proxy.corp.invalid:3128/",
        "socks5://localhost:1080",
        "http://[::1]:8080",
        "proxy.corp.invalid",
    ],
)
def test_proxy_without_credentials_has_no_secrets(value: str):
    assert proxy_secrets(value) == set()


@pytest.mark.parametrize(
    "template",
    [
        "http://alice:{pw}@host:1",
        "alice:{pw}@host:1",
        "http://alice:{pw}/x@host:1",
        "http://alice:{pw}?x@host:1",
        "http://alice:{pw}#x@host:1",
        "http://alice:{pw} x@host:1",
        "http://alice:p@{pw}@host:1",
        "http://alice:{pw}",
        "http://{pw}@host:1",
    ],
)
def test_secrets_remove_the_password_wherever_the_value_is_echoed(template: str):
    password = _password()
    value = template.format(pw=password)
    redaction.register_proxy(value)

    echoes = [value, repr(value), repr(value.encode("utf-8")), f"bad proxy <{value}>"]

    for echo in echoes:
        assert password not in scrub_log_text(echo), echo


def test_percent_encoded_and_decoded_forms_are_both_removed():
    redaction.register_proxy("http://alice:s3cret%40word%21@host:1")

    assert "s3cret" not in scrub_log_text("decoded: s3cret@word! end")
    assert "s3cret" not in scrub_log_text("encoded: s3cret%40word%21 end")


def test_system_proxy_is_registered(monkeypatch: pytest.MonkeyPatch):
    password = _password()
    monkeypatch.setattr(
        redaction.urllib.request,
        "getproxies",
        lambda: {"http": f"http://alice:{password}@corp.invalid:8080"},
    )

    redaction.register_system_proxies()

    assert password not in scrub_log_text(f"value {password}")


def test_scrub_failure_omits_the_text_instead_of_returning_it(monkeypatch: pytest.MonkeyPatch):
    def broken():
        raise RuntimeError("boom")

    monkeypatch.setattr(redaction, "_environment_secrets", broken)

    assert scrub_log_text("secret text") == OMITTED


def test_error_for_log_keeps_ordinary_messages_and_masks_url_credentials():
    assert error_for_log(OSError("disk full")) == "disk full"
    assert error_for_log(OSError("via http://a:b@host:1 failed")) == "via http://***@host:1 failed"


@pytest.mark.parametrize(
    "template",
    [
        "http://alice:2024{pw}/x@proxy.invalid:8080",
        "http://alice:2024/{pw}@proxy.invalid:8080",
        "http://alice:2024#{pw}@proxy.invalid:8080",
    ],
)
def test_proxy_summary_does_not_show_user_and_password_as_host_and_port(
    template: str, monkeypatch: pytest.MonkeyPatch
):
    password = _password()
    monkeypatch.setenv("HTTP_PROXY", template.format(pw=password))

    summary = logger_mod.get_proxy_summary()

    assert "HTTP_PROXY=(已設定" in summary
    assert "alice" not in summary
    assert "2024" not in summary
    assert password not in summary


def test_log_setup_registers_the_system_proxy(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
):
    password = _password()
    monkeypatch.setattr(
        redaction.urllib.request,
        "getproxies",
        lambda: {"https": f"http://alice:{password}@corp.invalid:8080"},
    )
    # request the fixture only after getproxies is replaced
    file_logging = request.getfixturevalue("file_logging")

    logging.getLogger("x").warning("system proxy user info %s", password)
    text = file_logging()

    assert "system proxy user info" in text
    assert password not in text


# ---- Review round 1: a delimiter inside the password splits it into other URL parts ----

_SPLIT_PROXIES = {
    "at-hash": "http://alice:Pa@{pw}#r1@proxy.invalid:8080",
    "at-slash": "http://alice:Pa@{pw}/r1@proxy.invalid:8080",
    "at-question": "http://alice:Pa@{pw}?r1@proxy.invalid:8080",
    "at-backslash": "http://alice:Pa@{pw}\\r1@proxy.invalid:8080",
}


@pytest.fixture
def unreachable_network(monkeypatch: pytest.MonkeyPatch):
    """
    Still offline, but fails the way a real network does (OSError), so the library
    builds its normal connection error instead of letting the guard's error through.
    """

    def refuse(*args, **kwargs):
        raise OSError("unreachable for test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.mark.parametrize("shape", sorted(_SPLIT_PROXIES))
def test_password_fragment_used_as_host_never_reaches_logs(
    shape: str,
    unreachable_network,
    monkeypatch: pytest.MonkeyPatch,
    file_logging,
    caplog: pytest.LogCaptureFixture,
):
    password = _password()
    _set_env_proxy(monkeypatch, _SPLIT_PROXIES[shape].format(pw=password))
    needle = password.lower()

    # Premise: the real library echoes the fragment, lower-cased, as a host name
    with pytest.raises(Exception) as raised:
        requests.get(binary_manager.YTDLP_LATEST_API, timeout=2)
    assert needle in str(raised.value).lower()

    logger_mod.log_startup_environment()
    binary_manager.fetch_latest_ytdlp_tag(timeout=2)
    # a source that does not use the call-site rule, such as yt-dlp stderr
    logging.getLogger("ytdlp_gui.core.ytdlp_wrapper").error(
        "yt-dlp: %s", f"Unable to connect: HTTPSConnection(host='{needle}', port=80)"
    )
    text = file_logging()
    report = logger_mod.get_diagnostic_report()

    assert "檢查 yt-dlp 最新版本失敗" in text
    assert "Unable to connect" in text
    assert needle not in text.lower()
    assert needle not in report.lower()
    # first layer on its own: every record except the one injected for the second layer
    own = "\n".join(
        record.getMessage()
        for record in caplog.records
        if record.name != "ytdlp_gui.core.ytdlp_wrapper"
    )
    assert "檢查 yt-dlp 最新版本失敗" in own
    assert needle not in own.lower()


@pytest.mark.parametrize(
    "template",
    [
        "http://alice:2024#{pw}@proxy.invalid:8080",
        "http://alice:2024/{pw}@proxy.invalid:8080",
    ],
)
def test_digits_before_a_delimiter_no_longer_leak_the_user_name(
    template: str, monkeypatch: pytest.MonkeyPatch, file_logging
):
    password = _password()
    _set_env_proxy(monkeypatch, template.format(pw=password))

    binary_manager.fetch_latest_ytdlp_tag(timeout=2)
    logging.getLogger("x").error("connect failed: HTTPConnectionPool(host='alice', port=2024)")
    text = file_logging()

    assert "connect failed" in text
    assert "alice" not in text
    assert password.lower() not in text.lower()


def test_network_errors_are_omitted_only_when_a_proxy_value_is_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
):
    error = OSError("timed out reaching api.github.com")
    _set_env_proxy(monkeypatch, "http://alice:plainpassword@proxy.invalid:8080")
    assert error_for_log(error) == "timed out reaching api.github.com"

    _set_env_proxy(monkeypatch, "http://alice:Pa#ss@proxy.invalid:8080")
    assert error_for_log(error) == OMITTED


def test_ambiguous_proxy_from_settings_also_omits_network_errors():
    SettingsManager().set("proxy_url", "http://alice:Pa/ss@proxy.invalid:8080")

    assert error_for_log(OSError("anything")) == OMITTED


def test_no_proxy_list_is_not_treated_as_a_secret(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        redaction.urllib.request,
        "getproxies",
        lambda: {"no": "localhost,127.0.0.1,[::1]"},
    )

    redaction.register_system_proxies()

    line = "listening on [::1]:80 and localhost,127.0.0.1,[::1]"
    assert scrub_log_text(line) == line


@pytest.mark.parametrize("secret", ["202", "http", "app"])
def test_short_secrets_do_not_cut_into_longer_words(secret: str):
    redaction.register_proxy(f"http://alice:{secret}@proxy.invalid:8080")
    line = "2026-11-30 application https://example.com/https"

    assert scrub_log_text(line) == line
    assert secret not in scrub_log_text(f"password was '{secret}'.").split("was ")[1]


@pytest.mark.parametrize(
    "limit, call",
    [
        (500, lambda w, line: w._log_stderr_lines([line], "[T]")),
        (1500, lambda w, line: logging.getLogger("x").error(w._extract_primary_error([line]))),
    ],
    ids=["stderr-lines", "summary"],
)
def test_ytdlp_text_is_scrubbed_before_it_is_clipped(limit: int, call, caplog: pytest.LogCaptureFixture):
    from ytdlp_gui.core import ytdlp_wrapper

    password = _password()
    redaction.register_proxy(f"http://alice:{password}@proxy.invalid:8080")
    # the cut falls in the middle of the password
    prefix = "ERROR: "
    line = prefix + "x" * (limit - len(prefix) - 8) + password + " tail"

    call(ytdlp_wrapper, line)

    assert "ERROR: xxx" in caplog.text
    assert password[:6] not in caplog.text


def test_pending_ytdlp_save_failure_does_not_log_the_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    password = _password()
    calls = []

    def fail(url, target):
        calls.append(target.name)
        if target.name == binary_manager.YTDLP_PENDING_NAME:
            raise requests.exceptions.InvalidURL(f"Failed to parse: http://alice:{password}")
        raise PermissionError("in use")

    monkeypatch.setattr(binary_manager, "_download_ytdlp_to", fail)
    monkeypatch.setattr(binary_manager, "fetch_latest_ytdlp_tag", lambda timeout=6: None)
    monkeypatch.setattr(binary_manager, "_download_and_extract_ffmpeg", lambda *a, **k: False)
    monkeypatch.setattr(binary_manager, "_download_and_extract_deno", lambda *a, **k: False)
    monkeypatch.setattr(binary_manager, "_run_version_cmd", lambda *a, **k: None)

    binary_manager.run_environment_bootstrap(downloads_dir=tmp_path / "dl")

    assert binary_manager.YTDLP_PENDING_NAME in calls
    assert "儲存待更新 yt-dlp 失敗" in caplog.text
    assert password not in caplog.text


def test_background_ytdlp_update_does_not_log_the_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    password = _password()

    def fail():
        raise requests.exceptions.InvalidURL(f"Failed to parse: http://alice:{password}")

    monkeypatch.setattr(binary_manager, "get_bin_dir", fail)

    with caplog.at_level(logging.DEBUG, logger=binary_manager.logger.name):
        binary_manager.update_ytdlp()

    assert "背景更新 yt-dlp 略過" in caplog.text
    assert password not in caplog.text


def test_urllib_url_errors_are_omitted():
    import http.client

    error = http.client.InvalidURL("nonnumeric port: 'secretpart'")

    assert error_for_log(error) == OMITTED


def test_long_fragment_echoed_in_lower_case_is_removed():
    """A label over 63 characters has no IDNA form, so only case-blind matching covers it."""
    token = "Zq" + uuid.uuid4().hex + uuid.uuid4().hex + "KLMNOP"
    assert len(token) > 63
    redaction.register_proxy(f"http://alice:Pa@{token}#r1@proxy.invalid:8080")

    line = f"HTTPSConnection(host='{token.lower()}', port=80)"

    assert token.lower() not in scrub_log_text(line)


# ---- Review round 2 ----


def test_mistyped_scheme_with_scheme_like_text_in_the_password():
    password = _password()
    value = f"http:/alice:{password}://tail@127.0.0.1:9"

    redaction.register_proxy(value)

    assert redaction.has_ambiguous_proxy()
    assert error_for_log(OSError("anything")) == OMITTED
    # what urllib raises for this value, after the URL rule has masked the end of it
    line = f"proxy URL with no authority: 'http:/alice:{password}://***@127.0.0.1:9'"
    assert password.lower() not in scrub_log_text(line).lower()


def test_forgotten_host_after_an_at_sign_in_the_password(monkeypatch: pytest.MonkeyPatch):
    password = _password()
    monkeypatch.setenv("HTTP_PROXY", f"http://alice:Pa@{password}#1")

    assert password.lower() not in logger_mod.get_proxy_summary().lower()
    assert error_for_log(OSError("anything")) == OMITTED


@pytest.mark.parametrize(
    "value",
    [
        "http://alice:plainpassword@proxy.invalid:8080",
        "http://alice:plainpassword@proxy.invalid:8080/",
        "alice:plainpassword@proxy.invalid",
        "socks5://alice:p%40ss@[::1]:1080",
        "http://alice:p@ssword@proxy.invalid:8080",
    ],
)
def test_well_formed_proxies_with_credentials_are_not_ambiguous(value: str):
    assert not redaction.is_ambiguous_proxy(value)
