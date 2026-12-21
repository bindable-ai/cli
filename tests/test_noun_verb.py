"""The command tree: noun then verb, help with an example, the env, the new
commands, and the rules that hold everywhere."""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from bindable import cli, config, errors
from bindable.handoff import Options, Pending, hand_off
from bindable.output import Output
from bindable.store import Store
from tests.conftest import API, Fake, Terminal

UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
LEAVES = [c.words for c in cli.COMMANDS]


# ---------------------------------------------------------------- help


@pytest.mark.parametrize("words", LEAVES)
def test_every_command_has_help_with_its_purpose_and_one_example(
        words: str, capsys: Any) -> None:
    command = cli.BY_WORDS[words]
    with pytest.raises(SystemExit) as stopped:
        cli.main([*words.split(), "--help"])
    assert stopped.value.code == 0
    text = capsys.readouterr().out
    assert f"{command.purpose}." in text
    assert text.count("Example:") == 1
    assert f"Example:\n  {command.example}" in text
    assert command.example.startswith(f"bindable {words}")


def test_top_help_lists_every_command_by_group_with_an_example(run: Any) -> None:
    result = run("--help")
    assert result.code == errors.OK
    text = result.out
    positions = [text.index(f"{title}:") for title in ("Auth", "Agents", "Gate", "Receipts",
                                                        "Config")]
    assert positions == sorted(positions)
    for command in cli.COMMANDS:
        assert f"  {command.words:<18} {command.purpose}" in text
        if command.alias_of is None:
            assert f"$ {command.example}" in text
    assert "Exit codes: 0 ok, 1 error, 3 action needed, 5 not signed in." in text


def test_a_group_alone_lists_its_commands(run: Any, capsys: Any) -> None:
    with pytest.raises(SystemExit):
        run("agent")
    text = capsys.readouterr().out
    for verb in ("list", "create", "show", "retire", "credential"):
        assert f"agent {verb}" in text


def test_a_wrong_command_exits_1_and_names_the_help(run: Any) -> None:
    result = run("agent", "frob")
    assert result.code == errors.ERROR
    assert "Run: bindable agent --help" in result.err
    as_json = run("--json", "bogus")
    assert as_json.json["error"]["code"] == "usage"


def test_the_banner_is_coloured_only_on_a_terminal(monkeypatch: Any) -> None:
    from bindable.banner import BLUE, banner

    assert BLUE not in banner(io.StringIO())
    assert BLUE in banner(Terminal())
    monkeypatch.setenv("NO_COLOR", "1")
    assert BLUE not in banner(Terminal())


# ---------------------------------------------------------------- aliases


@pytest.mark.parametrize(("old", "new"), [
    (["login"], ["auth", "login"]),
    (["logout"], ["auth", "logout"]),
])
def test_the_earlier_names_still_work(old: list[str], new: list[str], run: Any) -> None:
    first = run("--json", *old)
    assert first.code == errors.OK
    assert first.json["command"] == " ".join(new)


def test_agent_register_is_agent_create(run: Any, signed_in: Fake) -> None:
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == errors.OK
    assert result.json["command"] == "agent create"
    assert result.json["result"]["agent_id"].startswith("did:")


def test_verify_is_receipt_verify(run: Any, fake: Fake) -> None:
    old = run("--json", "verify", "-", stdin="{}")
    new = run("--json", "receipt", "verify", "-", stdin="{}")
    assert old.code == new.code == errors.OK
    assert old.json["command"] == new.json["command"] == "receipt verify"


# ---------------------------------------------------------------- config and env


def test_the_default_env_is_production(run: Any) -> None:
    result = run("--json", "config", "show", api=False)
    assert result.json["result"]["env"] == "production"
    assert result.json["api"] == config.ENVS["production"]
    assert result.json["result"]["chosen_by"] == "default"


def test_config_set_env_is_saved_in_the_user_config_folder(run: Any, tmp_path: Path) -> None:
    saved = run("config", "set", "env", "staging", api=False)
    assert saved.code == errors.OK
    assert "Env set to staging" in saved.out and "Next: bindable auth login" in saved.out
    assert json.loads((tmp_path / "config" / "config.json").read_text()) == {"env": "staging"}
    shown = run("--json", "config", "show", api=False)
    assert shown.json["env"] == "staging" and shown.json["result"]["chosen_by"] == "config"
    assert shown.json["api"] == config.ENVS["staging"]


def test_env_overrides_once(run: Any) -> None:
    run("config", "set", "env", "staging", api=False)
    once = run("--json", "--env", "production", "config", "show", api=False)
    assert once.json["env"] == "production" and once.json["result"]["chosen_by"] == "--env"
    after = run("--json", "config", "show", api=False)
    assert after.json["env"] == "staging"


