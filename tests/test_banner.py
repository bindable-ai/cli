"""The banner: the logo exactly as supplied, where it is shown and where the
one line stands in for it, and a question to the terminal that leaves the
person's input alone."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bindable import background as ground
from bindable import banner as top
from bindable.background import DARK, LIGHT, UNKNOWN
from bindable.cli import top_help
from tests.conftest import Fake, Terminal

BLUE, WHITE, NAVY = (63, 115, 255), (255, 255, 255), (11, 21, 53)
SUPPLIED = "dd92e4fa508d52d887f2abb7ceda7b2544680ee46e385e775fc2576fc044ef94"
ROWS = [
    "██  █████▄",
    "██  ██  ██",
    "██  █████",
    "██  ██  ██",
    "██  █████▀ ",
    "██         ██",
    " ▀█████████▀",
]
ART = "█████▄"
Cell = tuple[str, "tuple[int, ...] | None", "tuple[int, ...] | None"]


def cells(line: str) -> list[Cell]:
    """Each character with its colour and its background, as a terminal has them."""
    front = back = None
    out: list[Cell] = []
    for code, char in re.findall(r"\x1b\[([\d;]*)m|(.)", line):
        if char:
            out.append((char, front, back))
        elif code == "0":
            front = back = None
        else:
            layer, two, *rgb = (int(n) for n in code.split(";"))
            assert two == 2
            if layer == 38:
                front = tuple(rgb)
            else:
                assert layer == 48
                back = tuple(rgb)
    assert front is None and back is None, "the row ends with a reset"
    return out


@pytest.fixture
def capable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.setenv("COLUMNS", "80")


# ---------------------------------------------------------------- the logo


def test_the_asset_is_the_one_supplied() -> None:
    data = (Path(top.__file__).parent / top.ASSET).read_bytes()
    assert hashlib.sha256(data).hexdigest() == SUPPLIED
    asset = top.logo()
    assert ["".join(p["text"] for p in row) for row in asset["rows"]] == ROWS
    assert (asset["width"], asset["height"]) == (13, 7)


@pytest.mark.parametrize(("shade", "letter", "box"), [
    (DARK, WHITE, None), (LIGHT, NAVY, None), (UNKNOWN, WHITE, NAVY)])
def test_each_variant_has_the_exact_palette_and_geometry(
        shade: str, letter: Any, box: Any) -> None:
    asset = top.logo()
    lines = top.draw(asset, shade).split("\n")
    assert len(lines) == 7
    for line, row, text in zip(lines, asset["rows"], ROWS, strict=True):
        assert line.endswith(top.RESET)
        drawn = cells(line)
        shown = "".join(c for c, _, _ in drawn)
        assert shown == (text.ljust(13) if box else text)
        assert {back for _, _, back in drawn} == {box}
        roles = [part["role"] for part in row for _ in part["text"]]
        for (_, front, _), role in zip(drawn, roles, strict=False):
            if role != "space":
                assert front == {"accent": BLUE, "letter": letter}[role]


# ---------------------------------------------------------------- where it is shown


@pytest.mark.parametrize("words", [(), ("--help",), ("menu",), ("status",), ("setup",)])
def test_a_terminal_of_80_columns_shows_the_logo_once(
        words: tuple[str, ...], run: Any, capable: None, monkeypatch: Any) -> None:
    monkeypatch.setattr("bindable.cli.choose", lambda *a, **k: None)
    shown = run(*words, tty=True).out
    assert shown.startswith(top.draw(top.logo(), UNKNOWN) + "\n")
    assert shown.count(ART) == 1
    assert top.NAME not in shown


def test_status_from_the_menu_does_not_repeat_it(
        run: Any, capable: None, monkeypatch: Any) -> None:
    monkeypatch.setattr("bindable.cli.choose", lambda *a, **k: 6)
    assert run("menu", tty=True).out.count(ART) == 1


@pytest.mark.parametrize("words", [("auth", "status"), ("doctor",), ("config", "show")])
def test_no_other_command_shows_a_banner(words: tuple[str, ...], run: Any, capable: None) -> None:
    shown = run(*words, tty=True).out
    assert ART not in shown and top.NAME not in shown


@pytest.mark.parametrize("env", [
    {"NO_COLOR": "1"}, {"TERM": "dumb"}, {"COLUMNS": "60"}, {"COLUMNS": "79"},
    {"COLORTERM": ""}])
def test_the_one_line_stands_in(
        env: dict[str, str], run: Any, capable: None, monkeypatch: Any) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    for words in ((), ("--help",), ("status",)):
        shown = run(*words, tty=True).out
        assert shown.startswith("BINDABLE AI\n")
        assert "\x1b" not in shown and ART not in shown


@pytest.mark.parametrize("words", [(), ("--help",), ("status",), ("setup",)])
def test_a_pipe_gets_the_one_line(words: tuple[str, ...], run: Any, capable: None) -> None:
    shown = run(*words).out
    assert shown.startswith("BINDABLE AI\n")
    assert "\x1b" not in shown and ART not in shown


def test_a_terminal_without_the_characters_gets_the_one_line(capable: None) -> None:
    class Latin(Terminal):
        encoding = "latin-1"

    assert top.banner(Latin(), io.StringIO()) == top.NAME


def test_the_help_text_is_otherwise_unchanged(run: Any, capable: None) -> None:
    assert run("--help").out == f"BINDABLE AI\n\n{top_help()}"
    assert run("--help", tty=True).out.endswith(f"m\n\n{top_help()}")
    assert run("--json", "--help", tty=True).out == top_help()


@pytest.mark.parametrize("words", [(), ("status",), ("setup",), ("menu",)])
def test_json_has_no_banner_at_all(
        words: tuple[str, ...], run: Any, fake: Fake, capable: None) -> None:
    result = run("--json", *words, tty=True)
    json.loads(result.out)
    for text in (result.out, result.err):
        assert ART not in text and top.NAME not in text and "\x1b" not in text


def test_importing_prints_nothing() -> None:
    done = subprocess.run(
        [sys.executable, "-c", "import bindable, bindable.cli, bindable.banner"],
        capture_output=True, check=True)
    assert (done.stdout, done.stderr) == (b"", b"")


# ---------------------------------------------------------------- asking the terminal


@pytest.mark.parametrize(("answer", "shade"), [
    (b"\x1b]11;rgb:0000/0000/0000\x1b\\", DARK),
    (b"\x1b]11;rgb:ffff/ffff/ffff\x07", LIGHT),
    (b"\x1b]11;rgb:0b/15/35\x07", DARK),
    (b"\x1b]11;rgba:fdfd/f6f6/e3e3/ffff\x1b\\", LIGHT),
    (b"", UNKNOWN),
    (b"\x1b]11;rgb:zz", UNKNOWN),
])
def test_the_answer_is_read_as_dark_or_light(answer: bytes, shade: str) -> None:
    assert ground.shade(answer) == shade


class Window:
    """A real pseudo-terminal. The test is the terminal and the person at it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import pty

        self.far, near = pty.openpty()
        self.near = near
        self.stdin = open(near, encoding="utf-8", closefd=False)  # noqa: SIM115
        self.stdout = open(near, "w", encoding="utf-8", closefd=False)  # noqa: SIM115
        # The test is not this terminal's foreground program; say that it is.
        monkeypatch.setattr(os, "tcgetpgrp", lambda fd: os.getpgrp())
        monkeypatch.setenv("TERM_PROGRAM", "ghostty")
        for name in ground.IN_BETWEEN:
            monkeypatch.delenv(name, raising=False)

    def settings(self) -> Any:
        import termios

        found = termios.tcgetattr(self.near)
        # macOS notes here, by itself, that it will look at the input again on
        # the next read, and then clears it. It is not a setting.
        found[3] &= ~getattr(termios, "PENDIN", 0)
        return found

    def seen(self) -> bytes:
        """What has reached the screen."""
        import select

        got = b""
        while select.select([self.far], [], [], 0.05)[0]:
            got += os.read(self.far, 1024)
        return got

    def ask(self, *, answer: bytes = b"") -> str:
        def reply() -> None:
            asked = b""
            while ground.QUERY not in asked:
                asked += os.read(self.far, 1024)
            os.write(self.far, answer)

        terminal = threading.Thread(target=reply, daemon=True)
        if answer:
            terminal.start()
        shade = ground.background(self.stdin, self.stdout)
        if answer:
            terminal.join(2)
        return shade

    def close(self) -> None:
        self.stdin.close()
        self.stdout.close()
        os.close(self.near)
        os.close(self.far)


