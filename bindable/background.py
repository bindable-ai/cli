"""Whether the terminal's background is dark, light or unknown.

The only way to know is to ask the terminal (the OSC 11 query) and read its
answer from the keyboard's own input. That is done only where it is safe:

- both ends are the same local terminal, and this is its foreground program;
- the terminal is one known to answer at once, with no multiplexer or remote
  session in between, so that no answer can arrive late;
- nothing is already typed and waiting.

The answer is awaited for at most ``TIMEOUT`` seconds, and input is read only
once enough of it is there to be the answer; without one, nothing is read. The
terminal is told not to echo the answer while it is awaited, and is put back
exactly as it was. Everywhere else the background is ``unknown``.
"""

from __future__ import annotations

import os
import re
import sys
import time
from typing import TextIO

DARK, LIGHT, UNKNOWN = "dark", "light", "unknown"

TIMEOUT = 0.1
QUERY = b"\x1b]11;?\x1b\\"
ANSWER = re.compile(
    rb"\x1b\]11;rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})"
    rb"(?:/[0-9a-fA-F]{1,4})?(?:\x07|\x1b\\)")
#: The shortest answer a terminal gives: two digits a colour, one byte to end it.
SHORTEST = len(b"\x1b]11;rgb:00/00/00\x07")

ANSWERING_PROGRAMS = frozenset({"Apple_Terminal", "iTerm.app", "WezTerm", "ghostty"})
ANSWERING_TERMS = frozenset({"alacritty", "foot", "xterm-ghostty", "xterm-kitty"})
IN_BETWEEN = ("TMUX", "STY", "SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")


def background(stdin: TextIO, stdout: TextIO) -> str:
    """``dark``, ``light`` or ``unknown``. Never raises."""
    if not _answers():
        return UNKNOWN
    try:
        stdout.flush()
        return shade(_ask(stdin.fileno(), stdout.fileno()))
    except (AttributeError, ImportError, OSError, ValueError):
        return UNKNOWN


def shade(answer: bytes) -> str:
    found = ANSWER.search(answer)
    if not found:
        return UNKNOWN
    red, green, blue = (int(c, 16) / (16 ** len(c) - 1) for c in found.groups())
    return LIGHT if 0.299 * red + 0.587 * green + 0.114 * blue >= 0.5 else DARK


def _answers() -> bool:
    if any(os.environ.get(name) for name in IN_BETWEEN):
        return False
    return (os.environ.get("TERM_PROGRAM") in ANSWERING_PROGRAMS
            or os.environ.get("TERM") in ANSWERING_TERMS)


def _ask(keys: int, screen: int) -> bytes:
    """The terminal's answer, or nothing."""
    if sys.platform == "win32":
        return b""
    import termios

    if not (os.isatty(keys) and os.isatty(screen) and os.ttyname(keys) == os.ttyname(screen)):
        return b""
    if os.tcgetpgrp(keys) != os.getpgrp() or _waiting(keys):
        return b""
    saved = termios.tcgetattr(keys)
    quiet = termios.tcgetattr(keys)
    quiet[3] &= ~(termios.ICANON | termios.ECHO)  # Ctrl-C still works
    try:
        termios.tcsetattr(keys, termios.TCSANOW, quiet)
        if _waiting(keys):  # part of a line, typed before the question
            return b""
        os.write(screen, QUERY)
        return _await(keys)
    finally:
        termios.tcsetattr(keys, termios.TCSANOW, saved)


def _await(keys: int) -> bytes:
    end = time.monotonic() + TIMEOUT
    answer = b""
    while time.monotonic() < end:
        waiting = _waiting(keys)
        if waiting and (answer or waiting >= SHORTEST):
            answer += os.read(keys, waiting)
            if ANSWER.search(answer):
                break
        else:
            time.sleep(0.001)
    return answer


def _waiting(keys: int) -> int:
    """How many bytes of input are waiting. Reads none of them."""
    import array
    import fcntl
    import termios

    count = array.array("i", [0])
    fcntl.ioctl(keys, termios.FIONREAD, count)
    return count[0]
