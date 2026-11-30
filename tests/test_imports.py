# -*- coding: utf-8 -*-
"""
Module import verification for ytdlp_gui (M11b):
Uses pkgutil.walk_packages to import all modules under ytdlp_gui,
asserts reasonable module count, checks presence of known key modules,
and verifies that importing does not instantiate a Tk root window.
"""

import importlib
import pkgutil
import sys
import tkinter as tk
from pathlib import Path
import pytest

import ytdlp_gui


def test_walk_packages_imports_all_modules_without_tk_root():
    """Verify all modules under ytdlp_gui import cleanly without instantiating Tk root."""
    root_before = getattr(tk, "_default_root", None)
    assert root_before is None, "Tk default root was already instantiated before test"

    imported = []
    for _, name, _ in pkgutil.walk_packages(
        path=ytdlp_gui.__path__,
        prefix=f"{ytdlp_gui.__name__}.",
    ):
        mod = importlib.import_module(name)
        assert mod is not None, f"Module {name} imported as None"
        imported.append(name)

    # 1. Assert module count is reasonable (active modules/packages)
    assert len(imported) >= 20, f"Expected >= 20 modules, found {len(imported)}: {imported}"

    # 2. Assert known key modules are present
    known_expected = [
        "ytdlp_gui.main",
        "ytdlp_gui.core",
        "ytdlp_gui.core.audio_formats",
        "ytdlp_gui.core.binary_manager",
        "ytdlp_gui.core.cookie_manager",
        "ytdlp_gui.core.cookie_status",
        "ytdlp_gui.core.download_manager",
        "ytdlp_gui.core.history_manager",
        "ytdlp_gui.core.info_fetcher",
        "ytdlp_gui.core.input_classifier",
        "ytdlp_gui.core.process_tracker",
        "ytdlp_gui.core.settings_manager",
        "ytdlp_gui.core.task_files",
        "ytdlp_gui.core.update_checker",
        "ytdlp_gui.core.ytdlp_wrapper",
        "ytdlp_gui.gui",
        "ytdlp_gui.gui.icons",
        "ytdlp_gui.gui.library_controller",
        "ytdlp_gui.gui.library_model",
        "ytdlp_gui.gui.main_window",
        "ytdlp_gui.gui.queue_view_model",
        "ytdlp_gui.gui.settings_controller",
        "ytdlp_gui.gui.theme",
        "ytdlp_gui.gui.thumbnail_loader",
        "ytdlp_gui.gui.ui_event_bridge",
        "ytdlp_gui.gui.window_geometry",
        "ytdlp_gui.gui.workbench_controller",
        "ytdlp_gui.gui.components",
        "ytdlp_gui.gui.components.batch_dialog",
        "ytdlp_gui.gui.components.my_music_view",
        "ytdlp_gui.gui.components.parser_workbench_view",
        "ytdlp_gui.gui.components.queue_card",
        "ytdlp_gui.gui.components.queue_panel",
        "ytdlp_gui.gui.components.queue_view",
        "ytdlp_gui.gui.components.settings_view",
        "ytdlp_gui.gui.components.sidebar_nav",
        "ytdlp_gui.gui.components.status_bar",
        "ytdlp_gui.utils",
        "ytdlp_gui.utils.error_translations",
        "ytdlp_gui.utils.logger",
        "ytdlp_gui.utils.notifications",
        "ytdlp_gui.utils.paths",
        "ytdlp_gui.utils.shell_actions",
    ]
    for km in known_expected:
        assert km in imported, f"Expected known module {km} was not discovered by walk_packages"

    # 3. Assert no Tk root window was created
    root_after = getattr(tk, "_default_root", None)
    assert root_after is None, "Importing ytdlp_gui modules unexpectedly instantiated a Tk root window"
