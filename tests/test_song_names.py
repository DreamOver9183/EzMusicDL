# -*- coding: utf-8 -*-
"""File and folder names, title suggestions, changed titles, playlist folders and numbers (M25, M26)."""

import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from ytdlp_gui.core import file_names, ytdlp_wrapper
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.file_names import MAX_NAME, final_stem, sanitize_name
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.core.task_files import is_link, move_to_output
from ytdlp_gui.core.title_cleaner import clean_channel, suggest
from ytdlp_gui.core.ytdlp_wrapper import PlaylistResult, metadata_args
from ytdlp_gui.gui.workbench_controller import WorkbenchController

URL = "https://www.youtube.com/watch?v=abcdefghijk"


def wait_for(condition, seconds=15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


# ---- names ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("夜曲", "夜曲"),
        ('a<b>c:d"e/f\\g|h?i*j', "a＜b＞c：d＂e⧸f⧹g｜h？i＊j"),
        ("..", "未命名"),
        (".", "未命名"),
        ("", "未命名"),
        ("   ", "未命名"),
        ("../../evil", "⧸..⧸evil"),
        ("..\\..\\evil", "⧹..⧹evil"),
        ("name. . .", "name"),
        (" .hidden", "hidden"),
        ("a\nb\tc\x00d\x1f", "abcd"),
        ("CON", "_CON"),
        ("con", "_con"),
        ("nul.mp3", "_nul.mp3"),
        ("COM1", "_COM1"),
        ("lpt9.txt", "_lpt9.txt"),
        ("COM10", "COM10"),
        ("console", "console"),
        ("C:", "C："),
        ("song\u202e3pm.exe", "song3pm.exe"),
        ("a\u200bb\ufeffc", "abc"),
        ("a\u061cb\u180ec\u2060d\u00ade\U000e0041f", "abcdef"),
        ("e\u0301", "é"),
        ("a   b", "a b"),
        ("100% %(title)s", "100% %(title)s"),
        ("\ud800x", "x"),
        (None, "未命名"),
        (5, "5"),
    ],
)
def test_sanitize(text, expected):
    assert sanitize_name(text) == expected


@pytest.mark.parametrize("text", ["x" * 1000, "很" * 1000, "\U0001F3B5" * 1000, "a." * 500, "a " * 500])
def test_length_is_limited_in_the_units_windows_counts(text):
    name = sanitize_name(text)
    assert len(name.encode("utf-16-le")) // 2 <= MAX_NAME
    assert not name.endswith((".", " ")) and "\ufffd" not in name
    name.encode("utf-8")


@pytest.mark.parametrize("text", ["..", "CON", "a/b", "a\\b", "C:\\x", "x" * 400, "trailing. ", "\u202e", "nul", "* ?", "\U0001F3B5"])
def test_every_name_can_be_created_and_stays_in_its_folder(tmp_path, text):
    base = tmp_path / "base"
    base.mkdir()
    folder = base / sanitize_name(text, limit=40)
    folder.mkdir()
    (folder / (sanitize_name(text, limit=40) + ".mp3")).write_bytes(b"x")
    assert folder.resolve().parent == base.resolve()
    assert [p.name for p in base.iterdir()] == [folder.name], "Windows changed the name"
    assert {p.name for p in tmp_path.iterdir()} == {"base", "app_root", "downloads"}


def test_name_of_yt_dlp_is_kept_unless_something_was_changed():
    assert final_stem("original", "C:\\m", ".mp3") is None
    assert final_stem("original", "C:\\m", ".mp3", title="new: name") == "new： name"
    assert final_stem("original", "C:\\m", ".mp3", track_number=7) == "07 - original"
    assert final_stem("original", "C:\\m", ".mp3", "t", 7, 3) == "007 - t"
    assert final_stem("original", "C:\\m", ".mp3", "t", 1234, 2) == "1234 - t"


@pytest.mark.parametrize("folder_length", [10, 100, 180, 230, 400])
@pytest.mark.parametrize("text", ["很長的歌名" * 60, "\U0001F3B5" * 200])
def test_room_for_the_number_is_left_below_the_path_limit(folder_length, text):
    folder = "C:\\" + "f" * (folder_length - 3)
    stem = final_stem("o", folder, ".opus", title=text, track_number=5)
    total = len(folder) + 1 + len(stem.encode("utf-16-le")) // 2 + len(" (999)") + len(".opus")
    assert total <= 259 or len(stem) <= file_names._MIN_NAME
    assert stem.startswith("05 - ")