def test_the_api_url_variable_still_works(run: Any, monkeypatch: Any) -> None:
    run("config", "set", "env", "production", api=False)
    monkeypatch.setenv("BINDABLE_API_URL", config.ENVS["staging"] + "/")
    shown = run("--json", "config", "show", api=False)
    assert shown.json["env"] == "staging"
    assert shown.json["result"]["chosen_by"] == "BINDABLE_API_URL"
    noted = run("config", "set", "env", "production", api=False)
    assert "BINDABLE_API_URL is set" in noted.out


def test_an_unknown_env_is_refused_with_the_next_command(run: Any) -> None:
    result = run("config", "set", "env", "moon", api=False)
    assert result.code == errors.ERROR
    assert "bindable config set env production|staging" in result.err


def test_api_and_env_together_are_refused(run: Any) -> None:
    result = run("--json", "--env", "staging", "status")  # run adds --api
    assert result.code == errors.ERROR
    assert result.json["error"]["code"] == "api_and_env"


def test_status_and_whoami_say_the_env(run: Any, signed_in: Fake) -> None:
    for argv in (["status"], ["whoami"], ["auth", "status"]):
        assert "Env: custom (https://api.fake.test)" in run(*argv).out
    assert run("--json", "status").json["result"]["env"] == "custom"


# ---------------------------------------------------------------- auth


def test_auth_status_signed_out_exits_5_and_names_login(run: Any) -> None:
    result = run("--json", "auth", "status")
    assert result.code == errors.NOT_SIGNED_IN
    assert result.json["result"]["signed_in"] is False
    plain = run("auth", "status")
    assert "Not signed in. Run: bindable auth login" in plain.out


def test_auth_status_signed_in(run: Any, signed_in: Fake) -> None:
    result = run("auth", "status")
    assert result.code == errors.OK
    assert "Signed in as Ada Example (ada@example.com)." in result.out


def test_auth_logout_clears_the_session(run: Any, signed_in: Fake) -> None:
    assert Store(API).get_secret("session")
    assert run("auth", "logout").code == errors.OK
    assert Store(API).get_secret("session") is None
    assert run("whoami").code == errors.NOT_SIGNED_IN


def test_whoami(run: Any, signed_in: Fake) -> None:
    result = run("--json", "whoami")
    assert result.code == errors.OK
    assert result.json["result"]["email"] == "ada@example.com"
    assert result.json["env"] == "custom"


def test_whoami_signed_out(run: Any) -> None:
    result = run("whoami")
    assert result.code == errors.NOT_SIGNED_IN
    assert "Run: bindable auth login" in result.err


# ---------------------------------------------------------------- doctor


def test_doctor_all_good(run: Any, signed_in: Fake) -> None:
    result = run("--json", "doctor")
    assert result.code == errors.OK, result.out
    checks = {c["check"]: c for c in result.json["result"]["checks"]}
    assert list(checks) == ["python", "keyring", "env", "api", "signed in"]
    assert all(c["ok"] for c in checks.values())
    assert checks["python"]["detail"].startswith("Python 3.")


def test_doctor_signed_out_gives_the_fix(run: Any) -> None:
    result = run("doctor")
    assert result.code == errors.ERROR
    assert "!! signed in" in result.out
    assert "fix: Run: bindable auth login" in result.out


def test_doctor_unreachable_gives_the_fix(run: Any) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    out, err = io.StringIO(), io.StringIO()
    code = cli.main(["--api", API, "doctor"], stdout=out, stderr=err,
                    transport=httpx.MockTransport(down))
    assert code == errors.ERROR
    assert "!! api" in out.getvalue()
    assert "fix: Check your network, or the env: bindable config show" in out.getvalue()


def test_doctor_with_a_keyring(run: Any, signed_in: Fake, monkeypatch: Any) -> None:
    class Kept:
        priority = 1

        def get_password(self, service: str, name: str) -> str | None:
            return None

    monkeypatch.delenv("BINDABLE_KEYRING")
    monkeypatch.setattr("bindable.store._usable_keyring", lambda: Kept())
    result = run("--json", "doctor")
    keyring = next(c for c in result.json["result"]["checks"] if c["check"] == "keyring")
    assert keyring == {"check": "keyring", "ok": True, "detail": "Kept", "fix": None}


# ---------------------------------------------------------------- agent


def test_agent_list(run: Any, registered: str) -> None:
    plain = run("agent", "list")
    assert plain.code == errors.OK
    header, row = plain.out.splitlines()
    assert header.split() == ["NAME", "AGENT", "ID", "STATE", "GATE"]
    assert registered in row and "Docs helper" in row and row.endswith("no")
    run("gate", "install")
    listed = run("--json", "agent", "list").json["result"]["agents"]
    assert listed == [{"name": "Docs helper", "agent_id": registered, "state": "active",
                       "gate_connected": True, "gate": "Bindable MCP Gate"}]


def test_agent_list_signed_out(run: Any) -> None:
    result = run("agent", "list")
    assert result.code == errors.NOT_SIGNED_IN
    assert "Run: bindable auth login" in result.err


def test_agent_list_empty_names_the_next_command(run: Any, signed_in: Fake) -> None:
    assert "Run: bindable agent create --name NAME" in run("agent", "list").out