@pytest.fixture
def window(monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    if sys.platform == "win32":
        pytest.skip("there are no pseudo-terminals")
    made = Window(monkeypatch)
    yield made
    made.close()


@pytest.mark.parametrize(("answer", "shade"), [
    (b"\x1b]11;rgb:1e1e/1e1e/1e1e\x1b\\", DARK), (b"\x1b]11;rgb:ffff/ffff/ffff\x07", LIGHT)])
def test_a_terminal_that_answers(
        answer: bytes, shade: str, window: Window, monkeypatch: Any) -> None:
    monkeypatch.setattr(ground, "TIMEOUT", 2.0)  # a slow test machine
    before = window.settings()
    assert window.ask(answer=answer) == shade
    assert window.settings() == before
    assert ground._waiting(window.near) == 0, "nothing of the answer is left as input"
    assert b"rgb" not in window.seen(), "the answer is not echoed"


def test_no_answer_in_time_leaves_the_input_untouched(window: Window) -> None:
    import termios

    before, exactly = window.settings(), termios.tcgetattr(window.near)
    typed = threading.Timer(0.03, os.write, (window.far, b"yes\n"))
    typed.start()
    started = time.monotonic()
    assert window.ask() == UNKNOWN
    assert ground.TIMEOUT <= 0.1
    assert time.monotonic() - started < 1
    typed.join()
    assert window.settings() == before
    assert window.stdin.readline() == "yes\n"
    assert termios.tcgetattr(window.near) == exactly


@pytest.mark.parametrize("typed", [b"status\n", b"sta"])
def test_input_already_typed_is_left_and_nothing_is_asked(typed: bytes, window: Window) -> None:
    os.write(window.far, typed)
    time.sleep(0.05)
    assert window.ask() == UNKNOWN
    assert ground.QUERY not in window.seen()
    if not typed.endswith(b"\n"):
        os.write(window.far, b"\n")
    assert window.stdin.readline().encode() == typed.rstrip(b"\n") + b"\n"


@pytest.mark.parametrize(("name", "value"), [
    ("TMUX", "/tmp/tmux,1,0"), ("SSH_CONNECTION", "somewhere"),  # noqa: S108
    ("TERM_PROGRAM", "another")])
def test_a_terminal_that_may_not_answer_is_not_asked(
        name: str, value: str, window: Window, monkeypatch: Any) -> None:
    monkeypatch.setenv(name, value)
    assert window.ask() == UNKNOWN
    assert window.seen() == b""


def test_a_program_in_the_background_does_not_ask(window: Window, monkeypatch: Any) -> None:
    monkeypatch.setattr(os, "tcgetpgrp", lambda fd: os.getpgrp() + 1)
    assert window.ask() == UNKNOWN
    assert window.seen() == b""