@pytest.mark.parametrize("stem", ["..", "a/b", "a\\b", "C:x", "/x", "\\x"])
def test_moving_refuses_anything_but_a_plain_name(tmp_path, stem):
    source = tmp_path / "in" / "a.mp3"
    source.parent.mkdir()
    source.write_bytes(b"x")
    out = tmp_path / "out" / "deep"
    out.mkdir(parents=True)
    before = sorted(str(p) for p in tmp_path.rglob("*"))
    if stem == "..":
        # "...mp3" is an ordinary name for Windows; it must at least stay inside
        assert move_to_output(source, out, stem).parent == out.resolve()
        return
    with pytest.raises(ValueError):
        move_to_output(source, out, stem)
    assert sorted(str(p) for p in tmp_path.rglob("*")) == before


def test_moving_with_a_name_never_overwrites(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "name.mp3").write_bytes(b"mine")
    source = tmp_path / "x.mp3"
    source.write_bytes(b"new")
    assert move_to_output(source, out, "name").name == "name (2).mp3"
    assert (out / "name.mp3").read_bytes() == b"mine"


# ---- suggestions ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title, uploader, expected",
    [
        ("Adele - Hello (Official Music Video)", "AdeleVEVO", ("Hello", "Adele")),
        ("Adele - Hello (Live at the NRJ Awards)", "", ("Hello (Live at the NRJ Awards)", "Adele")),
        ("周杰倫 Jay Chou【夜曲 Nocturne】-Official Music Video", "", ("夜曲 Nocturne", "周杰倫 Jay Chou")),
        ("五月天 Mayday【 派對動物 Party Animal 】Official Music Video", "", ("派對動物 Party Animal", "五月天 Mayday")),
        ("YOASOBI「アイドル」 Official Music Video", "", ("アイドル", "YOASOBI")),
        ("歌手《歌名》(Live)", "", ("歌名 (Live)", "歌手")),
        ("歌手「歌名《副題》」", "", ("歌名《副題》", "歌手")),  # the outer brackets count
        ("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "", ("Never Gonna Give You Up (4K Remaster)", "Rick Astley")),
        ("茄子蛋 EggPlantEgg - 浪子回頭 Back Here Again (Official Music Video)", "", ("浪子回頭 Back Here Again", "茄子蛋 EggPlantEgg")),
        ("A-ha - Take On Me", "", ("Take On Me", "A-ha")),
        ("Song (feat. X) [Official Audio]", "", ("Song (feat. X)", "")),
        ("Song | Official Video", "", ("Song", "")),
        ("Song - MV", "", ("Song", "")),
        ("Hello", "Adele - Topic", ("Hello", "Adele")),
        # Nothing recognised: unchanged
        ("Video Killed the Radio Star", "", ("Video Killed the Radio Star", "")),
        ("Full Moon", "", ("Full Moon", "")),
        ("Music Video", "", ("Music Video", "")),
        ("official", "", ("official", "")),
        ("小幸運 - 田馥甄 - 我的少女時代", "", ("小幸運 - 田馥甄 - 我的少女時代", "")),
        ("Hello", "Some Fan Channel", ("Hello", "")),
        ("【】", "", ("【】", "")),
        ("", "", ("", "")),
        ("(Official Video)", "", ("(Official Video)", "")),
    ],
)
def test_suggestions(title, uploader, expected):
    assert tuple(suggest(title, uploader)) == expected


@pytest.mark.parametrize("word", ["Live", "Remix", "Cover", "Acoustic", "Instrumental", "現場版", "翻唱", "feat. X", "Remastered 2011"])
def test_what_says_something_about_the_version_is_kept(word):
    assert word in suggest(f"Artist - Song ({word})", "").title


@pytest.mark.parametrize("text", ["A " + "完整版" * 32 + "x", "A " + "ver." * 24 + "x", "A (" + "歌詞版" * 60 + "x)", "video" * 40 + "x"])
def test_title_cannot_keep_the_program_busy(text):
    started = time.monotonic()
    suggest(text, text)
    assert time.monotonic() - started < 1