def test_agent_create_waits_with_the_line_and_says_where_the_key_stays(
        run: Any, signed_in: Fake) -> None:
    signed_in.accept_after = 3
    result = run("agent", "create", "--name", "Docs helper")
    assert result.code == errors.OK
    said = result.out
    assert "Preview Agent ID for Docs helper: did:" in said
    assert "Waiting for you to accept in the browser (Ctrl+C to cancel)" in said
    assert said.index("Preview Agent ID") < said.index("Waiting for you")
    assert "Agent ID: did:" in said
    assert "The private key stays on this machine, in" in said


@pytest.mark.parametrize("by", ["id", "name", "NAME"])
def test_agent_show_by_id_or_name(by: str, run: Any, registered: str) -> None:
    given = {"id": registered, "name": "Docs helper", "NAME": "DOCS HELPER"}[by]
    result = run("--json", "agent", "show", given)
    assert result.code == errors.OK
    assert result.json["result"]["agent_id"] == registered
    assert result.json["result"]["private_key_on_this_machine"] is True


def test_agent_show_unknown_names_agent_list(run: Any, registered: str) -> None:
    result = run("agent", "show", "nobody")
    assert result.code == errors.ERROR
    assert "Run: bindable agent list" in result.err


def test_agent_retire_asks_first(run: Any, registered: str, fake: Fake) -> None:
    unasked = run("--json", "agent", "retire", "Docs helper")
    assert unasked.code == errors.ACTION_NEEDED
    assert "bindable agent retire 'Docs helper' --yes" in unasked.json["error"]["message"]
    assert registered not in unasked.json["error"]["message"].split("To go on:")[1]
    declined = run("agent", "retire", "Docs helper", tty=True, stdin="n\n")
    assert declined.code == errors.ACTION_NEEDED
    assert fake.agents[registered]["state"] == "active"
    agreed = run("agent", "retire", "Docs helper", tty=True, stdin="y\n")
    assert agreed.code == errors.OK
    assert "permanent" in agreed.out
    assert fake.agents[registered]["state"] == "retired"
    again = run("--json", "agent", "retire", registered, "--yes")
    assert again.json["result"]["already"] is True


def test_agent_retire_with_yes(run: Any, registered: str, fake: Fake) -> None:
    assert run("agent", "retire", registered, "--yes").code == errors.OK
    (call,) = fake.calls("POST", f"/v1/agents/{registered}/state")
    assert json.loads(call.content) == {"state": "retired", "confirm": True}


def test_credential_warns_and_asks_before_replacing(run: Any, registered: str,
                                                    fake: Fake) -> None:
    assert run("agent", "credential", "--agent", "Docs helper").code == errors.OK
    unasked = run("agent", "credential", "--agent", "Docs helper")
    assert unasked.code == errors.ACTION_NEEDED
    assert "cancels it" in unasked.err and "--replace" in unasked.err
    declined = run("agent", "credential", tty=True, stdin="n\n")
    assert declined.code == errors.ACTION_NEEDED
    assert "This agent already has a credential." in declined.out
    assert fake.issued == 1
    assert run("agent", "credential", "--replace").code == errors.OK
    assert fake.issued == 2


# ---------------------------------------------------------------- gate


@pytest.mark.parametrize(("client", "command", "confirmed"), [
    ("claude-code", "claude mcp add --transport http --scope user bindable ", True),
    ("codex", "codex mcp add bindable --url ", False),
    ("gemini", "gemini mcp add --transport http --scope user bindable ", False),
])
def test_gate_connect_prints_the_exact_command(client: str, command: str, confirmed: bool,
                                               run: Any, registered: str) -> None:
    result = run("gate", "connect", "--agent", "Docs helper", "--client", client)
    assert result.code == errors.ACTION_NEEDED, result.err
    assert f"  {command}https://mcp.bindable-ai.com/mcp" in result.out
    assert ("unconfirmed" in result.out) is (not confirmed)


def test_gate_connect_apply_runs_the_command(run: Any, registered: str) -> None:
    ran: list[list[str]] = []

    class Finished:
        returncode = 0

    def runner(words: list[str], check: bool, **kw: Any) -> Finished:
        ran.append(words)
        return Finished()

    result = run("gate", "connect", "--client", "codex", "--apply", runner=runner)
    assert result.code == errors.ACTION_NEEDED
    assert ran == [["codex", "mcp", "add", "bindable", "--url", "https://mcp.bindable-ai.com/mcp"],
                   ["codex", "mcp", "login", "bindable"]]


def test_gate_connect_apply_stops_when_the_command_fails(run: Any, registered: str) -> None:
    class Failed:
        returncode = 2

    result = run("gate", "connect", "--client", "claude-code", "--apply",
                 runner=lambda words, check, **kw: Failed())
    assert result.code == errors.ERROR
    assert "Run it yourself to see why: claude mcp add" in result.err


