# -*- coding: utf-8 -*-
"""Shared exception for lossless volume adjustment. Messages are shown to the user as is."""


class GainError(Exception):
    """The file cannot be adjusted. str(exc) is a fixed Traditional Chinese message."""
