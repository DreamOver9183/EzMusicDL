# -*- coding: utf-8 -*-
"""Download history: data, duplicate check, adding flow and page logic (M21-M23)."""

import os
import sqlite3
import threading
import time
import types
from contextlib import closing
from pathlib import Path

import pytest

from ytdlp_gui.core import duplicate_check as dc
from ytdlp_gui.core import history_manager as hm
from ytdlp_gui.core.download_manager import DownloadItem, DownloadManager, DownloadStatus
from ytdlp_gui.core.duplicate_check import DOWNLOADED, IN_QUEUE, MAYBE_DOWNLOADED, describe_duplicates, find_duplicates
from ytdlp_gui.core.history_manager import HistoryManager, HistoryRecord
from ytdlp_gui.core.settings_manager import SettingsManager
from ytdlp_gui.gui.history_controller import (
    MSG_CHANGE_FAILED,
    MSG_CLEARED,
    MSG_REMOVED,
    MSG_UNREADABLE,
    PAGE_SIZE,
    HistoryController,
    describe_record,
)
from ytdlp_gui.gui.workbench_controller import WorkbenchController

# Exactly what v2026.11.30.2 creates and writes
OLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS downloads (
    id TEXT PRIMARY KEY, url TEXT NOT NULL, title TEXT, status TEXT NOT NULL, format_info TEXT, output_path TEXT,
    file_size INTEGER, downloaded_bytes INTEGER, progress REAL, error_message TEXT, created_at REAL NOT NULL,
    completed_at REAL, updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
CREATE INDEX IF NOT EXISTS idx_downloads_created_at ON downloads(created_at);
"""
OLD_COLUMNS = (
    "id, url, title, status, format_info, output_path, file_size, downloaded_bytes, progress, error_message, "
    "created_at, completed_at, updated_at"
)
OLD_INSERT = f"INSERT OR REPLACE INTO downloads ({OLD_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"


def url(video_id):
    return f"https://www.youtube.com/watch?v={video_id}"


def old_row(record_id, video_id="aaaaaaaaaaa", ext="mp3", status="completed", when=100.0):
    info = '{"audio_only": true, "audio_format": "%s"}' % ext
    return (record_id, url(video_id), f"song {record_id}", status, info, "D:\\music", 5, 5, 100.0, "", when, when, when)


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    return folder


def open_history(data_dir):
    return HistoryManager(types.SimpleNamespace(settings_dir=data_dir))


def rows(data_dir, sql="SELECT * FROM downloads ORDER BY id"):
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        return conn.execute(sql).fetchall()


def make_old(data_dir, *values):
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        conn.executescript(OLD_SCHEMA)
        conn.executemany(OLD_INSERT, values)
        conn.commit()


def item(video_id="aaaaaaaaaaa", record_id="id1", **kwargs):
    values = dict(
        id=record_id, url=url(video_id), title="title", uploader="someone", status=DownloadStatus.COMPLETED,
        audio_format="mp3_320", saved_filepath="C:\\music\\a.mp3", output_path="C:\\music",
        format_info={"audio_format": "mp3"},
    )
    return DownloadItem(**{**values, **kwargs})


# ---- upgrade --------------------------------------------------------------------------------------------


def test_new_database(data_dir):
    history = open_history(data_dir)
    assert history.available
    history.add_download(item())
    [record], total = history.search()
    assert total == 1 and record.video_id == "aaaaaaaaaaa" and record.audio_format == "mp3_320"
    assert (record.title, record.uploader, record.saved_filepath) == ("title", "someone", "C:\\music\\a.mp3")
    assert [p.name for p in data_dir.iterdir()] == ["download_history.db"], "nothing to back up"


def test_upgrade_keeps_every_old_value_and_makes_a_backup(data_dir):
    values = [old_row("a"), old_row("b", "bbbbbbbbbbb", "opus", "failed"), old_row("c", "ccccccccccc", "weird")]
    make_old(data_dir, *values)
    history = open_history(data_dir)
    assert rows(data_dir, f"SELECT {OLD_COLUMNS} FROM downloads ORDER BY id") == values
    assert rows(data_dir, "SELECT video_id, audio_format, saved_filepath FROM downloads ORDER BY id") == [
        ("aaaaaaaaaaa", "mp3_320", None),
        ("bbbbbbbbbbb", "opus", None),
        ("ccccccccccc", "", None),
    ]
    with closing(sqlite3.connect(data_dir / hm.BACKUP_NAME)) as copy:
        assert copy.execute("SELECT * FROM downloads ORDER BY id").fetchall() == values
        assert copy.execute("PRAGMA user_version").fetchone() == (0,)
    assert history.available and rows(data_dir, "PRAGMA user_version") == [(1,)]


def test_upgrade_happens_once_and_the_backup_is_never_replaced(data_dir):
    make_old(data_dir, old_row("a"))
    open_history(data_dir)
    backup = (data_dir / hm.BACKUP_NAME).read_bytes()
    open_history(data_dir).add_download(item(record_id="new"))
    open_history(data_dir)
    assert (data_dir / hm.BACKUP_NAME).read_bytes() == backup
    assert len(rows(data_dir)) == 2


def test_existing_backup_is_not_replaced_by_another_upgrade(data_dir):
    make_old(data_dir, old_row("a"))
    (data_dir / hm.BACKUP_NAME).write_bytes(b"first")
    assert open_history(data_dir).available
    assert (data_dir / hm.BACKUP_NAME).read_bytes() == b"first"


def test_unfinished_backup_does_not_count_as_one(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    real = sqlite3.connect

    class Full(sqlite3.Connection):
        def backup(self, target, **kwargs):
            target.execute("CREATE TABLE half (x)")
            target.commit()
            raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as m:
        m.setattr(hm.sqlite3, "connect", lambda path, **k: real(path, factory=Full, **k))
        assert not open_history(data_dir).available
    assert [p.name for p in data_dir.iterdir()] == ["download_history.db"]
    assert open_history(data_dir).available
    with closing(sqlite3.connect(data_dir / hm.BACKUP_NAME)) as copy:
        assert len(copy.execute("SELECT * FROM downloads").fetchall()) == 1


def hold(data_dir):
    conn = sqlite3.connect(data_dir / "download_history.db", isolation_level=None, check_same_thread=False)
    conn.execute("BEGIN EXCLUSIVE")
    return conn


def test_start_does_not_wait_for_a_writer_when_there_is_nothing_to_upgrade(data_dir):
    open_history(data_dir).add_download(item())
    writer = sqlite3.connect(data_dir / "download_history.db", isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        began = time.monotonic()
        assert open_history(data_dir).available and time.monotonic() - began < 0.9
    finally:
        writer.close()


def test_file_that_is_held_at_the_start_is_used_later(data_dir):
    make_old(data_dir, old_row("a"))
    holder = hold(data_dir)
    try:
        began = time.monotonic()
        history = open_history(data_dir)
        assert not history.available and time.monotonic() - began < 4
    finally:
        holder.close()
    history.add_download(item(record_id="new"))
    assert history.available and history.search()[1] == 2


def test_records_written_while_the_file_is_tried_again_are_not_lost(data_dir):
    make_old(data_dir, old_row("a"))
    holder = hold(data_dir)
    history = open_history(data_dir)
    threads = [
        threading.Thread(target=history.add_download, args=(item(record_id=f"n{i}"),)) for i in range(3)
    ]
    for t in threads:
        t.start()
        time.sleep(0.3)  # the first one is trying by now, and the others must not give up
    holder.close()
    for t in threads:
        t.join(20)
    assert history.search()[1] == 4


def test_backup_made_by_a_faster_program_is_enough(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    real = os.rename

    def rename(source, target):
        Path(target).write_bytes(b"of the other one")
        real(source, target)

    with monkeypatch.context() as m:
        m.setattr(hm.os, "rename", rename)
        assert open_history(data_dir).available
    assert (data_dir / hm.BACKUP_NAME).read_bytes() == b"of the other one"
    assert sorted(p.name for p in data_dir.iterdir()) == [hm.BACKUP_NAME, "download_history.db"]


def test_backup_that_is_held_is_tried_again_later(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    with monkeypatch.context() as m:
        m.setattr(hm.os, "rename", lambda *a: (_ for _ in ()).throw(PermissionError("held")))
        history = open_history(data_dir)
        assert not history.available
    assert history.search()[1] == 1 and (data_dir / hm.BACKUP_NAME).exists()


def test_leftover_of_an_interrupted_backup_is_removed(data_dir):
    make_old(data_dir, old_row("a"))
    (data_dir / f"{hm.BACKUP_NAME}.0123.tmp").write_bytes(b"half")
    (data_dir / "other.tmp").write_bytes(b"keep")
    open_history(data_dir)
    assert sorted(p.name for p in data_dir.iterdir()) == [hm.BACKUP_NAME, "download_history.db", "other.tmp"]


def test_damaged_file_is_not_tried_again(data_dir, monkeypatch):
    (data_dir / "download_history.db").write_bytes(b"not a database" * 100)
    history = open_history(data_dir)
    monkeypatch.setattr(history, "init_database", lambda *a: pytest.fail("tried again"))
    assert not history.available and history.search() is None


def test_backup_does_not_wait_forever(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    history = open_history(data_dir)
    real = time.monotonic
    (data_dir / hm.BACKUP_NAME).unlink()
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        monkeypatch.setattr(hm.time, "monotonic", lambda: real() + 100 * len(calls) if calls.append(1) is None else 0)
        calls = []
        with pytest.raises(sqlite3.OperationalError):
            history._backup(conn, 1.0)
    assert [p.name for p in data_dir.iterdir() if "backup" in p.name] == []


def test_two_programs_upgrade_at_the_same_time(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    real = HistoryManager._backup
    other = []

    def backup(self, conn, timeout):
        monkeypatch.setattr(HistoryManager, "_backup", real)
        other.append(open_history(data_dir).available)  # is faster

    monkeypatch.setattr(HistoryManager, "_backup", backup)
    history = open_history(data_dir)
    assert other == [True] and history.available and history.search()[1] == 1


def test_values_that_are_there_are_kept_by_the_upgrade(data_dir):
    history = open_history(data_dir)
    history.add_download(item(record_id="a", audio_format="m4a"))
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        conn.execute("UPDATE downloads SET video_id = NULL")
        conn.execute(
            "INSERT INTO downloads SELECT 'b', url, title, status, format_info, output_path, file_size, downloaded_bytes, "
            "progress, error_message, created_at, completed_at, updated_at, 'zzzzzzzzzzz', saved_filepath, 'opus', uploader "
            "FROM downloads"
        )
        conn.commit()
    open_history(data_dir)
    assert rows(data_dir, "SELECT id, video_id, audio_format FROM downloads ORDER BY id") == [
        ("a", "aaaaaaaaaaa", "m4a"), ("b", "zzzzzzzzzzz", "opus"),
    ]


def test_title_with_half_a_surrogate_pair_is_recorded(data_dir):
    history = open_history(data_dir)
    history.add_download(item(title="a\ud83d b"))
    assert history.search()[0][0].title == "a? b"


def test_very_many_search_words(data_dir):
    history = open_history(data_dir)
    history.add_download(item(title="word"))
    assert history.search("word " * 3000)[1] == 1


def test_only_finished_downloads_are_listed(data_dir):
    history = open_history(data_dir)
    history.add_download(item(record_id="a"))
    history.add_download(item(record_id="b", status=DownloadStatus.DOWNLOADING))
    history.add_download(item(record_id="c", status=DownloadStatus.FAILED))
    assert history.search()[1] == 2


def test_old_program_version_can_go_on_using_the_database(data_dir):
    history = open_history(data_dir)
    history.add_download(item(record_id="new"))
    make_old(data_dir, old_row("old", "bbbbbbbbbbb", "m4a"), old_row("new"))  # also replaces one of ours
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        cursor = conn.execute("SELECT * FROM downloads ORDER BY created_at DESC")
        names = [d[0] for d in cursor.description]
        assert {"id", "url", "title", "status", "format_info"} <= set(names) and len(cursor.fetchall()) == 2
    found = open_history(data_dir).find_completed(["aaaaaaaaaaa", "bbbbbbbbbbb"])
    assert sorted((r.id, r.video_id, r.audio_format, r.saved_filepath) for r in found) == [
        ("new", "aaaaaaaaaaa", "mp3_320", ""),
        ("old", "bbbbbbbbbbb", "m4a", ""),
    ]


def test_interrupted_upgrade_changes_nothing(data_dir, monkeypatch):
    make_old(data_dir, old_row("a"))
    before = rows(data_dir, "SELECT sql FROM sqlite_master ORDER BY name")
    with monkeypatch.context() as m:
        m.setattr(hm, "video_id_of", lambda u: 1 / 0)
        history = open_history(data_dir)
    assert not history.available
    assert rows(data_dir, "SELECT sql FROM sqlite_master ORDER BY name") == before
    assert rows(data_dir, "PRAGMA user_version") == [(0,)]
    assert open_history(data_dir).available


def test_database_of_a_newer_program_is_used_as_it_is(data_dir):
    open_history(data_dir)
    with closing(sqlite3.connect(data_dir / "download_history.db")) as conn:
        conn.execute("ALTER TABLE downloads ADD COLUMN future TEXT")
        conn.execute("PRAGMA user_version = 9")
        conn.commit()
    history = open_history(data_dir)
    history.add_download(item())
    assert history.search()[1] == 1 and rows(data_dir, "PRAGMA user_version") == [(9,)]


@pytest.mark.parametrize("kind", ["garbage", "directory"])
def test_unusable_file_switches_history_off_and_nothing_else(data_dir, kind):
    path = data_dir / "download_history.db"
    if kind == "garbage":
        path.write_bytes(b"this is not a database" * 100)
    else:
        path.mkdir()
    history = open_history(data_dir)
    assert not history.available
    history.add_download(item())
    assert history.search() is None and history.find_completed(["aaaaaaaaaaa"]) == []
    assert history.delete(["x"]) == 0 and history.clear() is False
    if kind == "garbage":
        assert path.read_bytes() == b"this is not a database" * 100


def test_locked_database_does_not_raise(data_dir, monkeypatch):
    history = open_history(data_dir)
    real = sqlite3.connect
    monkeypatch.setattr(hm.sqlite3, "connect", lambda p, timeout=5.0: real(p, timeout=0.1))
    with closing(real(data_dir / "download_history.db", isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        history.add_download(item())
        assert history.search() is None and history.find_completed(["aaaaaaaaaaa"]) == []
        other.execute("ROLLBACK")
    history.add_download(item())
    assert history.search()[1] == 1


def test_file_is_closed_after_every_call(data_dir):
    history = open_history(data_dir)
    history.add_download(item())
    history.search()
    (data_dir / "download_history.db").rename(data_dir / "moved.db")  # fails on Windows while it is open


def test_many_threads(data_dir):
    history = open_history(data_dir)
    threads = [
        threading.Thread(target=lambda n=n: [history.add_download(item(record_id=f"{n}-{i}")) for i in range(20)])
        for n in range(5)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert history.search(limit=500)[1] == 100


# ---- queries -------------------------------------------------------------------------------------------------


@pytest.fixture
def history(data_dir):
    return open_history(data_dir)


def test_search_matches_every_word_in_title_or_uploader(history):
    history.add_download(item(record_id="1", title="Red Sky", uploader="Band"))
    history.add_download(item(record_id="2", title="Blue Sky", uploader="Other"))
    history.add_download(item(record_id="3", title="100% _real_", uploader="x\\y"))

    def found(text, status=""):
        return sorted(r.id for r in history.search(text, status)[0])

    assert found("sky") == ["1", "2"] and found("sky band") == ["1"] and found("BLUE") == ["2"]
    assert found("%") == ["3"] and found("_") == ["3"] and found("\\") == ["3"]
    assert found("' OR 1=1 --") == [] and found("sky nothing") == []


def test_search_filters_orders_and_pages(history, monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(hm.time, "time", lambda: float(next(clock)))
    for i in range(5):
        status = DownloadStatus.FAILED if i == 2 else DownloadStatus.COMPLETED
        history.add_download(item(record_id=str(i), status=status))
    assert [r.id for r in history.search()[0]] == ["4", "3", "2", "1", "0"]
    records, total = history.search(limit=2, offset=1)
    assert [r.id for r in records] == ["3", "2"] and total == 5
    assert [r.id for r in history.search(status="failed")[0]] == ["2"]


def test_delete_and_clear(history, tmp_path):
    song = tmp_path / "a.mp3"
    song.write_bytes(b"music")
    for i in range(3):
        history.add_download(item(record_id=str(i), saved_filepath=str(song), output_path=str(tmp_path)))
    assert history.delete(["1", "missing"]) == 1 and history.delete([]) == 0
    assert history.search()[1] == 2
    assert history.clear() and history.search() == ([], 0)
    assert history.clear() and song.read_bytes() == b"music"


def test_find_completed_returns_only_completed_downloads_newest_first(history, monkeypatch):
    clock = iter(range(1000))
    monkeypatch.setattr(hm.time, "time", lambda: float(next(clock)))
    history.add_download(item(record_id="1"))
    history.add_download(item(record_id="2", status=DownloadStatus.FAILED))
    history.add_download(item(record_id="3"))
    history.add_download(item("bbbbbbbbbbb", record_id="4"))
    assert [r.id for r in history.find_completed(["aaaaaaaaaaa", "", "zzzzzzzzzzz"])] == ["3", "1"]
    many = [f"a{i:010d}" for i in range(1200)] + ["bbbbbbbbbbb"]  # sorts last, in the third part
    assert [r.id for r in history.find_completed(many)] == ["4"]


# ---- duplicate rules --------------------------------------------------------------------------------------------


def record(video_id="aaaaaaaaaaa", path="C:\\a.mp3", fmt="mp3_320", when=1.0):
    return HistoryRecord("id", url(video_id), "t", "completed", video_id, fmt, "", "", path, "", when)


def check(urls, queue=(), records=(), existing=(), fmt="mp3_320"):
    return find_duplicates(urls, fmt, queue, records, lambda p: p in existing)


A = url("aaaaaaaaaaa")


@pytest.mark.parametrize(
    "queue, records, existing, expected",
    [
        ([], [], [], None),
        ([item(status=DownloadStatus.PENDING)], [], [], IN_QUEUE),
        ([item(status=DownloadStatus.DOWNLOADING)], [], [], IN_QUEUE),
        ([item(status=DownloadStatus.FAILED)], [], [], None),
        ([item(status=DownloadStatus.CANCELLED)], [], [], None),
        ([item(saved_filepath="C:\\a.mp3")], [], ["C:\\a.mp3"], DOWNLOADED),
        ([item(saved_filepath="C:\\a.mp3")], [], [], None),
        ([], [record()], ["C:\\a.mp3"], DOWNLOADED),
        ([], [record()], [], None),
        ([], [record(path="")], [], MAYBE_DOWNLOADED),
        # the newest record knows its file and the file is gone: the older one says nothing about that
        ([], [record(when=2), record(path="", when=1)], [], None),
        ([], [record(path="", when=2), record(when=1)], ["C:\\a.mp3"], DOWNLOADED),
        ([], [record(path="", when=2), record(when=1)], [], MAYBE_DOWNLOADED),
        ([item(status=DownloadStatus.PENDING)], [record()], ["C:\\a.mp3"], IN_QUEUE),
        ([], [record(fmt="opus")], ["C:\\a.mp3"], None),
        ([item(status=DownloadStatus.PENDING, audio_format="m4a")], [], [], None),
        ([item(status=DownloadStatus.PENDING, audio_format="")], [], [], IN_QUEUE),
        ([], [record(fmt="")], ["C:\\a.mp3"], DOWNLOADED),
    ],
)
def test_rules(queue, records, existing, expected):
    assert check([A], queue, records, existing) == ({0: expected} if expected else {})


def test_same_video_written_differently_is_recognised():
    urls = ["https://youtu.be/aaaaaaaaaaa?t=5", "https://music.youtube.com/watch?v=aaaaaaaaaaa&list=RDx", url("bbbbbbbbbbb"), "x"]
    assert check(urls, [item(status=DownloadStatus.PENDING)]) == {0: IN_QUEUE, 1: IN_QUEUE}


def test_files_are_looked_up_once_per_video():
    asked = []
    find_duplicates([A] * 50, "mp3_320", [], [record()], lambda p: asked.append(p) or True)
    assert asked == ["C:\\a.mp3"]


@pytest.mark.parametrize(
    "total, found, text",
    [
        (1, {0: DOWNLOADED}, "這首歌已下載過。"),
        (50, {0: IN_QUEUE, 1: DOWNLOADED, 2: DOWNLOADED, 3: MAYBE_DOWNLOADED}, "50 首中有 1 首已在佇列中、2 首已下載過、1 首曾下載過，無法確認檔案是否還在。"),
    ],
)
def test_texts(total, found, text):
    assert describe_duplicates(total, found) == text


def test_manager_uses_queue_history_and_real_files(tmp_path, monkeypatch):
    manager = DownloadManager(SettingsManager())
    manager.engine_gate = lambda: False
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    manager.history_manager.add_download(item(record_id="h", saved_filepath=str(song)))
    manager.add_batch_downloads([url("bbbbbbbbbbb")], audio_format="mp3_320")
    urls = [A, url("bbbbbbbbbbb"), url("ccccccccccc")]
    assert manager.find_duplicates(urls, "mp3_320") == {0: DOWNLOADED, 1: IN_QUEUE}
    assert manager.find_duplicates(urls, "opus") == {}
    assert manager.find_duplicates(urls) == {0: DOWNLOADED, 1: IN_QUEUE}, "the default format"
    song.unlink()
    assert manager.find_duplicates(urls, "mp3_320") == {1: IN_QUEUE}
    monkeypatch.setattr(manager.history_manager, "find_completed", lambda ids: 1 / 0)
    assert manager.find_duplicates(urls, "mp3_320") == {}, "a failed check must not stop anybody"
    manager.stop_all_downloads()


def test_completed_download_is_recorded_with_its_file(tmp_path, monkeypatch):
    from ytdlp_gui.core import ytdlp_wrapper

    manager = DownloadManager(SettingsManager())
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda i: None)

    def download(u, output, spec, extra_args=None, progress_callback=None, **kwargs):
        home = next(a for a in extra_args if a.startswith("home:"))[5:]
        (Path(home) / "Song.mp3").write_bytes(b"music")
        progress_callback({"stage": "completed", "percent": 100.0, "filepath": str(Path(home) / "Song.mp3")})
        return 0

    monkeypatch.setattr(ytdlp_wrapper, "download", download)
    [item_id] = manager.add_batch_downloads([A], audio_format="mp3_320")
    end = time.monotonic() + 10
    while time.monotonic() < end and item_id in manager.active_downloads:
        time.sleep(0.02)
    [found] = manager.history_manager.find_completed(["aaaaaaaaaaa"])
    assert Path(found.saved_filepath).name == "Song.mp3" and Path(found.saved_filepath).exists()
    assert manager.find_duplicates([A], "mp3_320") == {0: DOWNLOADED}
    manager.stop_all_downloads()


# ---- adding flow ----------------------------------------------------------------------------------------------------


class FakeManager:
    def __init__(self, duplicates=None):
        self.duplicates = duplicates or {}
        self.added = []
        self.fail = False

    def find_duplicates(self, urls, audio_format=None):
        if self.fail:
            raise RuntimeError("x")
        return {i: self.duplicates[u] for i, u in enumerate(urls) if u in self.duplicates}

    def find_new_duplicates(self, urls, audio_format, since):
        return {}

    def add_entries(self, entries, audio_format=None, embed_thumbnail=None):
        self.added.append(("entries", [e["url"] for e in entries], audio_format, embed_thumbnail))
        return [e["url"] for e in entries]

    def add_batch_downloads(self, urls, audio_format=None, embed_thumbnail=None):
        self.added.append(("urls", list(urls), audio_format, embed_thumbnail))
        return list(urls)


def workbench(duplicates=None, run=lambda fn: fn()):
    manager = FakeManager(duplicates)
    controller = WorkbenchController(manager, None, parsers=object(), run_in_thread=run, terminate_parse=lambda: None)
    return controller, manager


def entry(video_id):
    return {"url": url(video_id), "title": video_id}


B, C = url("bbbbbbbbbbb"), url("ccccccccccc")


def test_songs_without_duplicates_are_added_at_once():
    controller, manager = workbench()
    assert controller.request_entries([entry("aaaaaaaaaaa"), entry("bbbbbbbbbbb"), entry("aaaaaaaaaaa")], "opus", False) == 2
    assert manager.added == [], "not before the main thread polls"
    assert controller.poll()
    assert manager.added == [("entries", [A, B], "opus", False)]
    assert controller.pop_add_message() == ("已加入 2 首", False) and controller.pop_add_message() is None
    assert controller.duplicate_prompt is None


@pytest.mark.parametrize(
    "choice, added, message",
    [
        ("skip", [B], "已加入 1 首，略過 1 首重複"),
        ("all", [A, B], "已加入 2 首"),
        ("cancel", None, "已取消加入"),
    ],
)
def test_answers_to_the_prompt(choice, added, message):
    controller, manager = workbench({A: DOWNLOADED})
    controller.request_entries([entry("aaaaaaaaaaa"), entry("bbbbbbbbbbb")], "m4a", True)
    controller.poll()
    prompt = controller.duplicate_prompt
    assert prompt.new_count == 1 and "1 首已下載過" in prompt.text and manager.added == []
    controller.resolve_duplicates(choice)
    assert manager.added == ([("entries", added, "m4a", True)] if added else [])
    assert controller.pop_add_message() == (message, False) and controller.duplicate_prompt is None
    controller.resolve_duplicates("all")  # a second click does nothing
    assert len(manager.added) == (1 if added else 0)


def test_skipping_when_everything_is_a_duplicate_adds_nothing():
    controller, manager = workbench({A: DOWNLOADED})
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.poll()
    assert controller.duplicate_prompt.new_count == 0
    controller.resolve_duplicates("skip")
    assert manager.added == [] and controller.pop_add_message() == ("已加入 0 首，略過 1 首重複", False)


def test_batch_goes_through_the_check_and_keeps_its_summary():
    controller, manager = workbench({B: IN_QUEUE})
    summary = controller.request_batch(f"{A}\n{B}\n{A}\nnot a link\n", "opus", True)
    assert summary.added == 2 and summary.duplicate == 1 and summary.not_url == 1
    controller.poll()
    controller.resolve_duplicates("skip")
    assert manager.added == [("urls", [A], "opus", True)]
    assert controller.request_batch("nothing here").added == 0


def test_several_prompts_are_answered_one_after_the_other():
    controller, manager = workbench({A: DOWNLOADED, B: DOWNLOADED})
    controller.request_entries([entry("aaaaaaaaaaa")], "opus")
    controller.request_entries([entry("bbbbbbbbbbb")], "m4a")
    controller.poll()
    controller.resolve_duplicates("all")
    assert controller.duplicate_prompt is not None
    controller.resolve_duplicates("all")
    assert [(a[1], a[2]) for a in manager.added] == [([A], "opus"), ([B], "m4a")]


def test_failed_check_adds_the_songs():
    controller, manager = workbench()
    manager.fail = True
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.poll()
    assert manager.added[0][1] == [A]


def test_failure_while_adding_is_reported_without_details():
    controller, manager = workbench()
    manager.add_entries = lambda *a, **k: 1 / 0
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.poll()
    assert controller.pop_add_message() == ("加入失敗，請稍後再試", True)


def test_a_new_search_does_not_lose_songs_that_are_being_checked():
    jobs = []
    controller, manager = workbench(run=jobs.append)
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller._seq += 5  # what a new search does
    jobs[0]()
    controller.poll()
    assert manager.added[0][1] == [A]


@pytest.fixture
def real_workbench(tmp_path, monkeypatch):
    """The real queue, without any download."""
    from ytdlp_gui.core.download_manager import DownloadManager
    from ytdlp_gui.core.settings_manager import SettingsManager

    manager = DownloadManager(SettingsManager())
    monkeypatch.setattr(manager, "_process_queue", lambda: None)
    monkeypatch.setattr(manager.info_fetcher, "submit", lambda *a, **k: None)
    jobs = []
    controller = WorkbenchController(manager, None, parsers=object(), run_in_thread=jobs.append, terminate_parse=lambda: None)
    return controller, manager, jobs


def queued(manager):
    return [i.url for i in manager.get_snapshot()]


def test_double_click_does_not_add_a_song_twice(real_workbench):
    controller, manager, jobs = real_workbench
    for _ in range(3):
        controller.request_entries([entry("aaaaaaaaaaa")], "mp3_320")
    assert controller.checking and controller.unanswered_count == 3
    for job in jobs:
        job()
    controller.poll()
    assert queued(manager) == [A] and not controller.checking
    assert controller.pop_add_message() == ("已加入 1 首", False)
    for _ in range(2):
        assert controller.duplicate_prompt.duplicates == {0: IN_QUEUE} and controller.unanswered_count
        controller.resolve_duplicates("skip")
    assert queued(manager) == [A] and controller.unanswered_count == 0


def test_song_added_while_a_prompt_is_open_is_skipped_too(real_workbench):
    controller, manager, jobs = real_workbench
    manager.add_entries([entry("aaaaaaaaaaa")], audio_format="mp3_320")
    controller.request_entries([entry("aaaaaaaaaaa"), entry("bbbbbbbbbbb"), entry("ccccccccccc")], "mp3_320")
    jobs.pop()()
    controller.poll()
    assert controller.duplicate_prompt.duplicates == {0: IN_QUEUE}
    manager.add_entries([entry("bbbbbbbbbbb")], audio_format="mp3_320")
    controller.resolve_duplicates("skip")
    assert queued(manager) == [A, B, C]
    assert controller.pop_add_message() == ("已加入 1 首，略過 2 首重複", False)


@pytest.mark.parametrize("state", ["pending", "completed"])
def test_all_is_asked_again_when_there_are_more_duplicates_by_now(real_workbench, state):
    controller, manager, jobs = real_workbench
    manager.add_entries([entry("aaaaaaaaaaa")], audio_format="mp3_320")
    controller.request_entries([entry("aaaaaaaaaaa"), entry("bbbbbbbbbbb")], "mp3_320")
    jobs.pop()()
    controller.poll()
    [new_id] = manager.add_entries([entry("bbbbbbbbbbb")], audio_format="mp3_320")
    if state == "completed":
        item = manager.get_download_item(new_id)
        item.status, item.saved_filepath = DownloadStatus.COMPLETED, "C:\\music\\b.mp3"
    controller.resolve_duplicates("all")
    assert queued(manager) == [A, B] and "2 首" in controller.duplicate_prompt.text
    controller.resolve_duplicates("all")
    assert queued(manager) == [A, B, A, B] and controller.duplicate_prompt is None


def test_old_downloads_and_other_formats_do_not_count_as_new_duplicates(real_workbench):
    controller, manager, jobs = real_workbench
    for video_id, fmt, status in (
        ("aaaaaaaaaaa", "mp3_320", DownloadStatus.COMPLETED),  # its file is gone
        ("bbbbbbbbbbb", "opus", DownloadStatus.PENDING),
        ("ccccccccccc", "mp3_320", DownloadStatus.FAILED),
    ):
        [item_id] = manager.add_entries([entry(video_id)], audio_format=fmt)
        item = manager.get_download_item(item_id)
        item.status, item.saved_filepath, item.created_at = status, "C:\\music\\gone.mp3", 5.0
    controller.request_entries([entry(v) for v in ("aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc")], "mp3_320")
    jobs.pop()()
    controller.poll()
    assert controller.duplicate_prompt is None and len(queued(manager)) == 6


@pytest.mark.parametrize("fmt", ["mp3_320", "opus"])
def test_what_is_waiting_counts_however_long_it_waits(real_workbench, fmt):
    controller, manager, jobs = real_workbench
    [item_id] = manager.add_entries([entry("aaaaaaaaaaa")], audio_format=fmt)
    manager.get_download_item(item_id).created_at = 5.0
    assert manager.find_new_duplicates([B, A], fmt, time.time()) == {1: IN_QUEUE}
    assert manager.find_new_duplicates([A], "m4a", time.time()) == {}


def test_failed_recheck_does_not_keep_anybody_from_downloading(real_workbench, monkeypatch):
    controller, manager, jobs = real_workbench
    with monkeypatch.context() as m:
        m.setattr(manager, "get_snapshot", lambda: 1 / 0)
        assert manager.find_new_duplicates([A], "mp3_320", 0.0) == {}


def test_messages_of_several_additions_are_all_shown():
    controller, manager = workbench()
    controller.request_entries([entry("aaaaaaaaaaa"), entry("bbbbbbbbbbb")])
    controller.request_entries([entry("ccccccccccc")])
    controller.poll()
    assert controller.pop_add_message() == ("已加入 2 首；已加入 1 首", False)


def searched(ids):
    controller, manager = workbench()
    controller._candidates = [entry(i) for i in ids]
    controller._phase = "results"
    return controller, manager


def test_selected_songs_are_added_and_the_selection_is_cleared():
    controller, manager = searched(["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"])
    controller.toggle_selected(1)
    controller.toggle_selected(2)
    assert controller.request_selected("opus", False) == 2
    controller.poll()
    assert manager.added == [("entries", [B, C], "opus", False)] and controller.selected == set()


def test_previewed_song_is_added_without_a_selection():
    controller, manager = searched(["aaaaaaaaaaa", "bbbbbbbbbbb"])
    controller.set_preview(1)
    assert controller.request_selected("mp3_320", True) == 1
    controller.poll()
    assert manager.added == [("entries", [B], "mp3_320", True)]


def test_check_that_ends_after_closing_adds_nothing():
    jobs = []
    controller, manager = workbench(run=jobs.append)
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.shutdown()
    jobs[0]()
    assert not controller.poll() and manager.added == []


def test_prompt_cannot_be_answered_after_closing():
    controller, manager = workbench({A: DOWNLOADED})
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.poll()
    prompt = controller.duplicate_prompt
    controller.shutdown()
    controller._prompts = [prompt]
    controller.resolve_duplicates("all")
    assert manager.added == []


def test_nothing_is_added_after_closing():
    jobs = []
    controller, manager = workbench({A: DOWNLOADED}, run=jobs.append)
    controller.request_entries([entry("aaaaaaaaaaa")])
    controller.shutdown()
    jobs[0]()
    controller.poll()
    controller.resolve_duplicates("all")
    assert manager.added == [] and controller.request_entries([entry("bbbbbbbbbbb")]) == 0


def test_the_check_runs_in_the_background():
    started, go_on = threading.Event(), threading.Event()
    controller, manager = workbench(run=lambda fn: threading.Thread(target=fn, daemon=True).start())
    manager.find_duplicates = lambda urls, f=None: (started.set(), go_on.wait(5), {})[2]
    before = time.monotonic()
    controller.request_entries([entry("aaaaaaaaaaa")])
    assert time.monotonic() - before < 0.5 and started.wait(5)
    assert not controller.poll() and manager.added == []
    go_on.set()
    end = time.monotonic() + 5
    while time.monotonic() < end and not manager.added:
        controller.poll()
        time.sleep(0.01)
    assert manager.added


# ---- page logic -----------------------------------------------------------------------------------------------------------


class FakeHistory:
    def __init__(self, count=0):
        self.records = [record(when=float(i)) for i in range(count)]
        self.records = [HistoryRecord(**{**r.__dict__, "id": str(i)}) for i, r in enumerate(self.records)]
        self.searches = []
        self.broken = False
        self.deleted = []

    def search(self, text="", status="", limit=200, offset=0):
        self.searches.append((text, status, limit))
        if self.broken:
            raise sqlite3.OperationalError("locked")
        return self.records[:limit], len(self.records)

    def delete(self, ids):
        self.deleted.extend(ids)
        return 0 if self.broken else 1

    def clear(self):
        if self.broken:
            return False
        self.records = []
        return True


def page(count=0):
    history = FakeHistory(count)
    return HistoryController(history, run_in_thread=lambda fn: fn()), history


def test_page_loads_in_steps():
    controller, history = page(450)
    controller.refresh()
    assert controller.loading and controller.poll() and not controller.loading
    assert len(controller.records) == PAGE_SIZE and controller.has_more
    assert controller.summary() == "共 450 筆，顯示最新的 200 筆"
    controller.load_more()
    controller.load_more()  # ignored while loading
    controller.poll()
    assert len(controller.records) == 400
    controller.load_more()
    controller.poll()
    assert len(controller.records) == 450 and not controller.has_more and controller.summary() == "共 450 筆"
    controller.load_more()
    assert not controller.loading


def test_new_search_starts_from_the_first_page():
    controller, history = page(450)
    controller.refresh()
    controller.poll()
    controller.load_more()
    controller.poll()
    controller.set_text("abc")
    assert history.searches[-1] == ("abc", "", PAGE_SIZE)
    controller.set_status("failed")
    assert history.searches[-1] == ("abc", "failed", PAGE_SIZE)
    count = len(history.searches)
    controller.set_text("abc")
    controller.set_status("failed")
    assert len(history.searches) == count


def test_outdated_results_are_dropped():
    jobs = []
    controller = HistoryController(FakeHistory(3), run_in_thread=jobs.append)
    controller.refresh()
    controller.set_text("new")
    jobs[1]()
    controller.poll()
    controller.records = ["newest"]
    jobs[0]()
    assert not controller.poll() and controller.records == ["newest"]


def test_remove_and_clear_report_their_result_and_reload():
    controller, history = page(2)
    controller.refresh()
    controller.poll()
    assert controller.total == 2
    controller.remove("1")
    assert history.deleted == ["1"]
    controller.poll()
    controller.poll()
    assert controller.message == MSG_REMOVED and controller.summary().startswith(MSG_REMOVED)
    controller.clear_all()
    controller.poll()
    controller.poll()
    assert controller.message == MSG_CLEARED and controller.total == 0
    history.broken = True
    controller.remove("1")
    controller.poll()
    assert controller.message == MSG_CHANGE_FAILED


def test_unreadable_history_has_a_message():
    controller, history = page(2)
    history.broken = True
    controller.refresh()
    controller.poll()
    assert controller.error == MSG_UNREADABLE == controller.summary() and controller.records == []
    history.broken = False
    controller.refresh()
    controller.poll()
    assert controller.error == "" and len(controller.records) == 2


def test_nothing_happens_after_closing():
    jobs = []
    controller = HistoryController(FakeHistory(2), run_in_thread=jobs.append)
    controller.refresh()
    controller.shutdown()
    jobs[0]()
    assert not controller.poll() and controller.records == []
    controller.refresh()
    controller.clear_all()
    assert len(jobs) == 1


@pytest.mark.parametrize("when", [0.0, -1e30, 1e30, float("nan")])
def test_odd_times_do_not_break_the_page(when):
    assert len(describe_record(record(when=when))) == 5


def test_cells():
    r = HistoryRecord("1", A, "", "failed", "aaaaaaaaaaa", "opus", "U", "", "", "", 0.0)
    assert describe_record(r)[1:] == (A, "U", "OPUS", "失敗")
    assert dc.DEFAULT_AUDIO_FORMAT == "mp3_320"
