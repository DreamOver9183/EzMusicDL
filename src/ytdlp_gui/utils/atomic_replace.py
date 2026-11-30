# -*- coding: utf-8 -*-
"""os.replace that survives the moment in which another program has the target open."""

import os
import time
from pathlib import Path
from typing import Union

ATTEMPTS = 20
DELAY_S = 0.05


def replace_file(source: Union[str, Path], target: Union[str, Path]) -> None:
    """
    Windows refuses to replace a file that a virus scanner, indexer or backup program is reading.
    That takes moments, and without another attempt the new content would be lost.
    """
    for attempt in range(ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(DELAY_S)
