# -*- coding: utf-8 -*-
"""
Move one file to the Windows recycle bin, or refuse. There is no way to delete a file for good here.

Windows itself silently deletes for good where there is no recycle bin (network and removable drives,
bin switched off, file larger than the bin). Those cases are recognised beforehand and refused; should
one be missed, Windows is told to ask the user instead of going ahead.
"""

import ctypes
import logging
import os
import stat
from pathlib import Path
from typing import Any, Optional, Tuple

logger = logging.getLogger(__name__)

MSG_GONE = "找不到檔案，可能已被移動或刪除"
MSG_CHANGED = "檔案和清單上的不同，請重新整理後再試"
MSG_NOT_A_FILE = "這不是一般檔案，無法移到資源回收筒"
MSG_NO_BIN = "這個位置沒有資源回收筒，為避免永久刪除，沒有移動檔案"
MSG_BIN_OFF = "這個磁碟的資源回收筒已停用，為避免永久刪除，沒有移動檔案"
MSG_TOO_LARGE = "檔案比資源回收筒的容量大，為避免永久刪除，沒有移動檔案"
MSG_CLOUD = "這首歌由雲端硬碟管理，無法確定會進資源回收筒，沒有移動檔案"
MSG_LOCKED = "檔案正在使用中，請先關閉播放它的程式"
MSG_CANCELLED = "已取消，沒有移動檔案"
MSG_FAILED = "無法移到資源回收筒"

_DRIVE_FIXED = 3
_FO_DELETE = 3
# No progress or error windows; undo (recycle bin) on; and a warning by Windows if it would delete for good
_FLAGS = 0x0010 | 0x0040 | 0x0400 | 0x4000  # NOCONFIRMATION, ALLOWUNDO, NOERRORUI, WANTNUKEWARNING
_MAX_PATH = 259
# A file of a cloud drive that is not on this computer does not go to the recycle bin. Reparse points,
# offline, recall on open, recall on data access.
_CLOUD = 0x400 | 0x1000 | 0x40000 | 0x400000
_BITBUCKET = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume"
_POLICIES = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


class _NotCertain(Exception):
    """A setting that decides whether files go to the bin could not be read."""


def _file_list(path: Path) -> Any:
    """What Windows expects: the path, its end, and the end of the list. Reading on would mean other files."""
    text = str(path)
    units = len(text.encode("utf-16-le")) // ctypes.sizeof(ctypes.c_wchar) if os.name == "nt" else len(text)
    return ctypes.create_unicode_buffer(text, units + 2)


class WindowsShell:
    """The calls into Windows, separate so that the rules can be tested without moving anything."""

    def drive_root(self, path: Path) -> str:
        buffer = ctypes.create_unicode_buffer(512)
        ok = ctypes.windll.kernel32.GetVolumePathNameW(str(path), buffer, len(buffer))
        return buffer.value if ok else ""

    def drive_type(self, root: str) -> int:
        return int(ctypes.windll.kernel32.GetDriveTypeW(root))

    def has_bin(self, root: str) -> bool:
        info = _SHQUERYRBINFO(cbSize=ctypes.sizeof(_SHQUERYRBINFO))
        return ctypes.windll.shell32.SHQueryRecycleBinW(root, ctypes.byref(info)) == 0

    def volume_guid(self, root: str) -> str:
        buffer = ctypes.create_unicode_buffer(128)
        ok = ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, buffer, len(buffer))
        start, end = buffer.value.find("{"), buffer.value.find("}")
        return buffer.value[start : end + 1] if ok and 0 <= start < end else ""

    def setting(self, key: str, name: str) -> Optional[int]:
        import winreg

        found = []
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, name)
            except FileNotFoundError:
                continue
            except OSError as e:
                raise _NotCertain(name) from e
            if not isinstance(value, int):
                raise _NotCertain(name)
            found.append(value)
        if not found:
            return None
        # Where both say something, what is more careful counts
        return min(found) if name == "MaxCapacity" else max(found)

    def recycle(self, path: Path) -> Tuple[int, bool]:
        """(error code of Windows, whether something was aborted)"""
        files = _file_list(path)
        operation = _SHFILEOPSTRUCTW(wFunc=_FO_DELETE, pFrom=ctypes.cast(files, ctypes.c_wchar_p), fFlags=_FLAGS)
        code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        return int(code), bool(operation.fAnyOperationsAborted)


def _refusal(path: Path, size: int, shell: Any) -> str:
    text = str(path)
    if len(text.encode("utf-16-le", "surrogatepass")) // 2 > _MAX_PATH or text.startswith("\\\\") or any(c in text for c in "*?\0"):
        return MSG_NO_BIN
    if any(part[-1:] in (".", " ") for part in path.parts[1:]):
        return MSG_NOT_A_FILE  # Windows drops these characters, which names another folder or file
    root = shell.drive_root(path)
    if not root or shell.drive_type(root) != _DRIVE_FIXED or not shell.has_bin(root):
        return MSG_NO_BIN
    if shell.setting(_POLICIES, "NoRecycleFiles"):
        return MSG_BIN_OFF
    guid = shell.volume_guid(root)
    if not guid:
        return MSG_NO_BIN
    if shell.setting(rf"{_BITBUCKET}\{guid}", "NukeOnDelete"):
        return MSG_BIN_OFF
    capacity = shell.setting(rf"{_BITBUCKET}\{guid}", "MaxCapacity")
    if capacity is not None and size > capacity * 1024 * 1024:
        return MSG_TOO_LARGE
    return ""


def move_to_recycle_bin(path: Any, size: int, mtime: float, shell: Optional[Any] = None) -> Tuple[bool, str]:
    """
    Move exactly this file: same path, size and time as in the list, an ordinary file and not a link.
    Returns (moved, message for the user). Never raises.
    """
    try:
        target = Path(path)
        if os.name != "nt" and shell is None:
            return False, MSG_NO_BIN
        if not target.is_absolute() or ".." in target.parts:
            return False, MSG_NOT_A_FILE
        try:
            info = os.lstat(target)
        except FileNotFoundError:
            return False, MSG_GONE
        if not stat.S_ISREG(info.st_mode):
            return False, MSG_NOT_A_FILE
        if getattr(info, "st_file_attributes", 0) & _CLOUD:
            return False, MSG_CLOUD
        if info.st_size != size or abs(info.st_mtime - mtime) > 1e-6:
            return False, MSG_CHANGED

        shell = shell or WindowsShell()
        refusal = _refusal(target, info.st_size, shell)
        if refusal:
            return False, refusal
        code, aborted = shell.recycle(target)
        if not os.path.lexists(target):
            return True, ""
        if aborted:
            return False, MSG_CANCELLED
        logger.warning("移到資源回收筒失敗: code=%s", code)
        return False, MSG_LOCKED if code in (32, 33, 0x20, 0x21) else MSG_FAILED
    except _NotCertain as e:
        logger.warning("無法確認資源回收筒的設定: %s", e)
        return False, MSG_NO_BIN
    except PermissionError:
        return False, MSG_LOCKED
    except Exception as e:
        logger.error("移到資源回收筒失敗: %s", type(e).__name__)
        return False, MSG_FAILED