def test_gate_status(run: Any, registered: str, fake: Fake) -> None:
    before = run("gate", "status", "--agent", "Docs helper")
    assert "State:       Gate not installed" in before.out
    assert "Tools:       none registered" in before.out
    assert "Next: bindable gate install --agent 'Docs helper'" in before.out
    run("gate", "connect", "--client", "claude-code")
    fake.sign_in_from_client(registered)
    after = run("--json", "gate", "status")
    shown = after.json["result"]
    assert shown["gate"] == "Bindable MCP Gate" and shown["state"] == "connected"
    assert shown["clients"] == ["Claude Code"]
    assert "last_action_at" in shown


def test_gate_status_state_with_no_client(run: Any, registered: str) -> None:
    run("gate", "install")
    result = run("gate", "status", "--agent", "Docs helper")
    assert "State:       Gate installed, no client" in result.out
    assert "Clients:" not in result.out
    assert run("--json", "gate", "status").json["result"]["state"] == "installed"


def test_gate_status_state_names_the_connected_clients(run: Any, registered: str,
                                                       fake: Fake) -> None:
    from tests.conftest import recorded

    run("gate", "install")
    fake.sign_in_from_client(registered)
    codex = {**recorded("connection"), "agent_id": registered, "client_name": "Codex"}
    again = {**recorded("connection"), "agent_id": registered}  # Claude Code, a second time
    ended = {**recorded("connection"), "agent_id": registered, "client_name": "Old app",
             "ended_at": "2026-12-20T00:00:00Z"}
    fake.connections += [codex, again, ended]
    result = run("gate", "status")
    lines = result.out.splitlines()
    assert "State:       connected (Claude Code, Codex)" in lines
    assert not [line for line in lines if line.startswith("Clients:")]
    assert "Old app" not in result.out
    assert not [line for line in lines if line.startswith("Next:")]
    shown = run("--json", "gate", "status").json["result"]
    assert shown["state"] == "connected" and shown["clients"] == ["Claude Code", "Codex"]


def test_gate_status_lists_the_tools_by_name_only(run: Any, registered: str,
                                                   fake: Fake) -> None:
    run("gate", "install")
    result = run("--json", "gate", "status", "--agent", "Docs helper")
    assert result.json["result"]["tools"] == ["Calendar", "search_docs"]  # not old_tool
    shown = run("gate", "status", "--agent", "Docs helper").out
    assert "Tools:       Calendar, search_docs" in shown
    assert "tools.example" not in shown and "old_tool" not in shown
    (read,) = fake.calls("GET", "/v1/gates/0b9f6a1e-0000-4000-8000-0000000000aa")[:1]
    assert read is not None


def test_gate_status_takes_the_tools_from_the_gate_read_when_it_has_them(
    run: Any, registered: str, fake: Fake
) -> None:
    run("gate", "install")
    fake.gate_read_tools = [{"name": "from_the_gate"}]
    result = run("--json", "gate", "status")
    assert result.json["result"]["tools"] == ["from_the_gate"]
    assert not fake.calls("GET", "/v1/downstream-tools")


def test_gate_status_when_the_tools_cannot_be_read(run: Any, registered: str,
                                                    fake: Fake) -> None:
    run("gate", "install")
    fake.refuse[("GET", "/v1/downstream-tools")] = (403, {"code": "forbidden",
                                                          "message": "No."})
    result = run("gate", "status")
    assert result.code == errors.OK
    assert "Tools:       could not be read" in result.out


# ---------------------------------------------------------------- receipt


def test_receipt_verify_says_verified(run: Any, fake: Fake) -> None:
    result = run("receipt", "verify", "-", stdin="{}")
    assert result.code == errors.OK
    assert result.out.splitlines()[0] == "Verified"
    (call,) = fake.calls("POST", "/v1/verify")
    assert json.loads(call.content) == {"record": {}}


def test_receipt_verify_says_why_not(run: Any) -> None:
    result = run("--json", "receipt", "verify", "-", stdin=json.dumps({"intact": False}))
    assert result.code == errors.ERROR
    assert result.json["result"]["reasons"] == ["Hash does not match its content"]
    plain = run("receipt", "verify", "-", stdin=json.dumps({"intact": False}))
    assert plain.out.splitlines()[0] == "Not verified: Hash does not match its content"


def test_reasons_for_a_pair() -> None:
    from bindable.commands import not_verified_because

    assert not_verified_because({"receipt": {"signature_valid": False},
                                 "receipt_linked": False, "same_agent": False}) == [
        "The Receipt's signature does not check",
        "the Trackpoint does not name this Receipt",
        "the Receipt and the Trackpoint name different agents"]