@pytest.mark.parametrize(
    "text, noise",
    [
        ("Official Video", True), ("official m/v", True), ("完整版", True), ("Ver.", True), ("Color Coded Lyrics", True),
        ("動態歌詞版", True), ("[4K] HD", False), ("4K / HD", True), ("color", False), ("color coded", True), ("ColorCoded", True), ("videos", False), ("live video", False),
        ("...", False), ("", False), ("video" * 100, False),
    ],
)
def test_noise(text, noise):
    from ytdlp_gui.core.title_cleaner import _is_noise

    assert _is_noise(text) is noise


@pytest.mark.parametrize("number", range(9))
def test_odd_titles_are_handled_quickly(number):
    text = ODD_TITLES[number]
    started = time.monotonic()
    suggestion = suggest(text, text)
    assert time.monotonic() - started < 2
    assert isinstance(suggestion.title, str)


ODD_TITLES = ("(" * 3000, "a - " * 1000, "【" * 1000 + "】" * 1000, "official " * 2000, "x" * 50000, "| " * 3000, "\x00\x01", "-", "－－－")


@pytest.mark.parametrize("name, expected", [("Adele - Topic", "Adele"), ("AdeleVEVO", "Adele"), ("五月天官方頻道", "五月天"), ("Topic", "Topic"), ("VEVO", "VEVO"), ("", "")])
def test_channel_names(name, expected):
    assert clean_channel(name) == expected


# ---- tags -------------------------------------------------------------------------------------------------------


def test_no_options_without_text():
    assert metadata_args(title="", artist="", track="") == [] and metadata_args(title=None) == []
    assert metadata_args(title="\n\x00 ") == []


def test_text_cannot_become_a_template_or_an_option():
    [option, value] = metadata_args(title="%(id)s :-o x=--exec")
    assert option == "--parse-metadata" and value == "pre_process:=%%(id)s \\:-o x=--exec=:=(?P<meta_title>.+)="
    assert metadata_args(**{"bad name": "x", "TITLE": "x"}) == []


# ---- adding and downloading ------------------------------------------------------------------------------------------


@pytest.fixture
def settings():
    return SettingsManager()


@pytest.fixture
def manager(settings, monkeypatch):
    m = DownloadManager(settings)
    monkeypatch.setattr(m.info_fetcher, "submit", lambda i: None)
    m.calls = []

    def download(url, output, spec, extra_args=None, progress_callback=None, **kwargs):
        m.calls.append(list(extra_args))
        home = Path(next(a for a in extra_args if a.startswith("home:"))[5:])
        (home / "As on YouTube.mp3").write_bytes(b"music")
        progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(home / "As on YouTube.mp3"), "cover_embedded": True})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", download)
    yield m
    m.stop_all_downloads()


def run(manager, entry, **kwargs):
    [item_id] = manager.add_entries([{"url": URL, "title": "Original", **entry}], audio_format="mp3_320", embed_thumbnail=False, **kwargs)
    item = manager.get_download_item(item_id)
    assert wait_for(lambda: item_id not in manager.active_downloads)
    return item


def tags(call):
    return [call[i + 1] for i, a in enumerate(call) if a == "--parse-metadata"]


def test_unchanged_song_is_downloaded_exactly_as_before(manager):
    item = run(manager, {})
    assert Path(item.saved_filepath).name == "As on YouTube.mp3" and tags(manager.calls[0]) == []
    assert (item.custom_title, item.custom_artist, item.track_number, item.subfolder) == ("", "", 0, "")


def test_changed_title_and_artist_reach_file_name_and_tags(manager):
    item = run(manager, {"custom_title": "新歌名: A/B", "custom_artist": "演出者"})
    assert Path(item.saved_filepath).name == "新歌名： A⧸B.mp3" and item.title == "新歌名: A/B"
    assert tags(manager.calls[0]) == ["pre_process:=新歌名\\: A/B=:=(?P<meta_title>.+)=", "pre_process:=演出者=:=(?P<meta_artist>.+)="]


