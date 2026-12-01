# -*- coding: utf-8 -*-
"""
Binary Manager - 3-stage environment check, auto-download/update, and re-verification.
Stores binaries portably in <app_root>/bin/.
"""

import hashlib
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from packaging.version import InvalidVersion, Version

from ytdlp_gui.utils.lazy import requests
from ytdlp_gui.utils.paths import (
    get_bin_dir as _paths_get_bin_dir,
    get_data_dir,
    get_default_downloads_dir,
    get_logs_dir,
    is_dir_writable,
)
from ytdlp_gui.utils.redaction import error_for_log, stack_for_log

from . import process_tracker

logger = logging.getLogger(__name__)

YTDLP_REPO = "yt-dlp/yt-dlp"
YTDLP_NIGHTLY_REPO = "yt-dlp/yt-dlp-nightly-builds"
YTDLP_LATEST_API = f"https://api.github.com/repos/{YTDLP_REPO}/releases/latest"

FFMPEG_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_ZIP_BACKUP_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"
DENO_ZIP_URL = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"

YTDLP_PENDING_NAME = "yt-dlp-pending.exe"
ENGINE_FILES = ("yt-dlp.exe", "ffmpeg.exe", "ffprobe.exe", "deno.exe")
# Left behind when the program was closed during a download; never a finished engine
_PARTIAL_FILES = (
    "yt-dlp.exe.tmp",
    "yt-dlp-pending.exe.tmp",
    "yt-dlp_win.zip.tmp",
    "ffmpeg.zip",
    "ffmpeg.exe.tmp",
    "ffprobe.exe.tmp",
    "deno.zip",
    "deno.exe.tmp",
)
# Moved aside while a new pair is put in place. Restored when that was interrupted.
_ASIDE = {"ffmpeg.exe.old": "ffmpeg.exe", "ffprobe.exe.old": "ffprobe.exe"}
# Who runs these programs. FFmpeg is started by downloads and by the volume page, Deno by every yt-dlp.
_FFMPEG_USERS = ("download", "loudness", "engine")
_DENO_USERS = ("download", "parse", "info", "engine")

_HASH_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])")


# Set by the main window: called when an engine that was considered usable could not be started
on_engine_failure: Optional[Callable[[str], None]] = None


def file_identity(name: str) -> Optional[Dict[str, object]]:
    """What has to stay the same for an engine to be trusted without running it."""
    from . import ytdlp_folder

    try:
        if name == "yt-dlp.exe":
            # A change from one build to the other, or of any library, is a change of the engine
            st = os.stat(ytdlp_path())
            folder = ytdlp_folder.fingerprint() if ytdlp_folder.is_installed() else ""
            return {"size": st.st_size, "mtime_ns": st.st_mtime_ns, "folder": folder}
        st = os.stat(get_bin_dir() / name)
        return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}
    except OSError:
        return None


class EngineCancelled(Exception):
    """An engine check or download was cancelled."""


class ChecksumError(RuntimeError):
    """The published checksum is missing or does not match the downloaded file."""


@dataclass
class BootstrapReport:
    """Result of the 3-stage startup environment check -> download -> verify flow."""

    ok: bool = False
    ytdlp_ok: bool = False
    ytdlp_version: str = ""
    ytdlp_latest: str = ""
    ytdlp_updated: bool = False
    ffmpeg_ok: bool = False
    ffmpeg_version: str = ""
    ffprobe_ok: bool = False
    deno_ok: bool = False
    deno_version: str = ""
    downloads_dir: str = ""
    downloads_writable: bool = False
    data_writable: bool = False
    logs_writable: bool = False
    stages_log: List[str] = field(default_factory=list)
    # Taken before the engines were run. Written to the state file instead of what is on disk later.
    identities: Dict[str, Optional[Dict[str, object]]] = field(default_factory=dict)
    error_message: str = ""


def get_bin_dir() -> Path:
    """Return portable bin directory (<app_root>/bin)."""
    return _paths_get_bin_dir()


def prepend_bin_to_path() -> Path:
    """Ensure portable bin directory is at the front of PATH."""
    bin_dir = get_bin_dir()
    bin_str = str(bin_dir)
    current_path = os.environ.get("PATH", "")
    parts = current_path.split(os.pathsep) if current_path else []
    if bin_str not in parts:
        os.environ["PATH"] = bin_str + (os.pathsep + current_path if current_path else "")
    return bin_dir