def test_receipt_show_prints_a_summary_first(run: Any, signed_in: Fake) -> None:
    result = run("receipt", "show", "rcpt-1")
    assert result.code == errors.OK
    assert result.out.splitlines()[:6] == [
        "Receipt rcpt-1",
        "Action:     search_docs",
        "Outcome:    Released",
        "Decided at: 2026-12-21T13:00:00.000Z",
        "Signed by:  Bindable (key key-from-the-fake)",
        "Agent ID:   did:webvh:QmFake1:api.fake.test:a",
    ]
    for raw in ("nonce", "3045ab", "from the fake", "verdict"):
        assert raw not in result.out  # raw fields only with --json
    assert "All fields: bindable --json receipt show rcpt-1" in result.out
    assert "bindable receipt verify --receipt rcpt-1" in result.out


def test_receipt_show_json_has_every_raw_field(run: Any, signed_in: Fake) -> None:
    shown = run("--json", "receipt", "show", "rcpt-1").json["result"]
    assert shown["receipt"]["nonce"] == "n-1" and shown["receipt"]["signature"] == "3045ab"
    assert shown["summary"] == {"action": "search_docs", "outcome": "Released",
                                "decided_at": "2026-12-21T13:00:00.000Z",
                                "signed_by": "Bindable (key key-from-the-fake)",
                                "agent_id": "did:webvh:QmFake1:api.fake.test:a"}


def test_receipt_show_before_an_outcome_is_reported(run: Any, signed_in: Fake) -> None:
    result = run("receipt", "show", "rcpt-2")
    assert result.code == errors.OK
    assert "Outcome:    not reported yet" in result.out


def test_receipt_show_unknown(run: Any, signed_in: Fake) -> None:
    assert run("receipt", "show", "nope").code == errors.ERROR


def test_receipt_show_signed_out(run: Any) -> None:
    assert run("receipt", "show", "rcpt-1").code == errors.NOT_SIGNED_IN


def test_receipt_list_newest_first(run: Any, registered: str, fake: Fake) -> None:
    result = run("receipt", "list", "--agent", "Docs helper")
    assert result.code == errors.OK
    lines = result.out.splitlines()
    assert lines[0] == f"Receipts for Docs helper ({registered}), newest first:"
    assert lines[1].split() == ["TIME", "OUTCOME", "ACTION", "RECEIPT", "ID"]
    rows = [line.split() for line in lines[2:5]]
    assert rows == [
        ["2026-12-21T13:00:00.000Z", "Released", "search_docs",
         "7c0a0000-0000-4000-8000-000000000003"],
        ["2026-12-21T12:00:00.000Z", "Blocked", "send_email",
         "7c0a0000-0000-4000-8000-000000000002"],
        ["2026-12-21T11:00:00.000Z", "Released", "read_file",
         "7c0a0000-0000-4000-8000-000000000001"],
    ]
    assert lines[-1] == "To see one: bindable receipt show ID"


def test_receipt_list_limit(run: Any, registered: str, fake: Fake) -> None:
    result = run("--json", "receipt", "list", "--agent", "Docs helper", "--limit", "2")
    shown = result.json["result"]
    assert [r["action"] for r in shown["receipts"]] == ["search_docs", "send_email"]
    assert shown["has_more"] is True
    assert shown["receipts"][0] == {"time": "2026-12-21T13:00:00.000Z", "outcome": "Released",
                                    "action": "search_docs",
                                    "receipt_id": "7c0a0000-0000-4000-8000-000000000003"}
    (call,) = fake.calls("GET", f"/v1/agents/{registered}/track")
    assert call.url.params["limit"] == "2" and call.url.params["order"] == "newest_first"
    human = run("receipt", "list", "--limit", "2")
    assert "More: bindable receipt list --agent 'Docs helper' --limit 4" in human.out


@pytest.mark.parametrize("limit", ["0", "201", "ten"])
def test_receipt_list_limit_must_be_1_to_200(limit: str, run: Any, registered: str) -> None:
    result = run("receipt", "list", "--limit", limit)
    assert result.code == errors.USAGE
    assert "1 to 200" in result.err


def test_receipt_list_with_none_yet(run: Any, registered: str, fake: Fake) -> None:
    fake.track = []
    result = run("receipt", "list", "--agent", "Docs helper")
    assert result.code == errors.OK
    assert f"No Receipts yet for Docs helper ({registered})." in result.out
    assert "then: bindable receipt list --agent 'Docs helper'" in result.out


def test_receipt_list_signed_out(run: Any) -> None:
    assert run("receipt", "list").code == errors.NOT_SIGNED_IN


def test_the_wording_check_allows_only_the_four_receipt_field_names() -> None:
    sys.path.insert(0, str(Path(__file__).parent.parent / "release"))
    import wording

    allowed = {"receipt_id", "decided_at", "action_type", "signing_key_id"}
    assert allowed == wording.ALLOWED_WORDS
    assert not wording.hits("receipt_id decided_at action_type signing_key_id")


# ---------------------------------------------------------------- setup


