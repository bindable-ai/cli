"""Each command against the recorded fake: what it does when it works, and
what it says when it cannot."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization

from bindable import errors
from bindable.store import Store, home
from tests.conftest import API, Fake

# ---------------------------------------------------------------- login


def test_login_opens_the_browser_waits_and_keeps_the_session(run: Any, fake: Fake) -> None:
    result = run("--json", "login")
    assert result.code == errors.OK
    assert result.json["result"]["signed_in"] is True
    assert result.json["result"]["full_name"] == "Ada Example"
    assert result.opened == ["https://site.example/sign-in?code=wxyz1234"]
    assert Store(API).get_secret("session") == "session-token-from-the-fake"
    assert "session-token-from-the-fake" not in result.out + result.err


def test_login_waits_through_signup_review_and_says_so(run: Any, fake: Fake) -> None:
    fake.sign_in_steps = ["application_pending", "application_pending", "signed_in"]
    result = run("login")
    assert result.code == errors.OK
    assert "waiting for approval" in result.out
    assert "Signed in as Ada Example." in result.out


def test_login_without_waiting_stops_with_the_link(run: Any, fake: Fake) -> None:
    fake.sign_in_steps = ["application_pending"]
    result = run("--json", "--no-wait", "login")
    assert result.code == errors.WAITING
    error = result.json["error"]
    assert error["step"] == "sign_in" and error["status"] == "application_pending"
    assert error["url"].startswith("https://site.example/")


def test_login_refused_when_the_person_says_no(run: Any, fake: Fake) -> None:
    fake.sign_in_steps = ["denied"]
    result = run("--json", "login")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "sign_in_denied"


def test_login_where_the_service_has_no_terminal_sign_in(run: Any, fake: Fake) -> None:
    fake.sign_in_offered = False
    result = run("--json", "login")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "cli_sign_in_unavailable"


def test_login_twice_keeps_the_first_session(run: Any, signed_in: Fake) -> None:
    result = run("--json", "login")
    assert result.json["result"]["already"] is True
    assert len(signed_in.calls("POST", "/v1/cli-sign-ins")) == 1


def test_logout_ends_the_session(run: Any, signed_in: Fake) -> None:
    assert run("logout").code == errors.OK
    assert Store(API).get_secret("session") is None
    assert run("--json", "agent", "register", "--name", "x").code == errors.NOT_SIGNED_IN


# ---------------------------------------------------------------- agent register


def test_register_sends_only_the_public_key_and_waits_for_acceptance(
    run: Any, signed_in: Fake
) -> None:
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == errors.OK, result.out
    agent_id = result.json["result"]["agent_id"]
    assert result.opened[-1] == "https://site.example/agents/accept?registration=reg_1"
    (sent,) = signed_in.calls("POST", "/v1/agent-registrations")
    body = json.loads(sent.content)
    assert set(body) == {"display_name", "public_key"}
    serialization.load_pem_public_key(body["public_key"].encode())
    kept = Store(API).get_secret(f"agent key {agent_id}")
    assert kept is not None
    private = serialization.load_pem_private_key(kept.encode(), password=None)
    assert private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode() == body["public_key"]
    for request in signed_in.requests:
        assert kept.encode() not in request.content


def test_register_resumes_with_the_same_key_and_agent_id(run: Any, signed_in: Fake) -> None:
    signed_in.accept_after = 3
    first = run("--json", "--no-wait", "agent", "register", "--name", "Docs helper")
    assert first.code == errors.WAITING
    assert first.json["error"]["step"] == "accept_accountability"
    agent_id = first.json["error"]["agent_id"]
    second = run("--json", "agent", "register", "--name", "Docs helper")
    assert second.code == errors.OK
    assert second.json["result"]["agent_id"] == agent_id
    keys = {json.loads(r.content)["public_key"]
            for r in signed_in.calls("POST", "/v1/agent-registrations")}
    assert len(keys) == 1


def test_register_needs_a_session(run: Any, fake: Fake) -> None:
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == errors.NOT_SIGNED_IN
    assert result.json["error"]["code"] == "not_signed_in"


def test_register_needs_a_name(run: Any, signed_in: Fake) -> None:
    result = run("--json", "agent", "register")
    assert result.code == errors.USAGE
    assert result.json["error"]["code"] == "name_missing"


def test_register_refused_by_bindable(run: Any, signed_in: Fake) -> None:
    signed_in.refuse[("POST", "/v1/agent-registrations")] = (
        403, {"code": "plan_limit", "message": "No room in the plan.", "request_id": "req_9"})
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == errors.REFUSED
    assert result.json["error"] == {"code": "plan_limit", "message": "No room in the plan.",
                                    "request_id": "req_9", "status": 403}


def test_register_where_no_accept_page_is_named(run: Any, signed_in: Fake) -> None:
    signed_in.accept_offered = False
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "accept_page_unavailable"


# ---------------------------------------------------------------- agent credential


def test_credential_first_time_is_kept_and_never_shown(run: Any, registered: str,
                                                       fake: Fake) -> None:
    result = run("--json", "agent", "credential")
    assert result.code == errors.OK
    assert result.json["result"]["replaced"] is False
    value = Store(API).get_secret(f"agent credential {registered}")
    assert value and value not in result.out + result.err


def test_credential_in_force_needs_replace_when_not_asked(run: Any, registered: str,
                                                          fake: Fake) -> None:
    assert run("agent", "credential").code == errors.OK
    refused = run("--json", "agent", "credential")
    assert refused.code == errors.NOT_CONFIRMED
    assert "disconnects the other machine" in refused.json["error"]["message"]
    assert fake.issued == 1
    replaced = run("--json", "agent", "credential", "--replace")
    assert replaced.code == errors.OK and replaced.json["result"]["replaced"] is True
    assert fake.issued == 2


def test_credential_in_force_asks_a_person_first(run: Any, registered: str,
                                                 fake: Fake) -> None:
    assert run("agent", "credential").code == errors.OK
    said_no = run("agent", "credential", tty=True, stdin="n\n")
    assert said_no.code == errors.NOT_CONFIRMED
    assert "This agent already has a credential." in said_no.out
    said_yes = run("agent", "credential", tty=True, stdin="y\n")
    assert said_yes.code == errors.OK
    assert fake.issued == 2


def test_credential_is_printed_to_a_pipe_but_not_a_screen(run: Any, registered: str) -> None:
    assert run("agent", "credential").code == errors.OK
    screen = run("agent", "credential", "--print", tty=True)
    assert screen.code == errors.USAGE
    piped = run("agent", "credential", "--print")
    assert piped.code == errors.OK
    assert piped.out == Store(API).get_secret(f"agent credential {registered}")


# ---------------------------------------------------------------- gate install


def test_gate_install_connects_the_hosted_gate(run: Any, registered: str, fake: Fake) -> None:
    result = run("--json", "gate", "install")
    assert result.code == errors.OK
    assert result.json["result"]["url"] == "https://mcp.bindable-ai.com/mcp"
    assert result.json["result"]["already"] is False
    assert registered in fake.authority
    again = run("--json", "gate", "install")
    assert again.json["result"]["already"] is True
    assert len([r for r in fake.requests if r.url.path.endswith("/authority")]) == 1


def test_gate_install_where_no_hosted_gate_is_listed(run: Any, registered: str,
                                                     fake: Fake) -> None:
    fake.hosted_gate = False
    result = run("--json", "gate", "install")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "hosted_gate_unavailable"


def test_gate_install_with_no_agent(run: Any, signed_in: Fake) -> None:
    result = run("--json", "gate", "install")
    assert result.code == errors.USAGE
    assert result.json["error"]["code"] == "no_agent"


# ---------------------------------------------------------------- gate connect


def test_gate_connect_claude_code_prints_the_command_and_waits(
    run: Any, registered: str, fake: Fake
) -> None:
    assert run("gate", "install").code == errors.OK
    result = run("--json", "gate", "connect", "--client", "claude-code")
    assert result.code == errors.OK
    assert result.json["result"]["commands"] == [
        "claude mcp add --transport http --scope user bindable https://mcp.bindable-ai.com/mcp"
    ]
    assert "claude mcp add" in result.err
    assert result.json["result"]["client_name"] == "Claude Code"


def test_gate_connect_codex_commands(run: Any, registered: str, fake: Fake) -> None:
    run("gate", "install")
    fake.approve_after = 9
    result = run("--json", "--no-wait", "gate", "connect", "--client", "codex")
    assert result.code == errors.WAITING
    assert result.json["error"]["commands"] == [
        "codex mcp add bindable --url https://mcp.bindable-ai.com/mcp",
        "codex mcp login bindable",
    ]


def test_gate_connect_before_install(run: Any, registered: str) -> None:
    result = run("--json", "gate", "connect", "--client", "claude-code")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "gate_not_installed"


def test_gate_connect_needs_a_client(run: Any, registered: str) -> None:
    result = run("--json", "gate", "connect")
    assert result.code == errors.USAGE


# ---------------------------------------------------------------- verify


def test_verify_a_file_online_with_no_session(run: Any, fake: Fake, tmp_path: Path) -> None:
    record = tmp_path / "record.json"
    record.write_text(json.dumps({"intact": True}), encoding="utf-8")
    result = run("--json", "verify", str(record))
    assert result.code == errors.OK
    assert result.json["ok"] is True and result.json["result"]["verified"] is True
    (sent,) = fake.calls("POST", "/v1/verify")
    assert json.loads(sent.content) == {"record": {"intact": True}}
    assert "Authorization" not in sent.headers


def test_verify_a_record_that_does_not_verify(run: Any, fake: Fake) -> None:
    result = run("verify", "-", stdin=json.dumps({"intact": False}))
    assert result.code == errors.REFUSED
    assert "NOT verified." in result.out


def test_verify_a_downloaded_pair(run: Any, fake: Fake) -> None:
    bundle = {"receipt": {"a": 1}, "trackpoint": {"b": 2}, "public_key": {}}
    result = run("--json", "verify", "-", stdin=json.dumps(bundle))
    assert result.code == errors.OK
    (sent,) = fake.calls("POST", "/v1/verify/pair")
    assert json.loads(sent.content) == {"receipt": {"a": 1}, "trackpoint": {"b": 2}}


def test_verify_by_id_uses_the_public_copy(run: Any, fake: Fake) -> None:
    result = run("--json", "verify", "--receipt", "rcpt_1")
    assert result.code == errors.OK
    assert fake.calls("GET", "/v1/receipts/rcpt_1/public")


def test_verify_refused_by_bindable(run: Any, fake: Fake) -> None:
    fake.refuse[("POST", "/v1/verify")] = (422, recorded_refusal())
    result = run("--json", "verify", "-", stdin="{}")
    assert result.code == errors.REFUSED
    assert result.json["error"]["code"] == "record_malformed"


def test_verify_input_that_is_not_json(run: Any, fake: Fake) -> None:
    assert run("verify", "-", stdin="not json").code == errors.USAGE
    assert run("verify").code == errors.USAGE
    assert not fake.requests


def recorded_refusal() -> dict[str, Any]:
    from tests.conftest import recorded

    return recorded("refusal_malformed")


# ---------------------------------------------------------------- status


def test_status_signed_out_names_the_next_step(run: Any, fake: Fake) -> None:
    result = run("--json", "status")
    assert result.code == errors.OK
    assert result.json["result"]["service"]["version"] == "0.19.1"
    assert result.json["result"]["next"] == "bindable login"


def test_status_through_every_step(run: Any, registered: str, fake: Fake) -> None:
    fake.approving = False  # the person approves only once the client asks
    assert run("--json", "status").json["result"]["next"] == "bindable gate install"
    run("gate", "install")
    assert run("--json", "status").json["result"]["next"].startswith("bindable gate connect")
    fake.approving = True
    assert run("gate", "connect", "--client", "claude-code").code == errors.OK
    done = run("--json", "status").json["result"]
    assert done["next"] is None
    assert done["agent"]["connected_apps"] == ["Claude Code"]


def test_status_when_bindable_cannot_be_reached(run: Any, fake: Fake) -> None:
    fake.down = True
    result = run("--json", "status")
    assert result.code == errors.UNREACHABLE
    assert result.json["error"]["code"] == "unreachable"


# ---------------------------------------------------------------- setup


def test_setup_runs_every_step_in_order(run: Any, fake: Fake) -> None:
    result = run("--json", "setup", "--name", "Docs helper", "--client", "claude-code")
    assert result.code == errors.OK, result.out
    steps = result.json["result"]["steps"]
    assert set(steps) == {"login", "agent_register", "gate_install", "gate_connect"}
    order = [r.url.path for r in fake.requests if r.method == "POST"]
    assert order.index("/v1/cli-sign-ins") < order.index("/v1/agent-registrations")
    assert any(p.endswith("/authority") for p in order)


def test_setup_resumes_where_it_stopped(run: Any, fake: Fake) -> None:
    fake.accept_after = 3
    fake.sign_in_steps = ["signed_in"]
    first = run("--json", "--no-wait", "setup", "--name", "Docs helper", "--client", "codex")
    assert first.code == errors.WAITING
    assert first.json["error"]["step"] == "accept_accountability"
    second = run("--json", "setup", "--client", "codex")
    assert second.code == errors.OK
    assert len(fake.calls("POST", "/v1/cli-sign-ins")) == 1


def test_setup_needs_a_name_when_no_one_can_be_asked(run: Any, signed_in: Fake) -> None:
    result = run("--json", "setup")
    assert result.code == errors.USAGE
    assert result.json["error"]["code"] == "name_missing"


# ---------------------------------------------------------------- menu and usage


def test_no_command_without_a_terminal_is_a_usage_error(run: Any) -> None:
    assert run().code == errors.USAGE
    assert run("--json").json["error"]["code"] == "usage"


def test_the_menu_runs_the_chosen_command(run: Any, fake: Fake, monkeypatch: Any) -> None:
    import bindable.cli

    picks = iter([6])  # Status
    monkeypatch.setattr(bindable.cli, "choose", lambda *a, **k: next(picks))
    result = run(tty=True)
    assert result.code == errors.OK
    assert "Bindable 0.19.1" in result.out


def test_the_menu_is_text_only(monkeypatch: Any) -> None:
    import io

    from bindable.menu import DOWN, ENTER, choose

    keys = iter([DOWN, DOWN, ENTER])
    out = io.StringIO()
    assert choose("Pick", ["a", "b", "c"], out=out, read_key=lambda: next(keys)) == 2
    assert out.getvalue().isascii()


# ---------------------------------------------------------------- what is kept


def test_the_fallback_file_is_readable_by_this_user_only(run: Any, signed_in: Fake) -> None:
    secrets = home() / "secrets.json"
    assert stat.S_IMODE(os.stat(secrets).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(home()).st_mode) == 0o700


def test_the_keyring_is_used_where_there_is_one(monkeypatch: Any) -> None:
    import keyring
    from keyring.backend import KeyringBackend

    kept: dict[tuple[str, str], str] = {}

    class Memory(KeyringBackend):
        priority = 1  # type: ignore[assignment]

        def get_password(self, service: str, username: str) -> str | None:
            return kept.get((service, username))

        def set_password(self, service: str, username: str, password: str) -> None:
            kept[(service, username)] = password

        def delete_password(self, service: str, username: str) -> None:
            kept.pop((service, username), None)

    monkeypatch.setenv("BINDABLE_KEYRING", "on")
    previous = keyring.get_keyring()
    keyring.set_keyring(Memory())
    try:
        store = Store(API)
        assert store.where == "the system keyring"
        store.set_secret("session", "s")
        assert kept == {("bindable", f"{API} session"): "s"}
        assert not (home() / "secrets.json").exists()
    finally:
        keyring.set_keyring(previous)


def test_version(capsys: Any) -> None:
    from bindable._version import __version__
    from bindable.cli import main

    try:
        main(["--version"])
    except SystemExit as stopped:
        assert stopped.code == 0
    assert capsys.readouterr().out.strip() == f"bindable {__version__}"


# ---------------------------------------------------------------- developer API key


def test_gate_commands_work_with_a_developer_key_from_the_environment(
    run: Any, fake: Fake, monkeypatch: Any
) -> None:
    from tests.conftest import recorded

    monkeypatch.setenv("BINDABLE_API_KEY", "session-token-from-the-fake")
    agent_id = "did:webvh:QmKey:api.fake.test:agents:k"
    fake.agents[agent_id] = {**recorded("agent"), "agent_id": agent_id, "display_name": "k"}
    assert run("--json", "gate", "install").code == errors.OK
    assert run("--json", "gate", "connect", "--client", "claude-code").code == errors.OK
    status = run("--json", "status").json["result"]
    assert status["api_key"] is True and status["next"] is None
    assert "session-token-from-the-fake" not in run("status").out


def test_a_developer_key_never_registers_an_agent(run: Any, fake: Fake, monkeypatch: Any) -> None:
    monkeypatch.setenv("BINDABLE_API_KEY", "session-token-from-the-fake")
    result = run("--json", "agent", "register", "--name", "x")
    assert result.code == errors.NOT_SIGNED_IN
    assert not fake.calls("POST", "/v1/agent-registrations")