def test_text_of_the_user_is_not_in_the_output_template(manager, monkeypatch):
    seen = []
    real = ytdlp_wrapper.download
    monkeypatch.setattr(ytdlp_wrapper, "download", lambda url, output, *a, **k: (seen.append(output), real(url, output, *a, **k))[1])
    run(manager, {"custom_title": "%(id)s ../x"})
    assert seen == ["%(title)s.%(ext)s"]


def test_changed_title_is_not_replaced_by_the_one_of_youtube(manager):
    item = run(manager, {"custom_title": "Mine"})
    item.status = DownloadStatus.DOWNLOADING
    manager._on_subprocess_progress({"info": {"title": "Theirs"}}, item.id)
    item.status = DownloadStatus.COMPLETED
    assert item.title == "Mine"


def test_playlist_folder_and_number(manager, settings):
    base = Path(settings.get_output_directory())
    item = run(manager, {"track_number": 3, "track_digits": 3}, subfolder="My: List / 1")
    saved = Path(item.saved_filepath)
    assert saved == base / "My： List ⧸ 1" / "003 - As on YouTube.mp3" and item.subfolder == "My： List ⧸ 1"
    assert tags(manager.calls[0]) == ["pre_process:=3=:=(?P<meta_track>.+)="]
    assert [p.name for p in saved.parent.iterdir()] == ["003 - As on YouTube.mp3"], "task folder is cleaned up there too"


@pytest.mark.parametrize("name", ["..", "../../evil", "..\\..\\evil", "C:\\evil", "CON", "   ", ".", "x" * 500, "\u202e"])
def test_playlist_folder_cannot_leave_the_download_folder(manager, settings, name):
    base = Path(settings.get_output_directory())
    before = {p for p in base.parent.iterdir()}
    item = run(manager, {}, subfolder=name)
    saved = Path(item.saved_filepath)
    assert item.status == DownloadStatus.COMPLETED and saved.resolve().parent.parent == base.resolve()
    assert {p for p in base.parent.iterdir()} == before


def test_existing_folder_is_used_and_nothing_in_it_is_touched(manager, settings):
    folder = Path(settings.get_output_directory()) / "List"
    folder.mkdir()
    (folder / "As on YouTube.mp3").write_bytes(b"mine")
    item = run(manager, {}, subfolder="List")
    assert Path(item.saved_filepath).name == "As on YouTube (2).mp3"
    assert (folder / "As on YouTube.mp3").read_bytes() == b"mine"


@pytest.mark.parametrize("cover", [False, True])
def test_folder_that_became_a_link_to_its_new_place_is_not_written_to(manager, settings, tmp_path, cover, monkeypatch):
    """Everything is still found behind the link, so nothing but the check itself refuses."""
    folder = Path(settings.get_output_directory()) / "List"
    elsewhere = tmp_path / "elsewhere"
    calls, seen = [], []

    def download(url, output, spec, extra_args=None, progress_callback=None, **k):
        calls.append(1)
        if len(calls) == 2:
            [task] = list(elsewhere.iterdir())
            seen.append(sorted(p.name for p in task.iterdir()))
        home = Path(next(a for a in extra_args if a.startswith("home:"))[5:])
        (home / "a.mp3").write_bytes(b"x")
        (home / "extra.jpg").write_bytes(b"x")
        if len(calls) > 1:
            seen.append(sorted(p.name for p in home.iterdir()))
        if not is_link(folder):
            folder.rename(elsewhere)
        assert len(calls) > 1 or subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(elsewhere)], capture_output=True).returncode == 0
        if cover and len(calls) == 1:
            progress_callback({"stage": "embedding", "cover_failed": True})
            return 1
        progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(home / "a.mp3")})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", download)
    [item_id] = manager.add_entries([{"url": URL, "title": "t"}], audio_format="mp3_320", embed_thumbnail=cover, subfolder="List")
    item = manager.get_download_item(item_id)
    assert wait_for(lambda: item_id not in manager.active_downloads)
    assert item.status == DownloadStatus.FAILED and len(calls) == (2 if cover else 1)
    [task_dir] = list(elsewhere.iterdir())
    assert sorted(p.name for p in task_dir.iterdir()) == ["a.mp3", "extra.jpg"]
    assert not cover or seen[0] == ["a.mp3", "extra.jpg"], "cleaned up before the second attempt"