def ytdlp_path() -> Path:
    """The yt-dlp in use: the folder build when installed, otherwise the single file."""
    from . import ytdlp_folder

    return ytdlp_folder.exe_path() if ytdlp_folder.is_installed() else get_bin_dir() / "yt-dlp.exe"


def get_ffmpeg_location() -> Optional[str]:
    ffmpeg = get_bin_dir() / "ffmpeg.exe"
    return str(ffmpeg.parent) if ffmpeg.exists() else None


def interrupted(cancel: Optional[threading.Event]) -> bool:
    """Cancelled or closing: a check that failed now proves nothing."""
    return (cancel is not None and cancel.is_set()) or process_tracker.tracker.shutting_down


def _check_cancelled(cancel: Optional[threading.Event]) -> None:
    if cancel is not None and cancel.is_set():
        raise EngineCancelled()


def _download_file(
    url: str,
    dest: Path,
    timeout: int = 30,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Download a file and return its SHA-256. Raises on failure or cancellation."""
    started = time.perf_counter()
    logger.info("[BIN_DL] 開始下載: url=%s -> %s", url, dest)
    _check_cancelled(cancel)
    req = urllib.request.Request(url, headers={"User-Agent": "EasyMusicDL/1.0"})
    digest = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as f:
        status = getattr(resp, "status", None)
        expected = int(resp.headers.get("Content-Length") or 0)
        while True:
            _check_cancelled(cancel)
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            digest.update(chunk)
            size += len(chunk)
            if progress is not None:
                progress(size, expected)
    if expected and size != expected:
        raise RuntimeError(f"下載不完整 ({size}/{expected} bytes)")
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    logger.info(
        "[BIN_DL] 下載完成: url=%s | status=%s | size=%s bytes | elapsed=%dms",
        url,
        status,
        size,
        elapsed_ms,
    )
    return digest.hexdigest()


def _fetch_text(url: str, timeout: int = 20, limit: int = 1_000_000) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "EasyMusicDL/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(limit).decode("utf-8", errors="replace")


def parse_checksum(text: str, file_name: str) -> str:
    """
    SHA-256 of `file_name` from a checksum file. A file that lists several names must name this one;
    a file about a single download may consist of just the hash.
    """
    named = []
    for line in text.splitlines():
        found = _HASH_RE.findall(line)
        if len(found) == 1 and line.replace(found[0], "").strip().lstrip("*").strip() == file_name:
            named.append(found[0].lower())
    if named:
        if len(set(named)) == 1:
            return named[0]
    else:
        every = _HASH_RE.findall(text)
        if len(every) == 1 and len(text) < 1000:
            return every[0].lower()
    raise ChecksumError(f"找不到 {file_name} 的官方雜湊")


def _verify_checksum(actual: str, expected: str, file_name: str) -> None:
    if actual.lower() != expected.lower():
        raise ChecksumError(f"{file_name} 的雜湊與官方公布的不符")


_IDLE_WAIT_S = 600.0
_HELD_WAIT_S = 10.0


class EngineInUse(RuntimeError):
    """A verified engine could not be put in place now. Downloading it again would not help."""


def _install_when_unused(
    files: Dict[Path, Path], users: Iterable[str], cancel: Optional[threading.Event]
) -> None:
    """
    Put verified files (staged -> target) in place, all or none. A target that does not exist is used by
    nobody, so nothing is waited for: the first installation must not wait for searches in progress.
    Otherwise it waits until none of the users runs. Raises EngineInUse or EngineCancelled.
    """
    tracker = process_tracker.tracker

    def put() -> None:
        _swap_files(files)

    end = time.monotonic() + _IDLE_WAIT_S
    held_until = 0.0
    while True:
        _check_cancelled(cancel)
        if tracker.shutting_down:
            raise EngineCancelled()
        try:
            unused = not any(target.exists() for target in files.values())
            if tracker.run_when_idle(put, groups=() if unused else users):
                return
        except OSError as e:
            # Held by a program that is not ours; the old files are back. That ends soon or not at all.
            logger.info("引擎檔案暫時無法替換: %s", type(e).__name__)
            held_until = held_until or time.monotonic() + _HELD_WAIT_S
            if time.monotonic() > held_until:
                raise EngineInUse("引擎檔案被其他程式占用")
        else:
            held_until = 0.0  # in use by this program: its work ends sooner or later
        if time.monotonic() > end:
            raise EngineInUse("引擎使用中，暫時無法替換")
        time.sleep(0.2)


def _swap_files(files: Dict[Path, Path]) -> None:
    """Replace several files, or restore all of them and raise."""
    aside: Dict[Path, Path] = {}
    placed: List[Path] = []
    try:
        for target in files.values():
            if target.exists():
                old = target.with_name(target.name + ".old")
                os.replace(target, old)
                aside[target] = old
        for staged, target in files.items():
            os.replace(staged, target)
            placed.append(target)
    except OSError:
        back = [(target, staged) for staged, target in files.items() if target in placed]
        back += [(old, target) for target, old in aside.items()]
        for source, place in back:
            try:
                os.replace(source, place)
            except OSError as e:
                # The others must be restored anyway; remove_partial_downloads() tries this one again
                logger.warning("無法復原引擎檔案 %s: %s", place.name, type(e).__name__)
        raise
    for old in aside.values():
        try:
            old.unlink()
        except OSError:
            pass  # removed at the next start


def _install_file(staged: Path, target: Path) -> None:
    """Put a verified engine in place. Refused with PermissionError while any engine is running."""
    if not process_tracker.tracker.run_when_idle(lambda: os.replace(staged, target)):
        raise PermissionError("an engine is running")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def remove_partial_downloads() -> None:
    """Delete leftovers of interrupted engine downloads. Finished engines are never touched."""
    bin_dir = get_bin_dir()
    for name, original in _ASIDE.items():
        try:
            if (bin_dir / name).exists():
                if (bin_dir / original).exists():
                    (bin_dir / name).unlink()
                else:
                    os.replace(bin_dir / name, bin_dir / original)
        except OSError as e:
            logger.info("無法復原引擎檔案 %s: %s", original, type(e).__name__)
    for name in _PARTIAL_FILES:
        try:
            (bin_dir / name).unlink(missing_ok=True)
        except OSError as e:
            logger.info("無法移除未完成的引擎檔案 %s: %s", name, type(e).__name__)


def _suppress_windows_loader_dialogs() -> None:
    if platform.system() == "Windows":
        try:
            import ctypes

            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x8000)
        except Exception:
            pass


def _run_version_cmd(
    path: Path, version_flag: str = "-version", cancel: Optional[threading.Event] = None
) -> Optional[str]:
    """Run binary with version flag and return first output line on exit code 0."""
    if not path.exists():
        return None
    flags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
    _suppress_windows_loader_dialogs()
    tracker = process_tracker.tracker
    proc = None
    try:
        # Engine checks also run during maintenance: repairing the engines is what maintenance is for
        proc = tracker.spawn(
            [str(path), version_flag],
            group="engine",
            cancel_event=cancel,
            during_maintenance=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        stdout, stderr = proc.communicate(timeout=25)
        if proc.returncode != 0:
            return None
        for line in (stdout or stderr or "").splitlines():
            clean = line.strip()
            if clean:
                return clean
        return "ok"
    except Exception:
        return None
    finally:
        if proc is not None:
            if proc.poll() is None:
                process_tracker.kill_process_tree(proc)
            tracker.release(proc)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    pipe.close()


def _check_executable(
    path: Path, version_flag: str = "-version", cancel: Optional[threading.Event] = None
) -> bool:
    return _run_version_cmd(path, version_flag, cancel) is not None


def _validate_ytdlp(path: Path, cancel: Optional[threading.Event] = None) -> str:
    """Raise if a downloaded yt-dlp binary is truncated or cannot run; return version."""
    size = path.stat().st_size
    if size < (1_000_000 if path.parent == get_bin_dir() else 10_000):
        raise RuntimeError(f"{path.name} 檔案過小 ({size} bytes)")
    ver = _run_version_cmd(path, "--version", cancel)
    if not ver:
        raise RuntimeError(f"{path.name} 無法在此電腦正常執行")
    return ver


def ytdlp_sources(stable_tag: Optional[str] = None) -> List[tuple]:
    """(label, download folder) pairs. The engine and its checksum always come from the same folder."""
    sources = []
    for label, repo, tag in (
        ("官方穩定版", YTDLP_REPO, stable_tag),
        ("Nightly 修復版", YTDLP_NIGHTLY_REPO, None),
    ):
        tag = tag or _resolve_latest_tag(repo)
        release = f"download/{urllib.parse.quote(tag)}" if tag else "latest/download"
        sources.append((label, f"https://github.com/{repo}/releases/{release}"))
    return sources


def _resolve_latest_tag(repo: str, timeout: int = 10) -> Optional[str]:
    """Tag behind /releases/latest, without using the rate-limited API. None when unknown."""
    try:
        url = f"https://github.com/{repo}/releases/latest"
        req = urllib.request.Request(url, headers={"User-Agent": "EasyMusicDL/1.0"}, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final = resp.geturl()
        match = re.fullmatch(rf"https://github\.com/{re.escape(repo)}/releases/tag/([0-9A-Za-z._-]+)", final)
        return match.group(1) if match else None
    except Exception as e:
        logger.info("查詢 %s 最新版本失敗: %s: %s", repo, type(e).__name__, error_for_log(e))
        return None


def _download_ytdlp_to(
    base_url: str,
    target_path: Path,
    cancel: Optional[threading.Event] = None,
    progress: Optional[Callable[[int, int], None]] = None,
) -> str:
    """Download yt-dlp, check its published SHA-256, run it once and atomically move it to the target."""
    tmp_path = target_path.with_name(target_path.name + ".tmp")
    try:
        expected = parse_checksum(_fetch_text(f"{base_url}/SHA2-256SUMS"), "yt-dlp.exe")
        actual = _download_file(f"{base_url}/yt-dlp.exe", tmp_path, cancel=cancel, progress=progress)
        _verify_checksum(actual, expected, "yt-dlp.exe")
        ver = _validate_ytdlp(tmp_path, cancel)
        _check_cancelled(cancel)
        if target_path.name == YTDLP_PENDING_NAME:
            os.replace(tmp_path, target_path)  # not in use by anybody
        else:
            _install_file(tmp_path, target_path)
        return ver
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def pending_update_path() -> Path:
    return get_bin_dir() / YTDLP_PENDING_NAME


def has_pending_update() -> bool:
    from . import ytdlp_folder

    return ytdlp_folder.has_pending() or pending_update_path().exists()


def apply_pending_update(cancel: Optional[threading.Event] = None) -> bool:
    """
    Swap in a downloaded yt-dlp update. It is validated first and replaced only while no engine is
    running; otherwise it stays for a later attempt. The working engine is never left missing.
    """
    from . import ytdlp_folder

    if ytdlp_folder.has_pending() and ytdlp_folder.apply_pending(cancel):
        return True
    pending = pending_update_path()
    if not pending.exists():
        return False
    exe = get_bin_dir() / "yt-dlp.exe"
    try:
        _validate_ytdlp(pending, cancel)
    except Exception as e:
        if interrupted(cancel):
            return False
        logger.warning("捨棄無效的待更新 yt-dlp 檔案: %s", e)
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            pass
        return False

    try:
        if process_tracker.tracker.run_when_idle(lambda: os.replace(pending, exe)):
            logger.info("已套用待更新的 yt-dlp.exe")
            return True
    except OSError as e:
        logger.info("yt-dlp.exe 暫時無法替換: %s", type(e).__name__)
    return False


def fetch_latest_ytdlp_tag(timeout: int = 6) -> Optional[str]:
    """Query GitHub Releases API for latest yt-dlp version tag. Returns None offline."""
    try:
        resp = requests.get(
            YTDLP_LATEST_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "EasyMusicDL/1.0"},
            timeout=timeout,
        )
        resp.raise_for_status()
        tag = (resp.json().get("tag_name") or "").strip().lstrip("v")
        return tag or None
    except Exception as e:
        logger.warning(
            "檢查 yt-dlp 最新版本失敗（可能離線或 GitHub 忙碌）: %s: %s",
            type(e).__name__,
            error_for_log(e),
        )
        return None


def _is_newer_version(latest: str, current: str) -> bool:
    if not latest or not current:
        return False
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return latest.strip() != current.strip()


def _progress_reporter(report_fn: Callable[[str, int], None], text: str, start: int, end: int):
    """Turn byte counts into a message with megabytes, at most once per percent."""
    last = [-1]

    def report(done: int, total: int) -> None:
        share = done * 100 // total if total else 0
        if share == last[0] and total:
            return
        last[0] = share
        size = f"{done / 1e6:.0f}/{total / 1e6:.0f} MB" if total else f"{done / 1e6:.0f} MB"
        report_fn(f"{text}（{size}）", start + (end - start) * share // 100)

    return report


def _download_and_extract_ffmpeg(
    bin_dir: Path, report_fn: Callable[[str, int], None], cancel: Optional[threading.Event] = None
) -> bool:
    zip_path = bin_dir / "ffmpeg.zip"

    btbn_folder, btbn_name = FFMPEG_ZIP_BACKUP_URL.rsplit("/", 1)
    btbn = ("GitHub (BtbN)", FFMPEG_ZIP_BACKUP_URL, f"{btbn_folder}/checksums.sha256", btbn_name)
    gyan_name = FFMPEG_ZIP_URL.rsplit("/", 1)[1]
    sources = [("gyan.dev", FFMPEG_ZIP_URL, f"{FFMPEG_ZIP_URL}.sha256", gyan_name)]
    if not (platform.system() == "Windows" and sys.getwindowsversion().build < 19041):
        # BtbN replaces its "latest" files in place, so a mismatch can be a build that just changed
        sources = [btbn, btbn] + sources

    previous: Optional[Exception] = None
    for source, url, sums_url, name in sources:
        if source == btbn[0] and previous is not None and not isinstance(previous, ChecksumError):
            continue
        try:
            report_fn(f"正在下載音樂轉檔元件 FFmpeg（來源：{source}）", 50)
            expected = parse_checksum(_fetch_text(sums_url), name)
            progress = _progress_reporter(report_fn, "正在下載音樂轉檔元件 FFmpeg", 50, 65)
            actual = _download_file(url, zip_path, cancel=cancel, progress=progress)
            _verify_checksum(actual, expected, name)

            report_fn("正在解壓縮 FFmpeg 轉檔元件...", 65)
            with zipfile.ZipFile(zip_path, "r") as zf:
                members = {Path(m).name: m for m in zf.namelist()}
                for exe in ("ffmpeg.exe", "ffprobe.exe"):
                    _check_cancelled(cancel)
                    if exe not in members:
                        raise RuntimeError(f"壓縮檔內沒有 {exe}")
                    # New files are checked before the old ones are replaced
                    staged = bin_dir / f"{exe}.tmp"
                    with zf.open(members[exe]) as src, open(staged, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    if staged.stat().st_size < 1_000_000:
                        raise RuntimeError(f"{exe} 檔案不完整")
                    if not _check_executable(staged, "-version", cancel):
                        raise RuntimeError("FFmpeg 無法在此電腦執行")
            _check_cancelled(cancel)
            both = {bin_dir / f"{exe}.tmp": bin_dir / exe for exe in ("ffmpeg.exe", "ffprobe.exe")}
            _install_when_unused(both, _FFMPEG_USERS, cancel)

            report_fn("FFmpeg 下載完成", 72)
            return True
        except EngineCancelled:
            raise
        except EngineInUse as e:
            # What was downloaded is fine; another source would meet the same obstacle
            logger.warning("FFmpeg 已下載，但無法替換: %s", e)
            return False
        except Exception as e:
            _check_cancelled(cancel)
            previous = e
            logger.warning(
                "從 %s 下載 FFmpeg 失敗: %s: %s\n%s",
                source,
                type(e).__name__,
                error_for_log(e),
                stack_for_log(e),
            )
        finally:
            for leftover in ("ffmpeg.zip", "ffmpeg.exe.tmp", "ffprobe.exe.tmp"):
                try:
                    (bin_dir / leftover).unlink(missing_ok=True)
                except OSError:
                    pass
    return False


def _download_and_extract_deno(
    bin_dir: Path, report_fn: Callable[[str, int], None], cancel: Optional[threading.Event] = None
) -> bool:
    zip_path = bin_dir / "deno.zip"
    staged = bin_dir / "deno.exe.tmp"
    try:
        report_fn("正在下載輔助元件 Deno...", 75)
        tag = _resolve_latest_tag("denoland/deno")
        url = DENO_ZIP_URL.replace("latest/download", f"download/{urllib.parse.quote(tag)}") if tag else DENO_ZIP_URL
        expected = parse_checksum(_fetch_text(f"{url}.sha256sum"), url.rsplit("/", 1)[1])
        progress = _progress_reporter(report_fn, "正在下載輔助元件 Deno", 75, 78)
        actual = _download_file(url, zip_path, cancel=cancel, progress=progress)
        _verify_checksum(actual, expected, "Deno")
        with zipfile.ZipFile(zip_path, "r") as zf:
            member = next((m for m in zf.namelist() if Path(m).name.lower() == "deno.exe"), None)
            if member is None:
                raise RuntimeError("壓縮檔內沒有 deno.exe")
            with zf.open(member) as src, open(staged, "wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        if not _check_executable(staged, "--version", cancel):
            raise RuntimeError("Deno 無法在此電腦執行")
        _check_cancelled(cancel)
        _install_when_unused({staged: bin_dir / "deno.exe"}, _DENO_USERS, cancel)
        report_fn("Deno 輔助元件準備完成", 78)
        return True
    except EngineCancelled:
        raise
    except Exception as e:
        _check_cancelled(cancel)
        logger.warning(
            "Deno 下載失敗（不影響基本功能）: %s: %s\n%s",
            type(e).__name__,
            error_for_log(e),
            stack_for_log(e),
        )
    finally:
        for leftover in (zip_path, staged):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass
    return False


class Versions(Dict[str, Optional[str]]):
    """Version lines by file name, with the identities the files had when they were checked."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.identities: Dict[str, Optional[Dict[str, object]]] = {}


def check_versions(cancel: Optional[threading.Event] = None) -> Versions:
    """Version line of every engine (None when missing or unusable). All run at the same time, once."""
    bin_dir = get_bin_dir()
    found = Versions()
    found.identities = {name: file_identity(name) for name in ENGINE_FILES}

    def check(name: str) -> None:
        path = ytdlp_path() if name == "yt-dlp.exe" else bin_dir / name
        try:
            # The program file of the folder build is small; its libraries are beside it
            usable = path.stat().st_size >= (1_000_000 if path.parent == bin_dir else 10_000)
        except OSError:
            usable = False
        flag = "-version" if name.startswith("ff") else "--version"
        found[name] = _run_version_cmd(path, flag, cancel) if usable else None

    threads = [threading.Thread(target=check, args=(n,), daemon=True) for n in ENGINE_FILES]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return found


def install_ytdlp(
    bin_dir: Path,
    emit: Callable[[str, int], None],
    stable_tag: Optional[str] = None,
    cancel: Optional[threading.Event] = None,
) -> Optional[str]:
    """
    Install or update yt-dlp from the first source that works. Returns "installed", "pending" (the
    engine is in use, the update waits) or None when every source failed.
    """
    from . import ytdlp_folder

    target = bin_dir / "yt-dlp.exe"
    sources = ytdlp_sources(stable_tag)
    progress = _progress_reporter(emit, "正在下載 yt-dlp", 32, 44)
    try:
        new_ver = ytdlp_folder.stage(sources[0][1], cancel, progress)
        if ytdlp_folder.apply_pending(cancel):
            emit(f"yt-dlp ({sources[0][0]} {new_ver}) 下載完成", 45)
            return "installed"
        if ytdlp_folder.has_pending() and ytdlp_path().exists():
            emit("yt-dlp 更新檔已備妥，閒置時套用", 45)
            return "pending"
    except EngineCancelled:
        raise
    except Exception as e:
        _check_cancelled(cancel)
        logger.warning(
            "下載 yt-dlp 資料夾版失敗，改用單一執行檔: %s: %s\n%s",
            type(e).__name__,
            error_for_log(e),
            stack_for_log(e),
        )

    for label, base_url in sources:
        _check_cancelled(cancel)
        progress = _progress_reporter(emit, "正在下載 yt-dlp", 32, 44)
        try:
            new_ver = _download_ytdlp_to(base_url, target, cancel=cancel, progress=progress)
            emit(f"yt-dlp ({label} {new_ver}) 下載完成", 45)
            return "installed"
        except EngineCancelled:
            raise
        except PermissionError:
            # Locked by a running process -> save pending
            try:
                _download_ytdlp_to(base_url, bin_dir / YTDLP_PENDING_NAME, cancel=cancel, progress=progress)
                emit("yt-dlp 更新檔已備妥，下次開啟生效", 45)
                return "pending"
            except EngineCancelled:
                raise
            except Exception as pe:
                logger.warning("儲存待更新 yt-dlp 失敗: %s: %s", type(pe).__name__, error_for_log(pe))
        except Exception as e:
            _check_cancelled(cancel)
            logger.warning(
                "下載 yt-dlp (%s) 失敗: %s: %s\n%s",
                label,
                type(e).__name__,
                error_for_log(e),
                stack_for_log(e),
            )
    return None


def run_environment_bootstrap(
    progress_callback: Optional[Callable[[int, str, str, int], None]] = None,
    force_update: bool = False,
    downloads_dir: Optional[Path] = None,
    cancel: Optional[threading.Event] = None,
) -> BootstrapReport:
    """
    Check, install or update and verify the engines in one go (the repair button).
    The program start uses EngineService, which does the same without blocking the window.
    """
    bootstrap_started = time.perf_counter()
    report = BootstrapReport()
    bin_dir = prepend_bin_to_path()
    target_downloads = Path(downloads_dir) if downloads_dir else get_default_downloads_dir()
    report.downloads_dir = str(target_downloads)

    def emit(stage_num: int, stage_title: str, detail: str, pct: int) -> None:
        line = f"[步驟 {stage_num}/3] {stage_title} - {detail}"
        report.stages_log.append(line)
        logger.info(line)
        if progress_callback:
            try:
                progress_callback(stage_num, stage_title, detail, pct)
            except Exception:
                pass

    s1, s2, s3 = "檢查環境與引擎更新", "下載與更新元件", "二次檢查與驗證環境"

    emit(1, s1, "正在檢查資料夾讀寫權限...", 5)
    report.data_writable = is_dir_writable(get_data_dir())
    report.logs_writable = is_dir_writable(get_logs_dir())
    report.downloads_writable = is_dir_writable(target_downloads)

    emit(1, s1, "正在檢查現有下載與轉檔元件...", 12)
    remove_partial_downloads()
    from . import ytdlp_folder

    ytdlp_folder.recover()
    apply_pending_update(cancel)
    current = check_versions(cancel)
    if current["yt-dlp.exe"] is None and ytdlp_folder.is_installed() and ytdlp_folder.discard_current(cancel):
        current = check_versions(cancel)

    emit(1, s1, "正在檢查 yt-dlp 是否有新版本...", 20)
    latest = fetch_latest_ytdlp_tag(timeout=6)
    report.ytdlp_latest = latest or ""
    cur_ytdlp = current["yt-dlp.exe"]
    need_ytdlp = (
        cur_ytdlp is None or force_update or (latest is not None and _is_newer_version(latest, cur_ytdlp))
    )
    need_ffmpeg = current["ffmpeg.exe"] is None or current["ffprobe.exe"] is None
    need_deno = current["deno.exe"] is None
    emit(
        1,
        s1,
        f"檢查完成（yt-dlp: {cur_ytdlp or '缺少'} / 最新: {latest or '離線略過'}，"
        f"FFmpeg: {'正常' if not need_ffmpeg else '缺少'}）",
        25,
    )

    if not (need_ytdlp or need_ffmpeg or need_deno):
        emit(2, s2, "所有元件皆為最新狀態，免下載", 78)
    if need_ytdlp:
        emit(2, s2, "正在下載最新版 yt-dlp..." if cur_ytdlp is None else f"正在更新 yt-dlp {latest or ''}...", 32)
        result = install_ytdlp(bin_dir, lambda msg, pct: emit(2, s2, msg, pct), latest, cancel)
        report.ytdlp_updated = result == "installed"
        if result is None and cur_ytdlp is not None:
            emit(2, s2, "更新下載失敗，保留現有可用的 yt-dlp 版本繼續", 45)
    if need_ffmpeg:
        _download_and_extract_ffmpeg(bin_dir, lambda msg, pct: emit(2, s2, msg, pct), cancel)
    if need_deno:
        _download_and_extract_deno(bin_dir, lambda msg, pct: emit(2, s2, msg, pct), cancel)

    emit(3, s3, "正在重新驗證下載與轉檔元件...", 84)
    final = check_versions(cancel)
    if final["yt-dlp.exe"] is None and ytdlp_folder.is_installed() and ytdlp_folder.discard_current(cancel):
        final = check_versions(cancel)  # the single file that was just installed
    fill_report(report, final)

    missing_items = []
    if not report.ytdlp_ok:
        missing_items.append("下載引擎 yt-dlp.exe")
    if not report.ffmpeg_ok or not report.ffprobe_ok:
        missing_items.append("音樂轉檔元件 FFmpeg / FFprobe")
    if not report.downloads_writable:
        missing_items.append(f"無法寫入下載資料夾 ({target_downloads})")

    report.ok = not missing_items
    if missing_items:
        report.error_message = (
            "環境檢查未通過，缺少或無法驗證：\n• "
            + "\n• ".join(missing_items)
            + "\n\n請確認網路連線正常後點選「重試檢查」。"
        )
        emit(3, s3, f"二次檢查失敗：{', '.join(missing_items)}", 100)
    else:
        emit(
            3,
            s3,
            f"二次檢查全部通過！yt-dlp={report.ytdlp_version}, "
            f"FFmpeg={report.ffmpeg_version or 'OK'}, "
            f"Deno={'OK' if report.deno_ok else '略過'}",
            100,
        )
    log_report(report, time.perf_counter() - bootstrap_started)
    return report


def ffmpeg_version_from(line: Optional[str]) -> str:
    parts = (line or "").split()
    return parts[2] if len(parts) >= 3 else (line or "")


def fill_report(report: BootstrapReport, versions: Dict[str, Optional[str]]) -> None:
    """Copy the version lines of check_versions() into a report."""
    report.identities = dict(getattr(versions, "identities", {}))
    report.ytdlp_version = versions.get("yt-dlp.exe") or ""
    report.ytdlp_ok = versions.get("yt-dlp.exe") is not None
    report.ffmpeg_version = ffmpeg_version_from(versions.get("ffmpeg.exe"))
    report.ffmpeg_ok = versions.get("ffmpeg.exe") is not None
    report.ffprobe_ok = versions.get("ffprobe.exe") is not None
    report.deno_version = versions.get("deno.exe") or ""
    report.deno_ok = versions.get("deno.exe") is not None


def log_report(report: BootstrapReport, seconds: float) -> None:
    bin_dir = get_bin_dir()
    sizes = {
        name: (path.stat().st_size if path.exists() else 0)
        for name, path in ((n, ytdlp_path() if n == "yt-dlp.exe" else bin_dir / n) for n in ENGINE_FILES)
    }
    logger.info(
        "[BOOTSTRAP] 摘要: ok=%s | elapsed=%dms | ytdlp=%s (latest=%s, updated=%s, size=%sB) | "
        "ffmpeg=%s (ffprobe=%s, size=%sB/%sB) | deno=%s (size=%sB) | writable=(data=%s, logs=%s, dl=%s)",
        report.ok,
        int(seconds * 1000),
        report.ytdlp_version or "none",
        report.ytdlp_latest or "offline",
        report.ytdlp_updated,
        sizes["yt-dlp.exe"],
        report.ffmpeg_version or "none",
        report.ffprobe_ok,
        sizes["ffmpeg.exe"],
        sizes["ffprobe.exe"],
        report.deno_version or "none",
        sizes["deno.exe"],
        report.data_writable,
        report.logs_writable,
        report.downloads_writable,
    )


def describe_versions(versions: Dict[str, Optional[str]]) -> Dict[str, str]:
    """Status strings of the engines for the Settings page and the diagnostic report."""
    ffmpeg = ffmpeg_version_from(versions.get("ffmpeg.exe"))[:30]
    ffmpeg_ok = versions.get("ffmpeg.exe") is not None and versions.get("ffprobe.exe") is not None
    deno = (versions.get("deno.exe") or "").split()
    return {
        "bin_dir": str(get_bin_dir()),
        "ytdlp": versions.get("yt-dlp.exe") or "未安裝或損壞",
        "ffmpeg": f"{ffmpeg} (正常)" if ffmpeg_ok else "未安裝或損壞",
        "deno": deno[1] if len(deno) >= 2 else (versions.get("deno.exe") or "未安裝（不影響一般使用）"),
    }


def get_engine_status() -> Dict[str, str]:
    """Run every engine once and describe it. Takes seconds: never call it on the main thread."""
    return describe_versions(check_versions())
