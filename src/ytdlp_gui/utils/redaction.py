# -*- coding: utf-8 -*-
"""
Keeps proxy credentials out of logs and diagnostic reports.

Two layers:
- ``error_for_log`` / ``stack_for_log``: for call sites that log network errors.
- ``scrub_log_text``: applied to every formatted log record and to the
  diagnostic report, so a call site that forgets the first layer is still covered.
"""

import http.client
import os
import re
import threading
import traceback
from typing import Dict, FrozenSet, NamedTuple, Set
from urllib.parse import quote, unquote
import urllib.request

from .lazy import requests

OMITTED = "(內容可能含帳號密碼，已省略)"
MASK = "***"

# Greedy up to the last "@" before a path, space or quote, so a password that
# itself contains "@" is removed entirely.
_URL_USERINFO_RE = re.compile(r"""://[^/\s'"]+@""")
# "host", "host:port" or "[ipv6]:port": a proxy value of this shape has no credentials
_PLAIN_ADDRESS_RE = re.compile(r"""(\[[0-9A-Fa-f:.%]+\]|[^\[\]:/?#@\s'"]*)(:\d{1,5})?/?""")
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
# Before the last "@", any of these ends the address early for a URL parser, which
# then reads (and echoes, often lower-cased) a piece of the password as the host
_SPLITTING_RE = re.compile(r"[/?#\\\[\]\s]")
_FRAGMENT_SEPARATOR_RE = re.compile(r"[/?#\\\[\]\s@:]+")
# Shorter strings would match all over ordinary log text
_MIN_SECRET_LENGTH = 3
# Below this length a secret is only removed where it is not part of a longer word
_WHOLE_WORD_BELOW = 6


class _Secrets(NamedTuple):
    exact: FrozenSet[str]
    any_case: FrozenSet[str]
    ambiguous: bool


_NOTHING = _Secrets(frozenset(), frozenset(), False)

_lock = threading.Lock()
_registered = _NOTHING
_cache: Dict[str, _Secrets] = {}


def redact_credentials(text: str) -> str:
    """
    Replace URL user info (proxy user name and password) with ``***``.
    A malformed proxy URL (no scheme, or a password with "/", a quote or a space)
    does not have that shape, so any other "@" drops the whole text.
    Only for network error messages: ordinary log text may legitimately hold "@".
    """
    redacted = _URL_USERINFO_RE.sub("://***@", str(text))
    if redacted.count("@") != redacted.count("://***@"):
        return OMITTED
    return redacted


def error_for_log(exc: BaseException) -> str:
    """Network exception text that is safe to write to the log."""
    # With such a proxy any piece of the text may be a piece of the password
    if has_ambiguous_proxy():
        return OMITTED
    # URL parsing errors echo the rejected URL, which may be only part of it.
    # Encoding errors (proxy auth with non latin-1 text) name the failing character.
    if isinstance(
        exc,
        (
            requests.exceptions.InvalidURL,
            requests.exceptions.InvalidSchema,
            http.client.InvalidURL,
            UnicodeError,
        ),
    ):
        return OMITTED
    return redact_credentials(exc)


def stack_for_log(exc: BaseException) -> str:
    """
    Stack frames without any exception message. ``exc_info`` is not used for
    network errors: it writes the message and, through the error log format, the
    repr of the exception, either of which can contain the proxy URL.
    """
    return "".join(traceback.format_tb(exc.__traceback__)).rstrip()


def _address_part(value: str) -> str:
    """The proxy value without its scheme."""
    # only a real scheme at the start: "://" can also be part of a password
    return _SCHEME_RE.sub("", str(value or "").strip())


def is_ambiguous_proxy(value: str) -> bool:
    """True when a URL parser could take part of the credentials for the address."""
    rest = _address_part(value)
    if "@" not in rest:
        return False
    user_info, address = rest.rsplit("@", 1)
    # an unusable address means the "@" was probably inside the password
    return bool(_SPLITTING_RE.search(user_info)) or not _PLAIN_ADDRESS_RE.fullmatch(address)


def _written_forms(text: str) -> Set[str]:
    """A string as typed, percent-decoded or encoded, and as repr() shows it."""
    decoded = unquote(text)
    forms: Set[str] = set()
    for form in (text, decoded, quote(decoded, safe="")):
        forms.add(form)
        forms.add(form.replace("\\", "\\\\").replace("'", "\\'"))
        forms.add(form.encode("unicode_escape").decode("ascii"))
    return {f for f in forms if len(f) >= _MIN_SECRET_LENGTH}


