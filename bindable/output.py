"""How a command speaks: text for a person, or one JSON object for an agent.

With ``--json`` the only thing on standard output is one JSON object, and
everything said along the way goes to standard error, so an agent can read
the answer without parsing prose:

    {"ok": true,  "command": "status", "api": "...", "env": "...", "result": {...}}
    {"ok": false, "command": "auth login", "api": "...", "env": "...",
     "error": {"code": "...", "message": "...", ...}}
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from typing import Any, TextIO

from .errors import Stop


class Output:
    def __init__(
        self,
        *,
        as_json: bool,
        command: str,
        api: str,
        env: str = "custom",
        out: TextIO | None = None,
        err: TextIO | None = None,
        stdin: TextIO | None = None,
    ) -> None:
        self.as_json = as_json
        self.command = command
        self.api = api
        self.env = env
        self.out = out or sys.stdout
        self.err = err or sys.stderr
        self.stdin = stdin or sys.stdin

    @property
    def interactive(self) -> bool:
        """A person is at the keyboard: not ``--json``, and both ends are a terminal."""
        if self.as_json:
            return False
        return _isatty(self.stdin) and _isatty(self.out)

    def say(self, line: str = "") -> None:
        """Something for the person, said along the way."""
        print(line, file=self.err if self.as_json else self.out, flush=True)

    def ask_yes(self, question: str) -> bool:
        """Ask a yes-or-no question; anything but yes is no."""
        print(f"{question} [y/N] ", end="", file=self.out, flush=True)
        answer = self.stdin.readline().strip().lower()
        return answer in ("y", "yes")

    def ask_text(self, question: str) -> str:
        print(f"{question}: ", end="", file=self.out, flush=True)
        return self.stdin.readline().strip()

    def done(
        self, result: Mapping[str, Any], lines: Sequence[str] = (), *, ok: bool = True
    ) -> None:
        """The answer. ``ok`` is false only when the command ran but its answer
        is a no, such as a record that does not verify."""
        if self.as_json:
            payload = {"ok": ok, "command": self.command, "api": self.api, "env": self.env,
                       "result": result}
            print(json.dumps(payload, indent=2, sort_keys=True), file=self.out)
        else:
            for line in lines:
                print(line, file=self.out)

    def failed(self, stop: Stop) -> int:
        if self.as_json:
            error = {"code": stop.code, "message": stop.message, **stop.details}
            payload = {"ok": False, "command": self.command, "api": self.api, "env": self.env,
                       "error": error}
            print(json.dumps(payload, indent=2, sort_keys=True), file=self.out)
        else:
            for line in (stop.message, *stop.lines):
                print(line, file=self.err)
            request_id = stop.details.get("request_id")
            if request_id:
                print(f"Request id, to quote if you report this: {request_id}", file=self.err)
        return stop.exit_code


def _isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False
