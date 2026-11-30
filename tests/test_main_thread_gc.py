# -*- coding: utf-8 -*-
"""Cycles are only collected on the main thread (M18)."""

import gc
import threading

import pytest

from ytdlp_gui.gui.main_thread_gc import FULL_EVERY, MainThreadGC


class Root:
    def __init__(self):
        self.jobs = {}
        self.cancelled = []

    def after(self, ms, func):
        self.jobs["job"] = func
        return "job"

    def after_cancel(self, job):
        self.cancelled.append(job)
        self.jobs.pop(job, None)


@pytest.fixture(autouse=True)
def gc_state():
    was = gc.isenabled()
    yield
    gc.enable() if was else gc.disable()


class Cycle:
    collected_on = []

    def __init__(self):
        self.me = self

    def __del__(self):
        Cycle.collected_on.append(threading.current_thread())


def test_background_allocations_do_not_collect_but_the_main_thread_does():
    Cycle.collected_on = []
    root = Root()
    collector = MainThreadGC(root)
    Cycle()
    thread = threading.Thread(target=lambda: [[] for _ in range(200_000)] and None)
    thread.start()
    thread.join()
    assert Cycle.collected_on == []
    for _ in range(FULL_EVERY):
        root.jobs.pop("job")()  # every run has to schedule the next one
    assert Cycle.collected_on == [threading.main_thread()]
    collector.stop()


def test_stop_restores_the_previous_state_and_collects_the_rest():
    Cycle.collected_on = []
    gc.enable()
    root = Root()
    collector = MainThreadGC(root)
    assert not gc.isenabled()
    Cycle()
    collector.stop()
    assert gc.isenabled() and root.cancelled == ["job"] and not root.jobs
    assert Cycle.collected_on == [threading.main_thread()]
