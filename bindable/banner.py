"""The banner: the Bindable logo on a terminal that can show it, and one line
of text everywhere else.

The logo is ``bindable-terminal-logo.json``, drawn exactly as it is there. It
is read only when it is drawn.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from importlib import resources
from typing import Any, TextIO

from .background import DARK, LIGHT, background

ASSET = "bindable-terminal-logo.json"
NAME = "BINDABLE AI"
TAGLINE = "Tag, track, and control your agents across domains and ecosystems."

COLUMNS = 80
RESET = "\033[0m"


def colour(stream: TextIO) -> bool:
    """Colour only on a terminal, and never with ``NO_COLOR`` or ``TERM=dumb``."""
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def banner(stream: TextIO, stdin: TextIO | None = None) -> str:
    """The logo or the one line, without a line end."""
    if not (colour(stream) and _exact_colours(stream) and _columns(stream) >= COLUMNS
            and _has_blocks(stream)):
        return NAME
    return draw(logo(), background(stdin or sys.stdin, stream))


def logo() -> dict[str, Any]:
    text = resources.files(__package__).joinpath(ASSET).read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text)
    return loaded


def draw(asset: dict[str, Any], shade: str) -> str:
    """The logo for a dark, a light or an unknown background. For an unknown
    one it brings its own: a box as wide as the logo, and no wider."""
    palette = asset["palette"]
    boxed = shade not in (DARK, LIGHT)
    letter = palette["letterLightBackground" if shade == LIGHT else "letterDarkBackground"]
    colours = {"accent": _sgr(38, palette["accent"]), "letter": _sgr(38, letter), "space": ""}
    rows = []
    for row in asset["rows"]:
        line = "".join(colours[part["role"]] + part["text"] for part in row)
        if boxed:
            used = sum(len(part["text"]) for part in row)
            line = _sgr(48, palette["fallbackBackground"]) + line + " " * (asset["width"] - used)
        rows.append(line + RESET)
    return "\n".join(rows)


def _sgr(layer: int, colour: str) -> str:
    red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return f"\033[{layer};2;{red};{green};{blue}m"


def _exact_colours(stream: TextIO) -> bool:
    """Whether the terminal says it shows any colour, not only a fixed few."""
    if sys.platform == "win32" and not _windows_reads_ansi(stream):
        return False
    return (os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit")
            or os.environ.get("TERM", "").endswith("-direct")
            or bool(os.environ.get("WT_SESSION")))


def _windows_reads_ansi(stream: TextIO) -> bool:
    """Asks the console whether ANSI codes are on. Does not turn them on."""
    try:
        import ctypes
        import msvcrt

        mode = ctypes.c_ulong()
        handle = getattr(msvcrt, "get_osfhandle")(stream.fileno())  # noqa: B009
        kernel = getattr(ctypes, "windll").kernel32  # noqa: B009
        known = kernel.GetConsoleMode(ctypes.c_void_p(handle), ctypes.byref(mode))
        return bool(known and mode.value & 0x0004)
    except (AttributeError, ImportError, OSError, ValueError):
        return False


def _columns(stream: TextIO) -> int:
    try:
        columns = os.get_terminal_size(stream.fileno()).columns
    except (AttributeError, OSError, ValueError):
        columns = 0
    return columns or shutil.get_terminal_size().columns


def _has_blocks(stream: TextIO) -> bool:
    try:
        "█▄▀".encode(getattr(stream, "encoding", None) or "utf-8")
    except (LookupError, UnicodeEncodeError):
        return False
    return True