def test_setup_with_a_credential(run: Any, fake: Fake) -> None:
    result = run("--json", "setup", "--client", "claude-code", "--name", "Docs helper",
                 "--with-credential")
    assert result.code == errors.ACTION_NEEDED, result.out
    assert result.json["result"]["steps"]["credential"]["outcome"] == "done"
    fake.sign_in_from_client(result.json["result"]["agent_id"])
    again = run("--json", "setup", "--client", "claude-code")
    assert again.code == errors.OK
    outcomes = {k: v["outcome"] for k, v in again.json["result"]["steps"].items()}
    assert outcomes == {"sign in": "skipped", "create agent": "skipped",
                        "credential": "skipped", "gate connect": "skipped"}


def _another_agent(fake: Fake, name: str, number: int) -> str:
    from tests.conftest import recorded

    agent_id = f"did:webvh:QmOther{number}:api.fake.test:agents:o"
    fake.agents[agent_id] = {**recorded("agent"), "agent_id": agent_id, "display_name": name}
    return agent_id


def test_setup_name_that_is_not_the_last_agent_creates_that_agent(
    run: Any, signed_in: Fake
) -> None:
    fake = signed_in
    first = run("--json", "agent", "create", "--name", "Testing Agent")  # the last agent made
    assert first.code == errors.OK
    last = first.json["result"]["agent_id"]
    result = run("--json", "setup", "--client", "claude-code", "--name", "CLI Setup agent")
    assert result.code == errors.ACTION_NEEDED, result.out
    made = result.json["result"]
    assert made["agent_id"] != last and made["display_name"] == "CLI Setup agent"
    assert made["steps"]["create agent"]["outcome"] == "done"
    names = [json.loads(c.content)["display_name"]
             for c in fake.calls("POST", "/v1/agent-registrations")]
    assert names == ["Testing Agent", "CLI Setup agent"]
    assert made["next"].endswith("bindable gate status --agent 'CLI Setup agent'")
    assert run("--json", "status").json["result"]["agent"]["agent_id"] == made["agent_id"]


def test_setup_name_uses_the_agent_with_that_name(run: Any, signed_in: Fake) -> None:
    fake = signed_in
    run("agent", "create", "--name", "Testing Agent")
    wanted = _another_agent(fake, "CLI Setup agent", 1)
    result = run("--json", "setup", "--client", "claude-code", "--name", "cli setup AGENT")
    assert result.code == errors.ACTION_NEEDED, result.out
    assert result.json["result"]["agent_id"] == wanted
    assert result.json["result"]["steps"]["create agent"] == {
        "outcome": "skipped", "detail": f"CLI Setup agent ({wanted}) already exists"}
    assert len(fake.calls("POST", "/v1/agent-registrations")) == 1  # only Testing Agent


def test_setup_name_skips_a_retired_agent_of_that_name(run: Any, fake: Fake) -> None:
    retired = _another_agent(fake, "CLI Setup agent", 2)
    fake.agents[retired]["state"] = "retired"
    result = run("--json", "setup", "--client", "claude-code", "--name", "CLI Setup agent")
    assert result.json["result"]["agent_id"] != retired
    assert result.json["result"]["steps"]["create agent"]["outcome"] == "done"


def test_setup_name_shared_by_two_agents_stops(run: Any, signed_in: Fake) -> None:
    _another_agent(signed_in, "Twin", 3)
    _another_agent(signed_in, "Twin", 4)
    result = run("--json", "setup", "--client", "claude-code", "--name", "Twin")
    assert result.code == errors.USAGE
    assert result.json["error"]["code"] == "agent_ambiguous"
    assert "bindable agent list" in result.json["error"]["message"]


def test_setup_prints_the_name_beside_the_agent_id_in_every_step(run: Any, fake: Fake) -> None:
    result = run("setup", "--client", "claude-code", "--name", "CLI Setup agent")
    agent_id = next(iter(fake.agents))
    steps = [line for line in result.out.splitlines() if line.startswith("[")]
    assert len(steps) == 4
    for line in steps:
        if agent_id in line:
            assert f"CLI Setup agent ({agent_id})" in line
    assert all(f"CLI Setup agent ({agent_id})" in line for line in steps[1:])
    assert f"Agent: CLI Setup agent ({agent_id})" in result.out


class Ran:
    def __init__(self, code: int) -> None:
        self.returncode = code


def claude(has_server: bool, ran: list[list[str]]) -> Any:
    """A stand-in for the claude command: ``mcp get`` answers whether the server exists."""
    def runner(words: list[str], check: bool, **kw: Any) -> Ran:
        ran.append(words)
        if words[:3] == ["claude", "mcp", "get"]:
            return Ran(0 if has_server else 1)
        return Ran(0)
    return runner


def test_setup_apply_runs_the_client_command_then_stops(run: Any, fake: Fake) -> None:
    ran: list[list[str]] = []
    result = run("--json", "setup", "--client", "claude-code", "--name", "Docs helper",
                 "--apply", runner=claude(False, ran))
    assert result.code == errors.ACTION_NEEDED
    assert ran == [["claude", "mcp", "get", "bindable"],
                   ["claude", "mcp", "add", "--transport", "http", "--scope", "user",
                    "bindable", "https://mcp.bindable-ai.com/mcp"]]
    assert result.json["result"]["applied"] is True
    assert result.json["result"]["next"].startswith(
        "Next: start Claude Code, run /mcp, choose bindable and sign in;")


