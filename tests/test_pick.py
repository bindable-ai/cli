"""Which agent a command is for when none is named, and picking a Receipt from
the list."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from bindable import cli, errors
from tests.conftest import Fake, recorded

ONE = "did:webvh:QmFakeOne:api.fake.test:agents:one"
TWO = "did:webvh:QmFakeTwo:api.fake.test:agents:two"
OLD = "did:webvh:QmFakeOld:api.fake.test:agents:old"

#: Every command for one agent, and how to name the agent in it.
COMMANDS: list[tuple[list[str], list[str]]] = [
    (["agent", "show"], []),
    (["agent", "retire"], []),
    (["agent", "credential"], ["--agent"]),
    (["gate", "install"], ["--agent"]),
    (["gate", "connect", "--client", "claude-code"], ["--agent"]),
    (["gate", "status"], ["--agent"]),
    (["receipt", "list"], ["--agent"]),
]
every_command = pytest.mark.parametrize(("words", "flag"), COMMANDS,
                                        ids=[" ".join(w[:2]) for w, _ in COMMANDS])


def add(fake: Fake, agent_id: str, name: str, state: str = "active") -> None:
    agent = recorded("agent")
    agent.update(agent_id=agent_id, did=agent_id, display_name=name, state=state,
                 did_web="did:web:api.fake.test:agents:" + agent_id.rsplit(":", 1)[1])
    fake.agents[agent_id] = agent


@pytest.fixture
def two(signed_in: Fake) -> Fake:
    add(signed_in, ONE, "Docs helper")
    add(signed_in, TWO, "Mail helper")
    add(signed_in, OLD, "Old helper", state="retired")
    signed_in.authority.add(TWO)
    return signed_in


def text_after(shown: str, question: str) -> str:
    return shown.split(question, 1)[1]


# ---------------------------------------------------------------- the agent


@every_command
def test_no_agent_says_how_to_create_one(
        words: list[str], flag: list[str], run: Any, signed_in: Fake) -> None:
    add(signed_in, OLD, "Old helper", state="retired")
    for tty in (True, False):
        result = run(*words, tty=tty)
        assert result.code == errors.ERROR
        assert result.err == ("This Account has no agent yet. "
                              "Run: bindable agent create --name NAME\n")


@every_command
def test_the_only_agent_is_used_without_asking(
        words: list[str], flag: list[str], run: Any, signed_in: Fake) -> None:
    add(signed_in, ONE, "Docs helper")
    result = run("--json", *words)
    assert result.code in (errors.OK, errors.ACTION_NEEDED), result.out
    if words[1] == "retire":  # it stops to ask, about this agent
        assert ONE in result.json["error"]["message"]
    else:
        assert result.json["result"]["agent_id"] == ONE
    assert "Which agent?" not in run(*words, tty=True, stdin="n\n").out


@every_command
@pytest.mark.parametrize("answer", ["2", "Mail helper", " mail HELPER ", TWO])
def test_the_picked_agent_gives_what_naming_it_gives(
        answer: str, words: list[str], flag: list[str], run: Any, two: Fake) -> None:
    before = {k: dict(v) for k, v in two.agents.items()}
    picked = run(*words, tty=True, stdin=f"{answer}\n")
    two.agents = before
    two.credential = None
    named = run(*words, *flag, "Mail helper", tty=True)
    assert picked.code == named.code
    chosen = f"Agent ID:    {TWO}\nWeb address: did:web:api.fake.test:agents:two\n"
    assert text_after(picked.out, "Number or name: ") == chosen + named.out
    assert TWO in named.out or words[1] in ("credential", "install")


def test_the_list_is_one_line_each_and_the_choice_shows_both_dids(run: Any, two: Fake) -> None:
    shown = run("agent", "show", tty=True, stdin="1\n").out
    assert shown.startswith(
        "Which agent?\n"
        "  1. Docs helper  active  no Gate\n"
        "  2. Mail helper  active  Bindable MCP Gate\n"
        "Number or name: "
        f"Agent ID:    {ONE}\n"
        "Web address: did:web:api.fake.test:agents:one\n"
        "Name:       Docs helper\n")
    assert TWO not in shown
    assert "Old helper" not in shown


def test_the_agent_used_last_is_not_picked_for_you(run: Any, signed_in: Fake) -> None:
    assert run("agent", "create", "--name", "Newest").code == errors.OK
    add(signed_in, ONE, "Docs helper")
    assert "Which agent?" in run("receipt", "list", tty=True, stdin="1\n\n").out


@pytest.mark.parametrize("answer", ["0", "3", "nobody", "", "Old helper", "²"])
def test_a_wrong_pick_is_asked_once_more(answer: str, run: Any, two: Fake) -> None:
    result = run("agent", "show", tty=True, stdin=f"{answer}\n2\n")
    assert result.code == errors.OK
    assert result.out.count("Number or name: ") == 2
    assert f"Agent ID:   {TWO}" in result.out


@every_command
def test_two_wrong_picks_exit_1_and_change_nothing(
        words: list[str], flag: list[str], run: Any, two: Fake) -> None:
    before = len(two.calls("POST"))
    result = run(*words, tty=True, stdin="9\nnobody\n1\n")
    assert result.code == errors.ERROR
    assert result.out.count("Number or name: ") == 2
    assert "No agent was chosen." in result.err
    assert len(two.calls("POST")) == before


def test_a_shared_name_needs_the_number(run: Any, two: Fake) -> None:
    two.agents[ONE]["display_name"] = "Mail helper"
    result = run("agent", "show", tty=True, stdin="mail helper\n1\n")
    assert "Several agents are named" in result.out
    assert f"Agent ID:   {ONE}" in result.out


@pytest.mark.parametrize("count", [0, 1, 2])
@pytest.mark.parametrize("how", ["terminal", "pipe", "json", "no-wait"])
def test_retire_with_yes_needs_the_agent_named(
        count: int, how: str, run: Any, signed_in: Fake) -> None:
    for agent_id, name in [(ONE, "Docs helper"), (TWO, "Mail helper")][:count]:
        add(signed_in, agent_id, name)
    before = len(signed_in.calls("POST"))
    extra = {"json": ["--json"], "no-wait": ["--no-wait"]}.get(how, [])
    result = run(*extra, "agent", "retire", "--yes", tty=how != "pipe", stdin="1\n")
    assert result.code == errors.ERROR
    said = result.json["error"]["message"] if how == "json" else result.err
    assert said.startswith("Name the agent to retire")
    assert "Which agent?" not in result.out + result.err
    assert len(signed_in.calls("POST")) == before
    assert all(a["state"] == "active" for a in signed_in.agents.values())


def test_retire_still_asks_after_the_pick(run: Any, two: Fake) -> None:
    result = run("agent", "retire", tty=True, stdin="2\nn\n")
    assert result.code == errors.ACTION_NEEDED
    assert f"Retiring Mail helper ({TWO})" in result.out
    assert two.agents[TWO]["state"] == "active"


@every_command
@pytest.mark.parametrize("tty", [True, False])
def test_json_exits_3_with_the_agents(
        tty: bool, words: list[str], flag: list[str], run: Any, two: Fake) -> None:
    before = len(two.calls("POST"))
    result = run("--json", *words, tty=tty, stdin="1\n")
    assert result.code == errors.ACTION_NEEDED == 3
    assert result.json["ok"] is False
    assert result.json["error"]["code"] == "agent_needed"
    assert result.json["error"]["agents"] == [
        {"name": "Docs helper", "agent_id": ONE, "state": "active", "gate": None,
         "did_web": "did:web:api.fake.test:agents:one"},
        {"name": "Mail helper", "agent_id": TWO, "state": "active",
         "gate": "Bindable MCP Gate", "did_web": "did:web:api.fake.test:agents:two"}]
    assert result.json["error"]["message"] == (
        "This Account has several agents, so name one of them and run the command again.")
    assert "Number or name" not in result.out + result.err
    assert len(two.calls("POST")) == before


@every_command
@pytest.mark.parametrize(("extra", "tty"), [(["--no-wait"], True), ([], False)],
                         ids=["no-wait", "no terminal"])
def test_no_wait_and_no_terminal_exit_3_with_the_agents(
        extra: list[str], tty: bool, words: list[str], flag: list[str], run: Any,
        two: Fake) -> None:
    result = run(*extra, *words, tty=tty, stdin="1\n")
    assert result.code == errors.ACTION_NEEDED
    assert result.err.splitlines() == [
        "This Account has several agents, so name one of them and run the command again.",
        "  1. Docs helper  active  no Gate",
        "  2. Mail helper  active  Bindable MCP Gate"]
    assert "Number or name" not in result.out


def test_gate_connect_needs_the_agent_before_the_client(run: Any, two: Fake) -> None:
    result = run("--json", "gate", "connect")
    assert result.code == errors.ACTION_NEEDED
    assert result.json["error"]["code"] == "agent_needed"


# ---------------------------------------------------------------- the Receipt

LIST = ["receipt", "list", "--agent", "Docs helper"]
ASK = "Number or ID of a Receipt to show (Enter to leave): "


@pytest.fixture
def receipts(two: Fake) -> list[str]:
    ids = ["rcpt-1", "rcpt-2"]
    two.track = [{**row, "receipt_id": which}
                 for row, which in zip(two.track, ids, strict=False)]
    return ids


@pytest.mark.parametrize("number", [1, 2])
def test_a_picked_receipt_is_shown_as_receipt_show_does(
        number: int, run: Any, receipts: list[str]) -> None:
    listed = run(*LIST, tty=True, stdin=f"{number}\n")
    by_id = run("receipt", "show", receipts[number - 1], tty=True)
    assert listed.code == by_id.code == errors.OK
    assert text_after(listed.out, ASK) == by_id.out


def test_a_receipt_is_picked_by_its_id(run: Any, receipts: list[str]) -> None:
    listed = run(*LIST, tty=True, stdin="RCPT-2\n")
    assert listed.code == errors.OK
    assert text_after(listed.out, ASK) == run("receipt", "show", "rcpt-2").out


def test_an_id_not_in_the_list_is_looked_up(run: Any, two: Fake, receipts: list[str]) -> None:
    other = "7c0a0000-0000-4000-8000-0000000000ff"
    listed = run(*LIST, tty=True, stdin=f"{other}\n")
    by_id = run("receipt", "show", other, tty=True)
    assert listed.code == by_id.code == errors.ERROR
    assert listed.err == by_id.err
    assert two.calls("GET", f"/v1/receipts/{other}")


def test_the_agent_then_the_receipt(run: Any, receipts: list[str]) -> None:
    shown = run("receipt", "list", tty=True, stdin="Docs helper\n1\n")
    assert text_after(shown.out, ASK) == run("receipt", "show", "rcpt-1").out


def test_the_list_is_numbered_only_to_pick_from(run: Any, receipts: list[str]) -> None:
    lines = run(*LIST, tty=True, stdin="\n").out.splitlines()
    assert [line.split()[0] for line in lines[1:4]] == ["TIME", "1", "2"]
    assert lines[1].index("TIME") == lines[2].index("2026")
    for result in (run(*LIST), run("--no-wait", *LIST, tty=True)):
        assert result.code == errors.OK
        assert ASK not in result.out
        assert [line.split()[0][:4] for line in result.out.splitlines()[1:4]] == [
            "TIME", "2026", "2026"]
    assert ASK not in run("--json", *LIST, tty=True).err


def test_enter_leaves_the_list(run: Any, receipts: list[str]) -> None:
    result = run(*LIST, tty=True, stdin="\n")
    assert result.code == errors.OK
    assert result.out.endswith(ASK)


def test_a_wrong_receipt_is_asked_once_more_then_exits_1(
        run: Any, receipts: list[str]) -> None:
    right = run(*LIST, tty=True, stdin="7\n1\n")
    assert right.code == errors.OK and "Receipt rcpt-1" in right.out
    wrong = run(*LIST, tty=True, stdin="7\nx\n1\n")
    assert wrong.code == errors.ERROR
    assert wrong.out.count(ASK) == 2
    assert "No Receipt was chosen." in wrong.err


def test_no_receipts_nothing_to_pick(run: Any, two: Fake) -> None:
    two.track = []
    assert ASK not in run(*LIST, tty=True).out


# ---------------------------------------------------------------- names in messages


def test_an_ended_session_names_auth_login(run: Any, signed_in: Fake) -> None:
    signed_in.refuse[("GET", "/v1/agents")] = (401, {"code": "session_expired",
                                                     "message": "The session has ended."})
    for words in (["agent", "list"], ["receipt", "list"]):
        result = run(*words)
        assert result.code == errors.NOT_SIGNED_IN
        assert result.err == ("The session has ended. The session on this machine is no longer "
                              "accepted. Run: bindable auth login\n")


def test_no_message_uses_an_earlier_name() -> None:
    """Only the list of commands may spell the earlier names out."""
    old = re.compile(r"bindable (login|logout|verify|agent register)\b")
    listed = {c.example for c in cli.COMMANDS if c.alias_of}
    said = [(path.name, node.lineno, node.value)
            for path in sorted(Path(cli.__file__).parent.glob("*.py"))
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and old.search(node.value) and node.value not in listed]
    assert said == []
