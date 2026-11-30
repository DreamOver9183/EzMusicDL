# -*- coding: utf-8 -*-
"""Import a module on first use. Behaves like the module itself, also for patching in tests."""

import importlib
from typing import Any


class LazyModule:
    def __init__(self, name: str):
        object.__setattr__(self, "_lazy_name", name)

    def __getattr__(self, attribute: str) -> Any:
        return getattr(importlib.import_module(object.__getattribute__(self, "_lazy_name")), attribute)

    def __setattr__(self, attribute: str, value: Any) -> None:
        setattr(importlib.import_module(object.__getattribute__(self, "_lazy_name")), attribute, value)

    def __delattr__(self, attribute: str) -> None:
        delattr(importlib.import_module(object.__getattribute__(self, "_lazy_name")), attribute)


# Takes about 0.2 s to import; needed only once something is sent over the network or has failed
requests = LazyModule("requests")