def _analyze_proxy(value: str) -> _Secrets:
    rest = _address_part(value)
    if "@" in rest:
        user_info = rest.rsplit("@", 1)[0]
    elif _PLAIN_ADDRESS_RE.fullmatch(rest):
        return _NOTHING
    else:
        # Typically "user:password" with "@host" forgotten, or an unusable address
        user_info = rest
    password = user_info.split(":", 1)[1] if ":" in user_info else ""

    exact: Set[str] = set()
    for part in (user_info, password):
        if len(part) >= _MIN_SECRET_LENGTH:
            exact.update(_written_forms(part))

    any_case: Set[str] = set()
    ambiguous = is_ambiguous_proxy(value)
    if ambiguous:
        for piece in _FRAGMENT_SEPARATOR_RE.split(user_info):
            if len(piece) < _MIN_SECRET_LENGTH:
                continue
            any_case.update(_written_forms(piece))
            try:
                # how a non-ASCII host name appears once the library has encoded it
                any_case.add(piece.lower().encode("idna").decode("ascii"))
            except UnicodeError:
                pass
    return _Secrets(frozenset(exact), frozenset(any_case), ambiguous)


def proxy_secrets(value: str) -> Set[str]:
    """Strings taken from one proxy setting that must never appear in a log."""
    found = _analyze_proxy(value)
    return set(found.exact | found.any_case)


def _merge(first: _Secrets, second: _Secrets) -> _Secrets:
    return _Secrets(
        first.exact | second.exact,
        first.any_case | second.any_case,
        first.ambiguous or second.ambiguous,
    )


def register_proxy(value: object) -> None:
    """Remember the secrets of a proxy value that does not come from the environment."""
    global _registered
    if not isinstance(value, str) or not value.strip():
        return
    found = _analyze_proxy(value)
    with _lock:
        _registered = _merge(_registered, found)


def register_system_proxies() -> None:
    """Remember the secrets of the proxies Python would use (on Windows also the registry)."""
    try:
        proxies = dict(urllib.request.getproxies())
    except Exception:
        return
    for scheme, value in proxies.items():
        # "no" is the list of hosts that bypass the proxy
        if scheme != "no":
            register_proxy(value)


def reset_registered_proxies() -> None:
    """Forget registered values. For tests."""
    global _registered
    with _lock:
        _registered = _NOTHING


def _environment_secrets() -> _Secrets:
    found = _NOTHING
    for key, value in list(os.environ.items()):
        name = key.lower()
        if not name.endswith("_proxy") or name == "no_proxy":
            continue
        cached = _cache.get(value)
        if cached is None:
            cached = _cache[value] = _analyze_proxy(value)
        found = _merge(found, cached)
    return found


def _current_secrets() -> _Secrets:
    secrets = _environment_secrets()
    with _lock:
        return _merge(secrets, _registered)


def has_ambiguous_proxy() -> bool:
    """True when any known proxy value could be echoed in unrecognisable pieces."""
    try:
        return _current_secrets().ambiguous
    except Exception:
        return True


def _remove(text: str, secret: str, ignore_case: bool) -> str:
    pattern = re.escape(secret)
    if len(secret) < _WHOLE_WORD_BELOW:
        # a three-letter password must not cut dates and ordinary words apart
        pattern = rf"(?<![A-Za-z0-9]){pattern}(?![A-Za-z0-9])"
    return re.sub(pattern, MASK, text, flags=re.IGNORECASE if ignore_case else 0)


def scrub_log_text(text: str) -> str:
    """
    Remove known proxy secrets and well-formed URL user info from log output.
    Everything else is kept. Never raises and never falls back to the input.
    """
    try:
        secrets = _current_secrets()
        wanted = [(s, False) for s in secrets.exact] + [(s, True) for s in secrets.any_case]
        # longest first, so "user:password" is replaced before "password"
        for secret, ignore_case in sorted(wanted, key=lambda item: len(item[0]), reverse=True):
            text = _remove(text, secret, ignore_case)
        return _URL_USERINFO_RE.sub("://***@", text)
    except Exception:
        return OMITTED
