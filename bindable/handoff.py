"""Hand a step to the person in the browser, then wait for it and go on.

The person signs in, accepts the terms, accepts Principal accountability and
approves a Gate connection in the browser, on Bindable's own pages. The tool
only shows the link, opens it, and asks Bindable whether the step is done. It
never accepts anything on the person's behalf.
"""

from __future__ import annotations

import contextlib
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from .errors import Waiting
from .output import Output

T = TypeVar("T")


@dataclass
class Pending:
    """Not done yet. ``status`` is a short code; ``message`` is for the person."""

    status: str
    message: str | None = None


@dataclass
class Done(Generic[T]):
    value: T


@dataclass
class Options:
    open_browser: bool = True
    wait: bool = True
    timeout: float = 900.0
    interval: float = 3.0
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    opener: Callable[[str], object] = webbrowser.open


def hand_off(
    out: Output,
    options: Options,
    *,
    step: str,
    what: str,
    url: str | None,
    check: Callable[[], Pending | Done[T]],
    extra: dict[str, object] | None = None,
    note: str | None = None,
) -> T:
    """Show and open ``url`` for ``what``, then call ``check`` until it is done.

    With ``options.wait`` false, or when the wait runs out, raise ``Waiting``:
    the same command, run again, resumes.
    """
    if url:
        out.say(f"{what}:")
        out.say(f"  {url}")
        if note:
            out.say(note)
        if options.open_browser:
            with contextlib.suppress(Exception):  # no browser is fine: the link is shown
                options.opener(url)
    first = check()
    if isinstance(first, Done):
        return first.value
    if not options.wait:
        raise Waiting(
            first.message
            or f"Waiting for you to {what[0].lower()}{what[1:]}. Run the command again when done.",
            step=step, status=first.status, url=url, **(extra or {}),
        )
    shown = None
    deadline = options.clock() + options.timeout
    link_shown_at = options.clock()
    spinner = Spinner(out)
    if spinner.on:
        spinner.start()
    else:
        out.say(WAITING_LINE)
    state: Pending | Done[T] = first
    try:
        while isinstance(state, Pending):
            if state.message and state.message != shown:
                spinner.say(state.message)
                shown = state.message
            if options.clock() >= deadline:
                raise Waiting(
                    "Stopped waiting. Nothing is lost: run the same command again to go on.",
                    step=step, status=state.status, url=url, **(extra or {}),
                )
            if url and options.clock() - link_shown_at >= REPEAT_LINK_AFTER:
                spinner.say(f"Still waiting. The link again:\n  {url}")
                link_shown_at = options.clock()
            spinner.wait(options, options.interval)
            state = check()
    finally:
        spinner.stop()
    return state.value


WAITING_LINE = "Waiting for you to accept in the browser (Ctrl+C to cancel)"
REPEAT_LINK_AFTER = 60.0
FRAMES = "|/-\\"


class Spinner:
    """A turning mark beside the waiting line, on a terminal only. Anywhere
    else the line is said once, so logs and agents read it plainly."""

    def __init__(self, out: Output) -> None:
        self.out = out
        self.stream = out.err
        self.on = _isatty(self.stream) and not out.as_json
        self.frame = 0

    def start(self) -> None:
        self._draw()

    def _draw(self) -> None:
        mark = FRAMES[self.frame % len(FRAMES)]
        self.stream.write(f"\r{mark} {WAITING_LINE}")
        self.stream.flush()

    def _clear(self) -> None:
        self.stream.write("\r" + " " * (len(WAITING_LINE) + 2) + "\r")
        self.stream.flush()

    def say(self, text: str) -> None:
        if self.on:
            self._clear()
        self.out.say(text)
        if self.on:
            self._draw()

    def wait(self, options: Options, seconds: float) -> None:
        if not self.on:
            options.sleep(seconds)
            return
        until = options.clock() + seconds
        while options.clock() < until:
            options.sleep(min(0.1, max(until - options.clock(), 0.0)))
            self.frame += 1
            self._draw()

    def stop(self) -> None:
        if self.on:
            self._clear()


def _isatty(stream: object) -> bool:
    try:
        return bool(stream.isatty())  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        return False
