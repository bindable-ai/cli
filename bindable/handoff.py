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
    state: Pending | Done[T] = first
    while isinstance(state, Pending):
        if state.message and state.message != shown:
            out.say(state.message)
            shown = state.message
        if options.clock() >= deadline:
            raise Waiting(
                "Stopped waiting. Nothing is lost: run the same command again to go on.",
                step=step, status=state.status, url=url, **(extra or {}),
            )
        options.sleep(options.interval)
        state = check()
    return state.value
