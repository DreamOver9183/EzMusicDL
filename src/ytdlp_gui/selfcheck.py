# -*- coding: utf-8 -*-
"""
Window self-check (--ui-selfcheck <report.json>) for verifying a packaged build.

Opens the real window on an empty temporary folder, shows every page, checks that the named
widgets are visible and exits. It cannot reach the network, start processes, download, read
cookies or the clipboard, or touch the data, music and settings of the user.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List

PAGE_SECONDS = 0.8


def _forbid(calls: List[str], name: str):
    def guard(*args, **kwargs):
        calls.append(name)
        raise RuntimeError(f"self-check: {name} is not allowed")

    return guard


def _block_side_effects(calls: List[str]) -> None:
    import tkinter
    import webbrowser
    from tkinter import filedialog, messagebox

    from ytdlp_gui.core.cookie_manager import CookieManager
    from ytdlp_gui.core.download_manager import DownloadManager
    from ytdlp_gui.core.engine_service import EngineService
    from ytdlp_gui.core.update_checker import UpdateChecker

    targets: List[Any] = [
        (socket.socket, "connect"),
        (socket.socket, "connect_ex"),
        (socket, "create_connection"),
        (socket, "getaddrinfo"),
        (subprocess, "Popen"),
        (os, "startfile"),
        (webbrowser, "open"),
        (messagebox, "askyesno"),
        (messagebox, "showerror"),
        (messagebox, "showinfo"),
        (messagebox, "showwarning"),
        (filedialog, "askdirectory"),
        (tkinter.Misc, "clipboard_clear"),
        (tkinter.Misc, "clipboard_append"),
    ]
    for owner, name in targets:
        assert hasattr(owner, name), name
        setattr(owner, name, _forbid(calls, name))

    for owner, name, value in (
        (tkinter.Misc, "clipboard_get", lambda self, **kw: ""),
        (CookieManager, "_get_cookie_file_paths", lambda self: []),
        (DownloadManager, "start", lambda self: None),
        (DownloadManager, "_process_queue", lambda self: None),
        (UpdateChecker, "check", lambda self, force=False: {"available": False}),
        (EngineService, "_launch", lambda self: None),
    ):
        assert hasattr(owner, name), name
        setattr(owner, name, value)


def _spin(root: Any, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.01)


def _check_pages(report: Dict[str, Any]) -> None:
    from ytdlp_gui.core.binary_manager import BootstrapReport
    from ytdlp_gui.gui.main_window import YTDLPGUIApp

    started = time.perf_counter()
    app = YTDLPGUIApp(bootstrap_report=BootstrapReport(ok=True, ytdlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True, deno_ok=True))
    # Tk prints these and goes on; here they are failures
    app.root.report_callback_exception = lambda *exc: report["callback_errors"].append(
        "".join(traceback.format_exception(*exc))
    )
    app.root.update()
    report["window_seconds"] = round(time.perf_counter() - started, 2)
    try:
        for page in YTDLPGUIApp.PAGE_KEYS:
            app.show_page(page)
            _spin(app.root, PAGE_SECONDS)
            hidden = [name for name, widget in app.get_smoke_targets(page).items() if not widget.winfo_ismapped()]
            report["pages"][page] = hidden
    finally:
        app.on_closing()


def run_ui_selfcheck(report_path: str) -> int:
    """Return 0 when every page showed all of its named widgets and nothing forbidden was attempted."""
    from ytdlp_gui import __version__
    from ytdlp_gui.utils import paths

    target = Path(report_path).resolve()
    report: Dict[str, Any] = {
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "sys_path": list(sys.path),
        "pages": {},
        "forbidden": [],
        "callback_errors": [],
        "error": "",
    }
    try:
        # Never overwrite anything: the report must be a new file
        out = open(target, "x", encoding="utf-8")
    except OSError:
        return 2  # an uncaught error would open a dialog in a packaged build
    with out:
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory(prefix="ezdl_selfcheck_", ignore_cleanup_errors=True) as folder:
            try:
                paths.set_isolated_root(Path(folder))
                os.chdir(folder)
                _block_side_effects(report["forbidden"])
                _check_pages(report)
            except Exception:
                report["error"] = traceback.format_exc()
            finally:
                import logging

                logging.shutdown()
                os.chdir(old_cwd)
        report["ok"] = bool(report["pages"]) and not (
            report["error"] or report["forbidden"] or report["callback_errors"] or any(report["pages"].values())
        )
        json.dump(report, out, ensure_ascii=False, indent=1)
    return 0 if report["ok"] else 1