def test_closing_with_a_damaged_entry_in_the_queue(manager, settings):
    item = DownloadItem(id="a" * 32, url=URL, title="t", subfolder="x", output_path=5)
    item.status = DownloadStatus.DOWNLOADING
    manager.download_queue.append(item)
    manager._cancel_events[item.id] = event = threading.Event()
    manager.active_downloads[item.id] = threading.current_thread()
    manager.stop_all_downloads()
    assert event.is_set()
    manager.active_downloads.clear()  # otherwise its worker would be the one to clean up
    manager._remove_items(lambda i: True)
    assert manager.get_snapshot() == []


def test_folder_name_leaves_room_for_the_songs(manager, settings):
    deep = "C:\\" + "d" * 110
    [item_id] = manager.add_entries([{"url": URL, "title": "t"}], audio_format="mp3_320", output_path=deep, subfolder="x" * 300)
    assert len(manager.get_download_item(item_id).subfolder) == 37
    [item_id] = manager.add_entries([{"url": URL, "title": "t"}], audio_format="mp3_320", output_path="C:\\m", subfolder="x" * 300)
    assert len(manager.get_download_item(item_id).subfolder) == 80
    [item_id] = manager.add_entries([{"url": URL, "title": "t"}], audio_format="mp3_320", output_path="C:\\" + "d" * 220, subfolder="x" * 300)
    assert len(manager.get_download_item(item_id).subfolder) == 20


def test_joiners_stay_in_the_tags():
    [_, value] = metadata_args(title="\U0001f468\u200d\U0001f469 a\u200cb")
    assert "\U0001f468\u200d\U0001f469 a\u200cb" in value


@pytest.mark.parametrize("when", ["before the worker", "while downloading", "remove", "stop"])
def test_nothing_behind_a_link_is_cleaned_up(manager, settings, tmp_path, when, monkeypatch):
    """The folder was replaced by a junction meanwhile, and a folder of that name exists behind it."""
    from ytdlp_gui.core.task_files import task_dir_for

    outside = tmp_path / "outside"
    outside.mkdir()
    folder = Path(settings.get_output_directory()) / "List"
    monkeypatch.setattr(manager, "_process_queue", lambda: None)
    [item_id] = manager.add_entries([{"url": URL, "title": "t"}], audio_format="mp3_320", embed_thumbnail=False, subfolder="List")
    item = manager.get_download_item(item_id)
    foreign = task_dir_for(outside, item_id)
    foreign.mkdir()
    (foreign / "keep.txt").write_bytes(b"x")

    def replace_by_link(*args, **kwargs):
        if folder.exists():
            folder.rename(tmp_path / "moved away")
        assert subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(outside)], capture_output=True).returncode == 0

    if when == "while downloading":
        def download(url, output, spec, extra_args=None, progress_callback=None, **k):
            home = Path(next(a for a in extra_args if a.startswith("home:"))[5:])
            (home / "a.mp3").write_bytes(b"x")
            replace_by_link()
            progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(home / "a.mp3")})
            return 0

        monkeypatch.setattr(ytdlp_wrapper, "download", download)
    else:
        replace_by_link()
    if when == "remove":
        manager.remove_download(item_id)
    elif when == "stop":
        item.status = DownloadStatus.DOWNLOADING
        manager._cancel_events[item_id] = threading.Event()
        manager.active_downloads[item_id] = threading.current_thread()
        manager.stop_all_downloads()
    else:
        worker = threading.Thread(target=lambda: DownloadManager._process_queue(manager))
        worker.start()
        worker.join(10)
        assert wait_for(lambda: item.status in (DownloadStatus.FAILED, DownloadStatus.COMPLETED) and item_id not in manager.active_downloads)
        assert item.status == DownloadStatus.FAILED
    assert [p.name for p in foreign.iterdir()] == ["keep.txt"] and [p.name for p in outside.iterdir()] == [foreign.name]


def test_folder_that_is_a_link_is_refused(manager, settings, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"x")
    link = Path(settings.get_output_directory()) / "List"
    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
    assert result.returncode == 0 and is_link(link)
    item = run(manager, {}, subfolder="List")
    assert item.status == DownloadStatus.FAILED and manager.calls == []
    assert [p.name for p in outside.iterdir()] == ["keep.txt"]


