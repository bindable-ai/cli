"""What ``bindable`` with no arguments shows: the banner, the line from the
website, and the command groups."""

from __future__ import annotations

import os
from typing import TextIO

LETTERS = r"""
 ____  _           _       _     _         _    ___
| __ )(_)_ __   __| | __ _| |__ | | ___   / \  |_ _|
|  _ \| | '_ \ / _` |/ _` | '_ \| |/ _ \ / _ \  | |
| |_) | | | | | (_| | (_| | |_) | |  __// ___ \ | |
|____/|_|_| |_|\__,_|\__,_|_.__/|_|\___/_/   \_\___|
"""[1:]

TAGLINE = "Tag, track, and control your agents across domains and ecosystems."

BLUE = "\033[1;38;2;46;91;255m"
RESET = "\033[0m"


def colour(stream: TextIO) -> bool:
    """Colour only on a terminal, and never with ``NO_COLOR`` or ``TERM=dumb``."""
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def banner(stream: TextIO) -> str:
    if colour(stream):
        return f"{BLUE}{LETTERS}{RESET}"
    return LETTERS