# ---------------------------------------------------------------- server name per env


@pytest.mark.parametrize(("env", "server"), [("production", "bindable"),
                                             ("staging", "bindable-staging")])
def test_the_claude_code_server_name_follows_the_env(env: str, server: str,
                                                     run: Any, registered: str,
                                                     monkeypatch: Any) -> None:
    monkeypatch.setattr(config, "ENVS", {**config.ENVS, env: API})
    result = run("--json", "--env", env, "gate", "connect", "--client", "claude-code", api=False)
    assert result.code == errors.ACTION_NEEDED, result.out
    shown = result.json["result"]
    assert shown["server"] == server
    assert shown["commands"] == [
        f"claude mcp add --transport http --scope user {server} https://mcp.bindable-ai.com/mcp"]
    assert shown["next"] == (
        f"Next: start Claude Code, run /mcp, choose {server} and sign in; your browser then "
        "opens the Bindable approval page. Then run bindable gate status --agent 'Docs helper'")


def test_the_server_name_is_used_for_every_client_on_staging(run: Any, registered: str,
                                                             monkeypatch: Any) -> None:
    monkeypatch.setattr(config, "ENVS", {**config.ENVS, "staging": API})
    codex = run("--json", "--env", "staging", "gate", "connect", "--client", "codex",
                api=False).json["result"]
    assert codex["commands"] == ["codex mcp add bindable-staging --url "
                                 "https://mcp.bindable-ai.com/mcp",
                                 "codex mcp login bindable-staging"]
    gemini = run("--json", "--env", "staging", "gate", "connect", "--client", "gemini",
                 api=False).json["result"]
    assert " bindable-staging https://" in gemini["commands"][0]


def test_apply_when_claude_code_already_has_the_server(run: Any, registered: str) -> None:
    ran: list[list[str]] = []
    result = run("gate", "connect", "--client", "claude-code", "--apply",
                 runner=claude(True, ran))
    assert result.code == errors.ACTION_NEEDED
    assert ran == [["claude", "mcp", "get", "bindable"]]  # nothing added, nothing failed
    assert ("Claude Code already has an MCP server named bindable, so nothing was added. "
            "In Claude Code, run /mcp and choose bindable.") in result.out
    assert result.out.splitlines()[-1].startswith("Next: start Claude Code, run /mcp")


def test_apply_json_says_the_server_was_already_there(run: Any, registered: str) -> None:
    result = run("--json", "gate", "connect", "--client", "claude-code", "--apply",
                 runner=claude(True, []))
    assert result.json["result"]["already_added"] is True
    assert result.json["result"]["applied"] is False


def test_printed_command_says_what_to_do_if_the_server_exists(run: Any, registered: str) -> None:
    result = run("gate", "connect", "--client", "claude-code")
    assert ("If Claude Code says bindable already exists, it is already added: skip the "
            "command and run /mcp in Claude Code.") in result.out


# ---------------------------------------------------------------- next lines by name


def test_next_lines_name_the_agent_never_its_agent_id(run: Any, signed_in: Fake) -> None:
    fake = signed_in
    said: list[str] = []
    created = run("agent", "create", "--name", "CLI UAT agent")
    said.append(created.out + created.err)
    agent_id = next(iter(fake.agents))
    for argv in (["gate", "status"], ["gate", "install"], ["gate", "status"],
                 ["gate", "connect", "--client", "claude-code"], ["status"],
                 ["agent", "credential"], ["--json", "agent", "credential"],
                 ["--json", "agent", "retire", "CLI UAT agent"],
                 ["setup", "--client", "claude-code", "--name", "CLI UAT agent"]):
        result = run(*argv)
        said.append(result.out + result.err)
    markers = ("Next:", "Run: bindable", "To go on:", "To replace it:", '"next":')
    nexts = [line.split(marker, 1)[1] for text in said for line in text.splitlines()
             for marker in markers if marker in line]
    assert len(nexts) >= 8
    for line in nexts:
        assert agent_id not in line, line
    assert any("--agent 'CLI UAT agent'" in line for line in nexts)


# ---------------------------------------------------------------- mode


@pytest.mark.parametrize(("platform", "shown", "key"), [("observe", "Tracking", "tracking"),
                                                       ("control", "Control", "control")])
def test_agent_show_prints_tracking_or_control(platform: str, shown: str, key: str,
                                               run: Any, registered: str, fake: Fake) -> None:
    fake.agents[registered]["mode"] = platform
    human = run("agent", "show", "Docs helper").out
    assert f"Mode:       {shown}" in human
    data = run("--json", "agent", "show", "Docs helper")
    assert data.json["result"]["mode"] == key
    everything = human + data.out + run("status").out + run("--json", "status").out
    assert "observe" not in everything.lower()
    assert f"Mode: {shown}" in run("status").out


# ---------------------------------------------------------------- the Gate's name