def test_everything_survives_a_restart(manager, settings, monkeypatch):
    manager.engine_gate = lambda: False
    entry = {"url": URL, "title": "T", "custom_title": "C", "custom_artist": "A", "track_number": 12, "track_digits": 3}
    manager.add_entries([entry], audio_format="mp3_320", subfolder="List")
    manager.stop_all_downloads()
    again = DownloadManager(settings)
    [item] = again.get_queue()
    assert (item.custom_title, item.custom_artist, item.track_number, item.track_digits, item.subfolder) == ("C", "A", 12, 3, "List")
    assert Path(item.output_path).name == "List"
    again.stop_all_downloads()


@pytest.mark.parametrize("number, digits", [("3", "2"), (-1, -1), (True, True), (10**9, 10**9), (None, None), (1.5, 2.5)])
def test_odd_numbers_count_as_none(manager, number, digits):
    item = run(manager, {"track_number": number, "track_digits": digits})
    assert (item.track_number, item.track_digits) == (0, 2)


def test_long_and_multi_line_texts_are_tidied(manager):
    item = run(manager, {"custom_title": "a\nb\t c " + "x" * 1000, "custom_artist": "  "})
    assert item.custom_title.startswith("a b c xxx") and len(item.custom_title) == 300 and item.custom_artist == ""


def test_old_queue_file_can_be_loaded(settings):
    path = settings.settings_dir / "download_queue.json"
    path.write_text(json.dumps([{"id": "a", "url": URL, "title": "t", "status": "pending"}]), encoding="utf-8")
    m = DownloadManager(settings)
    assert m.get_queue()[0] == DownloadItem(id="a", url=URL, title="t", audio_quality_label="MP3", created_at=m.get_queue()[0].created_at)
    m.stop_all_downloads()


@pytest.mark.parametrize("number, digits", [("3", "x"), (3.0, 2.0), (None, None), (-1, 250), (10**9, True)])
def test_damaged_queue_file(settings, number, digits):
    path = settings.settings_dir / "download_queue.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = {"id": "a", "url": URL, "title": "t", "status": "pending", "track_number": number, "track_digits": digits}
    raw.update(custom_title=5, custom_artist=None, subfolder=["x"], output_path=7)
    path.write_text(json.dumps([raw]), encoding="utf-8")
    m = DownloadManager(settings)
    [item] = m.get_queue()
    assert (item.track_number, item.track_digits) == (0, 2)
    assert (item.custom_title, item.custom_artist, item.subfolder, item.output_path) == ("", "", "", "")
    m.stop_all_downloads()


def test_name_without_any_room_is_not_shortened_forever():
    done = []
    thread = threading.Thread(target=lambda: done.append(final_stem("t", "C:\\m", ".mp3", "", 1, 250)), daemon=True)
    thread.start()
    thread.join(5)
    assert done


# ---- controller -----------------------------------------------------------------------------------------------------------


class Manager:
    def __init__(self):
        self.added = []

    def find_new_duplicates(self, urls, audio_format, since):
        return {}

    def find_duplicates(self, urls, audio_format=None):
        return {}

    def add_entries(self, entries, **kwargs):
        self.added.append((entries, kwargs))
        return [1] * len(entries)


def entry(n, index=None):
    e = {"url": f"https://www.youtube.com/watch?v=abcdefghi{n:02d}", "title": f"t{n}", "uploader": f"u{n}"}
    if index is not None:
        e["playlist_index"] = index
    return e


@pytest.fixture
def workbench():
    class Parsers:
        playlist_result = PlaylistResult(title="My List", entries=[entry(1, 1), entry(2, 4), entry(3, 120)])

        def search(self, query):
            return [entry(9)], ""

        def playlist(self, url):
            return self.playlist_result

    manager = Manager()
    c = WorkbenchController(manager, None, parsers=Parsers(), run_in_thread=lambda fn: fn(), terminate_parse=lambda: None)
    return c, manager


def open_playlist(c):
    c.submit("https://www.youtube.com/playlist?list=PL123456789012")
    c.poll()


