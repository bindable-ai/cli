"""The repository says nothing it must not: in any file, commit message or
branch name. The words are listed in ``release/wording.py``, as fingerprints."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))

import wording  # noqa: E402

LICENSE_SHA256 = "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True,
                          text=True).stdout


def _in_git() -> bool:
    return (ROOT / ".git").exists()


def _report(where: str, text: str) -> list[str]:
    return [f"{where}:{line}: {what}" + (f": {shown}" if shown else "")
            for line, what, shown in wording.hits(text)]


@pytest.mark.skipif(not _in_git(), reason="needs the git checkout")
def test_no_file_says_it() -> None:
    names = _git("ls-files", "--cached", "--others", "--exclude-standard").split("\n")
    hits: list[str] = []
    for name in filter(None, names):
        path = ROOT / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        if name == "LICENSE" and hashlib.sha256(data).hexdigest() == LICENSE_SHA256:
            continue
        hits += _report(f"{name} (name)", name)
        try:
            hits += _report(name, data.decode("utf-8"))
        except UnicodeDecodeError:
            hits.append(f"{name}: not readable as text")
    assert hits == []


@pytest.mark.skipif(not _in_git(), reason="needs the git checkout")
def test_no_commit_message_says_it() -> None:
    hits: list[str] = []
    for entry in _git("log", "--format=%H%x00%B%x01").split("\x01"):
        if entry.strip():
            commit, _, message = entry.strip().partition("\x00")
            hits += _report(f"commit {commit[:7]}", message)
    assert hits == []


@pytest.mark.skipif(not _in_git(), reason="needs the git checkout")
def test_no_branch_name_says_it() -> None:
    names = [os.environ.get("GITHUB_HEAD_REF", ""), os.environ.get("GITHUB_REF_NAME", ""),
             _git("branch", "--show-current").strip()]
    hits = [h for name in names if name for h in _report(f"branch {name}", name)]
    assert hits == []


@pytest.mark.parametrize("text", [
    # Put together at run time, so this file does not say them itself.
    "see https://" + "staging.bindable" + "-ai.com/x",
    "a key like XYZ" + "-123",
    "the run abc-def" + "-001",
    "host at 10.0.0" + ".1",
    "app.azure" + "websites.net",
])
def test_the_shapes_are_found(text: str) -> None:
    assert wording.hits(text)


@pytest.mark.parametrize("text", [
    "https://bindable-ai.com",
    "https://api.bindable-ai.com/v1/status",
    "https://mcp.bindable-ai.com/mcp",
    "https://staging-api.bindable-ai.com/v1/status",
    "agent_id display_name public_key registration_id",
    "Tag, track, and control your agents across domains and ecosystems.",
    "release 0.19.1, P-256, UTF-8",
])
def test_what_the_tool_needs_is_allowed(text: str) -> None:
    assert wording.hits(text) == []