def test_the_hosted_gate_is_always_the_bindable_mcp_gate(run: Any, registered: str,
                                                         fake: Fake,
                                                         monkeypatch: Any) -> None:
    from tests import conftest

    other = "Hosted gate, as the platform names it"
    monkeypatch.setitem(conftest.RECORDED["hosted_gate"], "display_name", other)
    shown = [run("gate", "install").out, run("gate", "status").out,
             json.dumps(run("--json", "gate", "status").json),
             json.dumps(run("--json", "agent", "list").json)]
    for text in shown:
        assert other not in text
        assert "Bindable MCP Gate" in text
    assert other not in run("agent", "list").out


def test_the_wording_check_refuses_the_other_name_for_the_gate() -> None:
    from release import wording

    other = "Gate" + "way"  # spelled in two parts so this file passes the check
    for text in (f"Bindable MCP {other}", other.lower(), f"mcp_{other.lower()}",
                 f"{other}s"):
        assert [h for h in wording.hits(text) if h[1] == "denied word"], text
    assert not wording.hits("Bindable MCP Gate")



def test_version_is_0_4_0() -> None:
    from bindable import __version__

    assert __version__ == "0.4.0"
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text("utf-8")
    assert '\nversion = "0.4.0"\n' in text


# ---------------------------------------------------------------- waiting


def test_a_wait_repeats_the_link_after_60_seconds() -> None:
    now = [0.0]
    out = io.StringIO()
    checks = iter([Pending("p")] * 40)
    options = Options(timeout=100, interval=5, sleep=lambda s: now.__setitem__(0, now[0] + s),
                      clock=lambda: now[0], opener=lambda url: None)
    with pytest.raises(errors.Waiting):
        hand_off(Output(as_json=False, command="x", api="", out=out, err=io.StringIO()),
                 options, step="s", what="Accept", url="https://site.example/a",
                 check=lambda: next(checks))
    said = out.getvalue()
    assert said.count("Waiting for you to accept in the browser (Ctrl+C to cancel)") == 1
    assert said.count("Still waiting. The link again:\n  https://site.example/a") == 1


def test_a_wait_spins_on_a_terminal_only() -> None:
    now = [0.0]
    err = Terminal()
    checks = iter([Pending("p"), Pending("p"), Pending("p")])
    options = Options(timeout=2, interval=1, sleep=lambda s: now.__setitem__(0, now[0] + s),
                      clock=lambda: now[0], opener=lambda url: None)
    with pytest.raises(errors.Waiting):
        hand_off(Output(as_json=False, command="x", api="", out=io.StringIO(), err=err),
                 options, step="s", what="Accept", url=None, check=lambda: next(checks))
    drawn = err.getvalue()
    assert "\r| Waiting for you to accept in the browser (Ctrl+C to cancel)" in drawn
    assert "\r/ Waiting" in drawn


# ---------------------------------------------------------------- everywhere


def test_exit_codes_are_0_1_3_5() -> None:
    assert {errors.OK, errors.REFUSED, errors.USAGE, errors.UNREACHABLE, errors.WAITING,
            errors.NOT_CONFIRMED, errors.NOT_SIGNED_IN} == {0, 1, 3, 5}


def test_no_uuid_is_shown_where_an_agent_id_exists(run: Any, fake: Fake) -> None:
    said = []
    for argv in (["setup", "--client", "claude-code", "--name", "Docs helper"],
                 ["agent", "list"], ["agent", "show", "Docs helper"], ["gate", "status"],
                 ["gate", "install"], ["agent", "credential"], ["status"], ["whoami"],
                 ["--json", "agent", "list"], ["--json", "agent", "show", "Docs helper"],
                 ["--json", "gate", "status"], ["--json", "gate", "install"]):
        result = run(*argv)
        said.append(result.out + result.err)
    assert UUID.findall("\n".join(said)) == []


@pytest.mark.parametrize("argv", [["status"], ["doctor"], ["agent", "list"],
                                  ["config", "show"], ["auth", "status"]])
def test_json_and_no_wait_work_on_commands(argv: list[str], run: Any) -> None:
    result = run("--json", "--no-wait", *argv)
    assert result.out.startswith("{")
    assert set(result.json) >= {"ok", "command", "api", "env"}


def test_every_refusal_names_the_next_command(run: Any, registered: str) -> None:
    for argv in (["agent", "show", "nobody"], ["agent", "retire", "Docs helper"],
                 ["agent", "credential"], ["agent", "credential"],
                 ["config", "set", "env", "moon"], ["gate", "connect"]):
        result = run(*argv)
        if result.code != errors.OK:
            assert re.search(r"(Run|run|To go on|To replace it|Choose a client)[^\n]*bindable ",
                             result.err), (argv, result.err)


def test_python_older_than_3_10_is_told_what_to_do() -> None:
    source = (Path(cli.__file__).parent / "__init__.py").read_text()
    assert "bindable needs Python 3.10 or newer" in source
    assert sys.version_info >= (3, 10)