def test_changes_are_shown_and_sent(workbench):
    c, manager = workbench
    c.submit("song")
    c.poll()
    [found] = c.candidates
    assert c.shown_title(found) == "t9" and c.shown_artist(found) == "u9" and c.edit_of(found["url"]) == ("", "")
    c.set_edit(found["url"], "New", "Artist")
    assert c.shown_title(found) == "New" and c.shown_artist(found) == "Artist"
    c.request_selected("mp3_320", True)
    c.poll()
    [([sent], options)] = manager.added
    assert (sent["custom_title"], sent["custom_artist"], sent["title"]) == ("New", "Artist", "t9")
    assert "subfolder" not in options and "track_number" not in sent
    c.set_edit(found["url"], "", "")
    assert c.shown_title(found) == "t9"


def test_changes_end_with_the_next_search(workbench):
    c, _ = workbench
    c.submit("song")
    c.poll()
    url = c.candidates[0]["url"]
    c.set_edit(url, "New", "")
    c.submit("song")
    c.poll()
    assert c.edit_of(url) == ("", "")


def test_playlist_options(workbench):
    c, manager = workbench
    open_playlist(c)
    assert c.playlist_title == "My List"
    for i in (1, 2):
        c.toggle_selected(i)
    c.request_selected("mp3_320", True, playlist_folder=True, playlist_numbers=True)
    c.poll()
    [(sent, options)] = manager.added
    # The numbers of the list itself, although only a part was selected
    assert [(e["track_number"], e["track_digits"]) for e in sent] == [(4, 3), (120, 3)]
    assert options["subfolder"] == "My List"


def test_numbers_of_a_part_of_the_list_have_the_digits_of_the_whole_list(workbench):
    c, manager = workbench
    open_playlist(c)
    c.toggle_selected(0)
    c.request_selected("mp3_320", True, playlist_numbers=True)
    c.poll()
    [([sent], options)] = manager.added
    assert (sent["track_number"], sent["track_digits"]) == (1, 3)


def test_only_the_artist_can_be_changed(workbench):
    c, manager = workbench
    c.submit("song")
    c.poll()
    c.set_edit(c.candidates[0]["url"], "", "Artist")
    c.request_selected("mp3_320", True)
    c.poll()
    [([sent], options)] = manager.added
    assert (sent["custom_title"], sent["custom_artist"]) == ("", "Artist")


def test_playlist_link_that_leads_to_a_single_song_is_not_a_playlist(workbench):
    c, manager = workbench
    c._parsers.playlist_result = PlaylistResult(title="A song", entries=[entry(1)])
    open_playlist(c)
    assert c.phase == "results" and c.playlist_title == ""


def test_playlist_options_are_off_by_default(workbench):
    c, manager = workbench
    open_playlist(c)
    c.request_selected("mp3_320", True)
    c.poll()
    [([sent], options)] = manager.added
    assert "track_number" not in sent and "subfolder" not in options


def test_options_do_nothing_for_a_search(workbench):
    c, manager = workbench
    open_playlist(c)
    c.submit("song")
    assert c.playlist_title == "", "not while the next search is running either"
    c.poll()
    c.candidates[0]["playlist_index"] = 3  # even if a search result carries one
    c.request_selected("mp3_320", True, playlist_folder=True, playlist_numbers=True)
    c.poll()
    [([sent], options)] = manager.added
    assert "track_number" not in sent and "subfolder" not in options and c.playlist_title == ""


def test_position_in_the_list_counts_skipped_entries(monkeypatch, original_wrapper_functions, process_tracker_instance):
    data = {
        "title": "L",
        "entries": [
            {"id": "aaaaaaaaaaa", "title": "one", "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa"},
            {"id": "bbbbbbbbbbb", "title": "[Private video]"},
            {"id": "ccccccccccc", "title": "three", "url": "https://www.youtube.com/watch?v=ccccccccccc"},
        ],
    }

    class Proc:
        returncode = 0

        def communicate(self, timeout=None):
            return json.dumps(data), ""

        def poll(self):
            return 0

    monkeypatch.setattr(process_tracker_instance, "spawn", lambda *a, **k: Proc())
    result = original_wrapper_functions.extract_playlist_entries("https://www.youtube.com/playlist?list=PL1")
    assert [(e["title"], e["playlist_index"]) for e in result.entries] == [("one", 1), ("three", 3)]


def test_names_are_thread_safe():
    results = []
    threads = [threading.Thread(target=lambda: results.append(sanitize_name("a/b" * 50))) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(results)) == 1 and os.sep not in results[0]
