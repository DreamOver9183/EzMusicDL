# -*- coding: utf-8 -*-
"""
Desktop Shell Actions - Safe OS shell interactions for EasyMusicDL.
Handles file and folder opening and explorer selection without shell=True.
"""

import os
from pathlib import Path
import subprocess
from typing import Tuple, Union


def reveal_file(path: Union[str, Path, None]) -> Tuple[bool, str]:
    """
    Reveal a file in Windows Explorer with file selected.
    If the file is missing but its parent folder exists, opens the parent folder instead.
    Returns (success, message).
    """
    if not path:
        return (False, "找不到檔案或資料夾")

    try:
        p = Path(path)
    except Exception as exc:
        return (False, str(exc))

    try:
        if p.exists():
            if p.is_dir():
                if hasattr(os, "startfile"):
                    os.startfile(str(p))
                else:
                    subprocess.Popen(["explorer", str(p)])
                return (True, "")
            else:
                subprocess.Popen(["explorer", "/select,", str(p)])
                return (True, "")

        parent = p.parent
        if parent.exists() and parent.is_dir():
            if hasattr(os, "startfile"):
                os.startfile(str(parent))
            else:
                subprocess.Popen(["explorer", str(parent)])
            return (True, "找不到檔案，已開啟所在資料夾")

        return (False, "找不到檔案或資料夾")
    except OSError as exc:
        return (False, str(exc))


def open_folder(path: Union[str, Path, None]) -> Tuple[bool, str]:
    """
    Open a directory in the default file manager.
    Returns (success, message).
    """
    if not path:
        return (False, "找不到檔案或資料夾")

    try:
        p = Path(path)
    except Exception as exc:
        return (False, str(exc))

    if not p.exists() or not p.is_dir():
        return (False, "找不到檔案或資料夾")

    try:
        if hasattr(os, "startfile"):
            os.startfile(str(p))
        else:
            subprocess.Popen(["explorer", str(p)])
        return (True, "")
    except OSError as exc:
        return (False, str(exc))


def open_file(path: Union[str, Path, None]) -> Tuple[bool, str]:
    """
    Open a file with its associated system application.
    Returns (success, message).
    """
    if not path:
        return (False, "找不到檔案或資料夾")

    try:
        p = Path(path)
    except Exception as exc:
        return (False, str(exc))

    if not p.exists() or p.is_dir():
        return (False, "找不到檔案或資料夾")

    try:
        if hasattr(os, "startfile"):
            os.startfile(str(p))
        else:
            subprocess.Popen(["explorer", str(p)])
        return (True, "")
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1155 or "association" in str(exc).lower():
            return (False, "找不到可開啟這個檔案的程式")
        msg = str(exc).strip()
        return (False, msg or "找不到可開啟這個檔案的程式")
