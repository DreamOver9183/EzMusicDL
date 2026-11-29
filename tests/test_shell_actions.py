# -*- coding: utf-8 -*-
"""
Tests for desktop shell actions (reveal_file, open_folder, open_file).
Fully isolated offline unit tests mocking subprocess and os.startfile.
"""

import os
from pathlib import Path
import subprocess
from unittest.mock import MagicMock, patch
import pytest

from ytdlp_gui.utils.shell_actions import open_file, open_folder, reveal_file


def test_reveal_file_exists(tmp_path):
    """File exists: launches explorer /select, with exact path without shell=True."""
    target_file = tmp_path / "測試 歌曲 folder" / "測試 歌曲.mp3"
    target_file.parent.mkdir(parents=True, exist_ok=True)
    target_file.write_bytes(b"DATA")

    with patch("subprocess.Popen") as mock_popen, patch("os.startfile", create=True) as mock_startfile:
        ok, msg = reveal_file(target_file)
        assert ok is True
        assert msg == ""
        mock_popen.assert_called_once_with(["explorer", "/select,", str(target_file)])
        mock_startfile.assert_not_called()


def test_reveal_file_existing_directory_opens_directory_itself(tmp_path):
    """When reveal_file receives an existing directory, opens the directory itself directly."""
    target_dir = tmp_path / "下載資料夾"
    target_dir.mkdir(parents=True, exist_ok=True)

    with patch("subprocess.Popen") as mock_popen, patch("os.startfile", create=True) as mock_startfile:
        ok, msg = reveal_file(target_dir)
        assert ok is True
        assert msg == ""
        mock_startfile.assert_called_once_with(str(target_dir))
        mock_popen.assert_not_called()


def test_reveal_file_missing_parent_exists(tmp_path):
    """File missing but parent exists: opens parent folder via os.startfile."""
    parent_dir = tmp_path / "我的 下載 資料夾"
    parent_dir.mkdir(parents=True, exist_ok=True)
    missing_file = parent_dir / "不存在的 音樂.mp3"

    with patch("subprocess.Popen") as mock_popen, patch("os.startfile", create=True) as mock_startfile:
        ok, msg = reveal_file(missing_file)
        assert ok is True
        assert msg == "找不到檔案，已開啟所在資料夾"
        mock_startfile.assert_called_once_with(str(parent_dir))
        mock_popen.assert_not_called()


def test_reveal_file_neither_exists(tmp_path):
    """Neither file nor parent folder exists: returns (False, '找不到檔案或資料夾')."""
    nonexistent = tmp_path / "不存在資料夾" / "不存在檔案.mp3"

    with patch("subprocess.Popen") as mock_popen, patch("os.startfile", create=True) as mock_startfile:
        ok, msg = reveal_file(nonexistent)
        assert ok is False
        assert msg == "找不到檔案或資料夾"
        mock_popen.assert_not_called()
        mock_startfile.assert_not_called()


def test_reveal_file_oserror(tmp_path):
    """OSError during reveal is captured gracefully."""
    target_file = tmp_path / "test.mp3"
    target_file.touch()

    with patch("subprocess.Popen", side_effect=OSError("存取被拒")):
        ok, msg = reveal_file(target_file)
        assert ok is False
        assert "存取被拒" in msg


def test_open_folder_success(tmp_path):
    """Existing directory is opened via os.startfile."""
    target_dir = tmp_path / "音樂 資料夾"
    target_dir.mkdir()

    with patch("os.startfile", create=True) as mock_startfile:
        ok, msg = open_folder(target_dir)
        assert ok is True
        assert msg == ""
        mock_startfile.assert_called_once_with(str(target_dir))


def test_open_folder_missing(tmp_path):
    """Nonexistent directory returns failure message."""
    missing_dir = tmp_path / "不存在"

    with patch("os.startfile", create=True) as mock_startfile:
        ok, msg = open_folder(missing_dir)
        assert ok is False
        assert msg == "找不到檔案或資料夾"
        mock_startfile.assert_not_called()


def test_open_folder_oserror(tmp_path):
    """OSError opening folder is returned in message."""
    target_dir = tmp_path / "dir"
    target_dir.mkdir()

    with patch("os.startfile", create=True, side_effect=OSError("檔案系統錯誤")):
        ok, msg = open_folder(target_dir)
        assert ok is False
        assert "檔案系統錯誤" in msg


def test_open_file_success(tmp_path):
    """Existing file is opened via os.startfile."""
    target_file = tmp_path / "測試 檔案.mp3"
    target_file.touch()

    with patch("os.startfile", create=True) as mock_startfile:
        ok, msg = open_file(target_file)
        assert ok is True
        assert msg == ""
        mock_startfile.assert_called_once_with(str(target_file))


def test_open_file_no_association(tmp_path):
    """Missing file association OSError returns Traditional Chinese explanation."""
    target_file = tmp_path / "test.xyz"
    target_file.touch()

    err = OSError("No application is associated with the specified file for this operation")
    err.winerror = 1155

    with patch("os.startfile", create=True, side_effect=err):
        ok, msg = open_file(target_file)
        assert ok is False
        assert msg == "找不到可開啟這個檔案的程式"


def test_open_file_missing(tmp_path):
    """Nonexistent file returns failure message."""
    missing_file = tmp_path / "missing.mp3"

    with patch("os.startfile", create=True) as mock_startfile:
        ok, msg = open_file(missing_file)
        assert ok is False
        assert msg == "找不到檔案或資料夾"
        mock_startfile.assert_not_called()
