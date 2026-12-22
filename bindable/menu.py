"""A plain text menu: arrow keys (or j/k) to move, Enter to choose, q to leave.

Where the terminal cannot be put in raw mode, it falls back to numbers.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from typing import TextIO

UP, DOWN, ENTER, QUIT = "up", "down", "enter", "quit"


def choose(title: str, options: Sequence[str], *, out: TextIO | None = None,
           read_key: Callable[[], str] | None = None) -> int | None:
    """The index chosen, or None when the person leaves."""
    out = out or sys.stdout
    reader = read_key or _raw_reader()
    if reader is None:
        return _numbered(title, options, out)
    index = 0
    drawn = False
    while True:
        if drawn:
            out.write(f"\x1b[{len(options) + 1}A")
        out.write(f"\x1b[2K{title}\n")
        for i, option in enumerate(options):
            marker = ">" if i == index else " "
            out.write(f"\x1b[2K {marker} {option}\n")
        out.flush()
        drawn = True
        key = reader()
        if key == UP:
            index = (index - 1) % len(options)
        elif key == DOWN:
            index = (index + 1) % len(options)
        elif key == ENTER:
            return index
        elif key == QUIT:
            return None


def _numbered(title: str, options: Sequence[str], out: TextIO) -> int | None:
    out.write(f"{title}\n")
    out.writelines(f"  {i}. {option}\n" for i, option in enumerate(options, start=1))
    out.write("Number (Enter to leave): ")
    out.flush()
    answer = sys.stdin.readline().strip()
    if answer.isdigit() and 1 <= int(answer) <= len(options):
        return int(answer) - 1
    return None


def _raw_reader() -> Callable[[], str] | None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        import termios
        import tty
    except ImportError:
        return _windows_reader()

    def read() -> str:
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            first = sys.stdin.read(1)
            if first == "\x1b":
                rest = sys.stdin.read(2)
                return {"[A": UP, "[B": DOWN}.get(rest, "")
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        return _plain_key(first)

    return read


def _windows_reader() -> Callable[[], str] | None:
    try:
        import msvcrt
    except ImportError:
        return None

    getwch: Callable[[], str] = getattr(msvcrt, "getwch")  # noqa: B009 - Windows only

    def read() -> str:
        first = getwch()
        if first in ("\x00", "\xe0"):
            return {"H": UP, "P": DOWN}.get(getwch(), "")
        return _plain_key(first)

    return read


def _plain_key(key: str) -> str:
    if key in ("\r", "\n"):
        return ENTER
    if key in ("q", "Q", "\x03", "\x04", "\x1b"):
        return QUIT
    return {"k": UP, "j": DOWN}.get(key, "")
