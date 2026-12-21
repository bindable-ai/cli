"""The commands. Each returns a ``Result``; ``cli`` prints it.

A command wraps Bindable's API and Developers site pages. It holds no
accountability logic of its own, and it never accepts on a person's behalf:
sign-in, the terms, Principal accountability and a Gate connection are
accepted by the person, in the browser, on Bindable's pages.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from . import errors
from .api import HOSTED_MCP_GATE, Api, path
from .errors import NotConfirmed, NotSignedIn, Refused, Stop, Usage, Waiting
from .handoff import Done, Options, Pending, hand_off
from .keys import new_key_pair, public_key_of
from .output import Output
from .store import Store

CLIENTS = {
    "claude-code": "Claude Code",
    "codex": "Codex CLI",
}

CREDENTIAL_WARNING = (
    "This agent already has a credential. Creating a new one disconnects the other machine."
)


@dataclass
class Result:
    result: dict[str, Any]
    lines: list[str] = field(default_factory=list)
    exit_code: int = errors.OK


@dataclass
class Context:
    out: Output
    api: Api
    store: Store
    wait: Options

    def state(self) -> dict[str, Any]:
        return self.store.state()


# ---------------------------------------------------------------- helpers


def _pages(ctx: Context, url: str, key: str, params: dict[str, str] | None = None,
           *, signed_in: bool = True) -> Iterator[dict[str, Any]]:
    query = dict(params or {})
    for _ in range(50):
        answer = ctx.api.call("GET", url, params=query, signed_in=signed_in) or {}
        for item in answer.get(key) or []:
            if isinstance(item, dict):
                yield item
        cursor = answer.get("next_cursor")
        if not answer.get("has_more") or not cursor:
            return
        query["cursor"] = str(cursor)


def _agent_key(agent_id: str) -> str:
    return f"agent key {agent_id}"


def _credential_key(agent_id: str) -> str:
    return f"agent credential {agent_id}"


def resolve_agent(ctx: Context, given: str | None) -> str:
    """The agent a command is for: ``--agent``, else the current one, else the only one."""
    if given:
        return given
    current = ctx.state().get("current_agent")
    if isinstance(current, str) and current:
        return current
    agents = [a for a in _pages(ctx, "/v1/agents", "agents") if a.get("state") != "retired"]
    if len(agents) == 1:
        return str(agents[0]["agent_id"])
    if not agents:
        raise Usage("This Account has no agent yet. Run: bindable agent register --name NAME",
                    code="no_agent")
    names = ", ".join(f"{a.get('display_name')} ({a.get('agent_id')})" for a in agents)
    raise Usage(f"This Account has several agents; pass --agent with one of: {names}",
                code="agent_ambiguous")


def _hosted_gate(gates: Iterator[dict[str, Any]]) -> dict[str, Any] | None:
    return next((g for g in gates if g.get("bindable_operated")), None)


def _gate_url(gate: dict[str, Any]) -> str:
    urls = gate.get("mcp_urls")
    url = urls.get("url") if isinstance(urls, dict) else None
    return str(url) if url else HOSTED_MCP_GATE


def client_commands(client: str, url: str) -> list[str]:
    """The exact commands that add the hosted MCP Gate to a client."""
    if client == "claude-code":
        return [f"claude mcp add --transport http --scope user bindable {url}"]
    if client == "codex":
        return [f"codex mcp add bindable --url {url}", "codex mcp login bindable"]
    raise Usage(f"Unknown client {client!r}; choose one of: {', '.join(CLIENTS)}",
                code="client_unknown")


def _signed_in(ctx: Context) -> dict[str, Any] | None:
    if not ctx.api.session:
        return None
    try:
        return ctx.api.call("GET", "/v1/me", session_only=True)
    except NotSignedIn:
        return None


# ---------------------------------------------------------------- login


SIGN_IN_IN_PROGRESS = "sign-in in progress"


def login(ctx: Context, *, again: bool = False) -> Result:
    """Sign in through the browser and keep the session on this machine.

    The tool starts a sign-in (``POST /v1/cli-sign-ins``), shows the link and
    a confirmation code, and polls (``POST /v1/cli-sign-ins/poll``) until the
    person approves or declines in the browser. The poll token is kept with
    the secrets, so ``--no-wait`` and a second run go on with the same sign-in.
    It is never printed.
    """
    if not again:
        me = _signed_in(ctx)
        if me is not None:
            return _signed_in_result(ctx, me, already=True)
    started = _sign_in_in_progress(ctx) or _start_sign_in(ctx)
    poll_token = str(started["poll_token"])
    ctx.wait.interval = float(started.get("interval") or ctx.wait.interval)

    def check() -> Pending | Done[dict[str, Any]]:
        try:
            answer = ctx.api.call("POST", "/v1/cli-sign-ins/poll", signed_in=False,
                                  body={"poll_token": poll_token}) or {}
        except Refused as refused:
            if refused.status == 429:
                ctx.wait.sleep(refused.retry_after or ctx.wait.interval)
                return Pending("pending")
            _end_sign_in(ctx)
            if refused.code == "cli_sign_in_not_found":
                raise Refused("Bindable does not know this sign-in any more. "
                              "Run: bindable login", code=refused.code,
                              status=refused.status, request_id=refused.request_id) from None
            raise
        state = answer.get("state")
        session = answer.get("session")
        if state == "pending":
            return Pending("pending")
        _end_sign_in(ctx)
        if state == "approved" and isinstance(session, dict) and session.get("session_token"):
            return Done(session)
        if state == "waiting_for_approval":
            raise Waiting("Your sign-up is waiting for review by Bindable. Once it is "
                          "approved, run: bindable login",
                          step="sign_in", status="waiting_for_approval")
        endings = {
            "denied": "Sign-in was declined in the browser. Nothing was changed.",
            "expired": "The sign-in link expired before it was approved. Run: bindable login",
            "used": "This sign-in was already used. Run: bindable login",
        }
        raise Refused(endings.get(str(state), f"Bindable answered the sign-in with {state!r}. "
                                              "Run: bindable login"),
                      code=f"sign_in_{state}" if state in endings else "sign_in_unexpected",
                      status=200)

    session = hand_off(
        ctx.out, ctx.wait, step="sign_in", what="Open this link to sign in to Bindable",
        url=str(started["link"]), check=check,
        note=(f"Confirmation code: {started.get('confirmation_code')}\n"
              "Check that the page in your browser shows the same code. If it does not, "
              "choose Deny."),
        extra={"confirmation_code": started.get("confirmation_code"),
               "expires_at": started.get("expires_at")},
    )
    ctx.store.set_secret("session", str(session["session_token"]))
    ctx.api.session = str(session["session_token"])
    me = ctx.api.call("GET", "/v1/me", session_only=True) or {}
    return _signed_in_result(ctx, me, already=False)


def _start_sign_in(ctx: Context) -> dict[str, Any]:
    try:
        started = ctx.api.call("POST", "/v1/cli-sign-ins", signed_in=False) or {}
    except Refused as refused:
        if refused.status in (404, 405):
            raise Refused(
                "This Bindable service does not offer sign-in from the command line yet. "
                "Sign in on the Developers site instead.",
                code="cli_sign_in_unavailable", status=refused.status,
            ) from None
        if refused.status == 429:
            seconds = refused.retry_after
            wait = f" Try again in {int(seconds)} seconds." if seconds else ""
            raise Refused("Too many sign-ins were started from this address." + wait,
                          code="rate_limited", status=429, request_id=refused.request_id,
                          retry_after=refused.retry_after) from None
        raise
    if not started.get("poll_token"):
        raise Refused("Bindable did not start a sign-in. Run: bindable login",
                      code="sign_in_not_started", status=201)
    if not started.get("link"):
        raise Refused(
            "This Bindable service gave no sign-in link, so the command line cannot sign "
            "you in here. Sign in on the Developers site instead, or contact Bindable.",
            code="sign_in_link_missing", status=201,
        )
    kept = {k: started.get(k) for k in
            ("link", "poll_token", "confirmation_code", "expires_at", "interval")}
    ctx.store.set_secret(SIGN_IN_IN_PROGRESS, json.dumps(kept))
    return kept


def _sign_in_in_progress(ctx: Context) -> dict[str, Any] | None:
    """A sign-in started earlier on this machine that may still be approved."""
    raw = ctx.store.get_secret(SIGN_IN_IN_PROGRESS)
    if not raw:
        return None
    try:
        kept = json.loads(raw)
        ends = datetime.fromisoformat(str(kept["expires_at"]).replace("Z", "+00:00"))
    except (ValueError, KeyError, TypeError):
        _end_sign_in(ctx)
        return None
    if not kept.get("poll_token") or not kept.get("link") or ends <= datetime.now(timezone.utc):
        _end_sign_in(ctx)
        return None
    return dict(kept)


def _end_sign_in(ctx: Context) -> None:
    ctx.store.delete_secret(SIGN_IN_IN_PROGRESS)


def _signed_in_result(ctx: Context, me: dict[str, Any], *, already: bool) -> Result:
    name = me.get("full_name") or "you"
    accounts = me.get("accounts") or []
    return Result(
        {"signed_in": True, "already": already, "user_id": me.get("user_id"),
         "full_name": me.get("full_name"), "email": me.get("email"),
         "accounts": len(accounts), "session_kept_in": ctx.store.where},
        [f"Signed in as {name}." if not already else f"Already signed in as {name}.",
         f"The session is kept in {ctx.store.where}."],
    )


def logout(ctx: Context) -> Result:
    ended = False
    if ctx.api.session:
        try:
            ctx.api.call("POST", "/v1/session/sign-out")
            ended = True
        except NotSignedIn:
            pass
    ctx.store.delete_secret("session")
    ctx.api.session = None
    return Result({"signed_out": True, "session_ended": ended}, ["Signed out on this machine."])


# ---------------------------------------------------------------- agent


def agent_register(ctx: Context, *, name: str) -> Result:
    """Make the agent's key pair here, open its registration, and wait while
    the person accepts Principal accountability in the browser.

    The page to accept on is the one Bindable names in ``accept_url`` when the
    registration opens. The tool polls the registration
    (``GET /v1/agent-registrations/{id}``) until it is accepted or expires.
    """
    name = name.strip()
    if not name:
        raise Usage("Give the agent a name: bindable agent register --name NAME",
                    code="name_missing")
    state = ctx.state()
    waiting: dict[str, Any] = dict(state.get("registrations") or {})
    earlier = waiting.get(name) if isinstance(waiting.get(name), dict) else None

    if earlier:
        read = ctx.api.call("GET", path("/v1/agent-registrations/{}",
                                        str(earlier["registration_id"])),
                            missing_is_none=True, session_only=True)
        if read is not None and read.get("state") == "accepted":
            return _registered(ctx, _agent_after_acceptance(ctx, read))

    private = ctx.store.get_secret(_agent_key(earlier["agent_id"])) if earlier else None
    if private:
        public = public_key_of(private)
    else:
        private, public = new_key_pair()
    opened = ctx.api.call(
        "POST", "/v1/agent-registrations", idempotent=True, session_only=True,
        body={"display_name": name, "public_key": public},
    ) or {}
    agent_id = str(opened["agent_id"])
    registration_id = str(opened["registration_id"])
    accept_url = opened.get("accept_url")
    if not accept_url:
        raise Refused(
            "This Bindable service does not offer accepting a registration opened from the "
            "command line yet. Register the agent on the Developers site instead.",
            code="accept_page_unavailable", status=201,
        )
    ctx.store.set_secret(_agent_key(agent_id), private)
    if earlier and earlier.get("agent_id") != agent_id:
        ctx.store.delete_secret(_agent_key(str(earlier["agent_id"])))
    waiting[name] = {"agent_id": agent_id, "registration_id": registration_id,
                     "expires_at": opened.get("expires_at")}
    state["registrations"] = waiting
    ctx.store.save_state(state)
    ctx.out.say(f"Agent ID for {name}: {agent_id}")

    def check() -> Pending | Done[dict[str, Any]]:
        try:
            read = ctx.api.call("GET", path("/v1/agent-registrations/{}", registration_id),
                                session_only=True) or {}
        except Refused as refused:
            if refused.status == 429:
                ctx.wait.sleep(refused.retry_after or ctx.wait.interval)
                return Pending("waiting_for_acceptance")
            raise
        if read.get("state") == "accepted":
            return Done(_agent_after_acceptance(ctx, read))
        if read.get("state") == "expired":
            _forget_registration(ctx, name)
            raise Refused("The registration expired before it was accepted. Nothing was "
                          "registered. Run the command again.",
                          code="registration_expired", status=200)
        return Pending("waiting_for_acceptance")

    agent = hand_off(
        ctx.out, ctx.wait, step="accept_accountability",
        what="Accept Principal accountability for this agent in your browser",
        url=str(accept_url),
        check=check,
        extra={"agent_id": agent_id, "registration_id": registration_id,
               "expires_at": opened.get("expires_at")},
    )
    return _registered(ctx, agent)


def _agent_after_acceptance(ctx: Context, read: dict[str, Any]) -> dict[str, Any]:
    agent_id = str(read["agent_id"])
    agent = ctx.api.call("GET", path("/v1/agents/{}", agent_id), missing_is_none=True,
                         session_only=True)
    return agent or {"agent_id": agent_id, "did_web": read.get("did_web"),
                     "display_name": read.get("display_name"), "state": "active"}


def _forget_registration(ctx: Context, name: str) -> None:
    state = ctx.state()
    waiting = dict(state.get("registrations") or {})
    waiting.pop(name, None)
    state["registrations"] = waiting
    ctx.store.save_state(state)


def _registered(ctx: Context, agent: dict[str, Any]) -> Result:
    agent_id = str(agent["agent_id"])
    state = ctx.state()
    waiting = {n: r for n, r in (state.get("registrations") or {}).items()
               if not (isinstance(r, dict) and r.get("agent_id") == agent_id)}
    state["registrations"] = waiting
    state["current_agent"] = agent_id
    ctx.store.save_state(state)
    return Result(
        {"agent_id": agent_id, "did_web": agent.get("did_web"),
         "display_name": agent.get("display_name"), "state": agent.get("state"),
         "private_key_kept_in": ctx.store.where},
        [f"Registered {agent.get('display_name')}.", f"Agent ID: {agent_id}",
         f"Its private key stays on this machine, in {ctx.store.where}."],
    )


def agent_credential(ctx: Context, *, agent: str | None, replace: bool,
                     print_value: bool, stdout: TextIO) -> Result:
    """Issue an agent credential, for a client that cannot sign in itself.

    Kept in the keyring, never printed. ``--print`` writes the kept value to
    standard output only when it goes to a pipe or a file, not a screen.
    """
    agent_id = resolve_agent(ctx, agent)
    if print_value:
        value = ctx.store.get_secret(_credential_key(agent_id))
        if not value:
            raise Stop("No credential for this agent is kept on this machine.",
                       code="no_credential_here")
        if _isatty(stdout):
            raise Usage("A credential is never shown on screen. Send it to a file or a "
                        "program instead, for example: bindable agent credential --print | ...",
                        code="would_show_credential")
        stdout.write(value)
        stdout.flush()
        return Result({"printed": True}, [], errors.OK)

    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id)) or {}
    held = detail.get("credential")
    in_force = isinstance(held, dict) and not held.get("revoked_at")
    if in_force:
        if ctx.out.interactive:
            ctx.out.say(CREDENTIAL_WARNING)
            if not ctx.out.ask_yes("Continue?"):
                raise NotConfirmed("Nothing was changed. The current credential still works.")
        elif not replace:
            raise NotConfirmed(f"{CREDENTIAL_WARNING} Run again with --replace to go on.",
                               code="replace_needed")
    issued = ctx.api.call("POST", path("/v1/agents/{}/credential", agent_id),
                          idempotent=True) or {}
    value = issued.get("agent_credential")
    if not value:
        raise Refused("Bindable did not return a credential. Run the command again.",
                      code="credential_not_returned", status=201)
    ctx.store.set_secret(_credential_key(agent_id), str(value))
    return Result(
        {"agent_id": agent_id, "issued_at": issued.get("issued_at"), "replaced": in_force,
         "kept_in": ctx.store.where},
        [("A new credential replaced the earlier one." if in_force
          else "The agent has a credential now."),
         f"It is kept in {ctx.store.where} and is not shown.",
         "To hand it to a client: bindable agent credential --print | <client's command>"],
    )


# ---------------------------------------------------------------- gate


def gate_install(ctx: Context, *, agent: str | None, gate: str = "hosted-mcp") -> Result:
    """Connect the hosted MCP Gate to the agent. Nothing is installed on this
    machine: Bindable runs that Gate."""
    if gate != "hosted-mcp":
        raise Usage("Only the hosted MCP Gate (hosted-mcp) is supported so far.",
                    code="gate_unsupported")
    agent_id = resolve_agent(ctx, agent)
    hosted = _hosted_gate(_pages(ctx, "/v1/gates", "gates"))
    if hosted is None:
        raise Refused("This Bindable service does not list the hosted MCP Gate.",
                      code="hosted_gate_unavailable", status=200)
    mine = _hosted_gate(_pages(ctx, "/v1/gates", "gates", {"agent_id": agent_id}))
    already = mine is not None
    if not already:
        ctx.api.call("POST", path("/v1/gates/{}/authority", str(hosted["gate_id"])),
                     body={"agent_id": agent_id}, idempotent=True)
    url = _gate_url(hosted)
    return Result(
        {"agent_id": agent_id, "gate_id": hosted.get("gate_id"),
         "display_name": hosted.get("display_name"), "url": url, "already": already},
        [("The hosted MCP Gate was already connected to this agent." if already
          else "The hosted MCP Gate is connected to this agent."),
         f"Address: {url}", "Next: bindable gate connect --client claude-code (or codex)"],
    )


def gate_connect(ctx: Context, *, agent: str | None, client: str) -> Result:
    """Print the exact command that adds the Gate to the client, then wait
    while the person approves the connection in the browser page the client opens."""
    if client not in CLIENTS:
        raise Usage(f"Choose a client with --client: {', '.join(CLIENTS)}",
                    code="client_unknown")
    agent_id = resolve_agent(ctx, agent)
    mine = _hosted_gate(_pages(ctx, "/v1/gates", "gates", {"agent_id": agent_id}))
    if mine is None:
        raise Stop("The hosted MCP Gate is not connected to this agent yet. "
                   "Run: bindable gate install", code="gate_not_installed")
    commands = client_commands(client, _gate_url(mine))

    def connections() -> list[dict[str, Any]]:
        answer = ctx.api.call("GET", "/v1/agent-app-connections",
                              params={"agent_id": agent_id}) or {}
        return [c for c in answer.get("connections") or [] if isinstance(c, dict)]

    before = {c.get("connection_id") for c in connections()}
    ctx.out.say(f"Add the Gate to {CLIENTS[client]}:")
    for command in commands:
        ctx.out.say(f"  {command}")
    if client == "claude-code":
        ctx.out.say("Then start Claude Code, run /mcp, choose bindable and sign in.")
    else:
        ctx.out.say("Sign-in from Codex CLI has not been confirmed by Bindable yet.")
    ctx.out.say("Your browser opens a Bindable approval page: choose this agent and approve.")

    def check() -> Pending | Done[dict[str, Any]]:
        new = [c for c in connections() if c.get("connection_id") not in before]
        if new:
            return Done(new[0])
        return Pending("waiting_for_approval",
                       "Waiting for you to approve the connection in the browser.")

    connection = hand_off(
        ctx.out, ctx.wait, step="approve_connection", what="Approve the connection",
        url=None, check=check, extra={"commands": commands, "client": client},
    )
    return Result(
        {"agent_id": agent_id, "client": client, "commands": commands,
         "connection_id": connection.get("connection_id"),
         "client_name": connection.get("client_name")},
        [f"{CLIENTS[client]} is connected to this agent through the hosted MCP Gate.",
         "Run a task. Each tool call through the Gate is tracked."],
    )


# ---------------------------------------------------------------- verify


def verify(ctx: Context, *, file: str | None, receipt: str | None, stdin: TextIO) -> Result:
    """Ask Bindable to verify a Receipt or a Trackpoint, online.

    The tool reads the file as JSON and sends it as it is. A downloaded file
    holding a Receipt and its Trackpoint is checked as a pair.
    """
    if bool(file) == bool(receipt):
        raise Usage("Give a file (or - for standard input), or --receipt ID.",
                    code="nothing_to_verify")
    if receipt:
        record = ctx.api.call("GET", path("/v1/receipts/{}/public", receipt),
                              signed_in=False) or {}
        answer = ctx.api.call("POST", "/v1/verify", body={"record": record}, signed_in=False)
    else:
        assert file is not None
        document = _read_json(file, stdin)
        first, second = document.get("receipt"), document.get("trackpoint")
        if isinstance(first, dict) and isinstance(second, dict):
            answer = ctx.api.call("POST", "/v1/verify/pair", signed_in=False,
                                  body={"receipt": first, "trackpoint": second})
        else:
            record = first if isinstance(first, dict) else document
            answer = ctx.api.call("POST", "/v1/verify", body={"record": record},
                                  signed_in=False)
    answer = answer or {}
    verified = answer.get("verified") is True
    lines = ["Verified by Bindable." if verified else "NOT verified."]
    for key, label in (("hash_valid", "Hash"), ("signature_valid", "Signature")):
        if key in answer:
            lines.append(f"{label}: {'valid' if answer[key] else 'not valid'}")
    for key in ("agent_statement", "statement"):
        if answer.get(key):
            lines.append(str(answer[key]))
    return Result(answer, lines, errors.OK if verified else errors.REFUSED)


def _read_json(file: str, stdin: TextIO) -> dict[str, Any]:
    try:
        text = stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as failed:
        raise Usage(f"Cannot read {file}: {type(failed).__name__}", code="unreadable") from None
    try:
        document = json.loads(text)
    except ValueError:
        raise Usage(f"{file} is not JSON.", code="not_json") from None
    if not isinstance(document, dict):
        raise Usage(f"{file} does not hold a record.", code="not_a_record")
    return document


# ---------------------------------------------------------------- status


def status(ctx: Context) -> Result:
    """Where this machine stands, and the next step."""
    service = ctx.api.call("GET", "/v1/status", signed_in=False) or {}
    me = _signed_in(ctx)
    result: dict[str, Any] = {
        "service": {k: service.get(k) for k in ("landscape", "version", "build", "health")},
        "signed_in": me is not None,
        "secrets_kept_in": ctx.store.where,
    }
    lines = [
        f"Bindable {service.get('version') or '?'} at {ctx.api.base_url}: "
        + str(service.get("health") or "unknown")
    ]
    state = ctx.state()
    pending = sorted((state.get("registrations") or {}).keys())
    if pending:
        result["registrations_waiting"] = pending
    if me is None and not ctx.api.api_key:
        lines.append("Not signed in.")
        result["next"] = "bindable login"
        lines.append(f"Next: {result['next']}")
        return Result(result, lines)

    if me is not None:
        result["user"] = {"full_name": me.get("full_name"), "email": me.get("email")}
        lines.append(f"Signed in as {me.get('full_name')}.")
    else:
        result["api_key"] = True
        lines.append("Not signed in; using the developer API key in BINDABLE_API_KEY.")
    agents = [a for a in _pages(ctx, "/v1/agents", "agents") if a.get("state") != "retired"]
    result["agents"] = [{"agent_id": a.get("agent_id"), "display_name": a.get("display_name"),
                         "mode": a.get("mode")} for a in agents]
    current = state.get("current_agent")
    if current not in {a.get("agent_id") for a in agents}:
        current = agents[0]["agent_id"] if len(agents) == 1 else None
    if pending:
        lines.append(f"Waiting for acceptance: {', '.join(pending)}")
    if not agents:
        lines.append("No agent yet.")
        result["next"] = "bindable agent register --name NAME"
    elif current is None:
        lines.append(f"{len(agents)} agents; pass --agent to choose one.")
        result["next"] = None
    else:
        detail = ctx.api.call("GET", path("/v1/agents/{}", str(current))) or {}
        hosted = any(g.get("bindable_operated") for g in detail.get("gates") or [])
        connections = (ctx.api.call("GET", "/v1/agent-app-connections",
                                    params={"agent_id": str(current)}) or {}).get("connections")
        connected = [c.get("client_name") for c in connections or [] if isinstance(c, dict)]
        held = detail.get("credential")
        result["agent"] = {
            "agent_id": current, "display_name": detail.get("display_name"),
            "mode": detail.get("mode"), "hosted_mcp_gate": hosted,
            "connected_apps": connected,
            "credential": bool(isinstance(held, dict) and not held.get("revoked_at")),
            "credential_on_this_machine": ctx.store.get_secret(_credential_key(str(current)))
            is not None,
        }
        lines.append(f"Agent: {detail.get('display_name')} ({current}), {detail.get('mode')} mode")
        lines.append(f"Hosted MCP Gate: {'connected' if hosted else 'not connected'}")
        lines.append(f"Apps signed in: {', '.join(str(c) for c in connected) or 'none'}")
        if not hosted:
            result["next"] = "bindable gate install"
        elif not connected:
            result["next"] = "bindable gate connect --client claude-code"
        else:
            result["next"] = None
    lines.append(f"Next: {result['next']}" if result.get("next") else "Ready.")
    return Result(result, lines)


# ---------------------------------------------------------------- setup


def setup(ctx: Context, *, name: str | None, client: str | None,
          choose_client: Any = None) -> Result:
    """Run login, agent register, gate install and gate connect in order,
    skipping what is done, so it resumes where it stopped."""
    steps: dict[str, Any] = {}

    def step(title: str) -> None:
        ctx.out.say("")
        ctx.out.say(f"== {title}")

    step("1. Sign in")
    signed = login(ctx)
    steps["login"] = signed.result
    for line in signed.lines:
        ctx.out.say(line)

    step("2. Register the agent")
    agent_id = _current_registered(ctx)
    if agent_id is None:
        if not name:
            waiting = sorted((ctx.state().get("registrations") or {}).keys())
            if len(waiting) == 1:
                name = waiting[0]
            elif ctx.out.interactive:
                name = ctx.out.ask_text("Name for the agent")
            else:
                raise Usage("Give the agent a name: bindable setup --name NAME",
                            code="name_missing")
        registered = agent_register(ctx, name=name or "")
        agent_id = str(registered.result["agent_id"])
        steps["agent_register"] = registered.result
        for line in registered.lines:
            ctx.out.say(line)
    else:
        steps["agent_register"] = {"agent_id": agent_id, "already": True}
        ctx.out.say(f"Already registered: {agent_id}")

    step("3. Install the Gate")
    installed = gate_install(ctx, agent=agent_id)
    steps["gate_install"] = installed.result
    for line in installed.lines[:2]:
        ctx.out.say(line)

    step("4. Connect a client")
    answer = ctx.api.call("GET", "/v1/agent-app-connections",
                          params={"agent_id": agent_id}) or {}
    if answer.get("connections"):
        steps["gate_connect"] = {"already": True, "connections": len(answer["connections"])}
        ctx.out.say("An app is already signed in to the Gate as this agent.")
    else:
        if not client:
            if ctx.out.interactive and choose_client is not None:
                client = choose_client()
            if not client:
                raise Usage("Choose a client: bindable setup --client claude-code (or codex)",
                            code="client_missing")
        connected = gate_connect(ctx, agent=agent_id, client=client)
        steps["gate_connect"] = connected.result
        for line in connected.lines[:1]:
            ctx.out.say(line)

    return Result({"agent_id": agent_id, "steps": steps},
                  ["", "Set up. Next: run a task, then: bindable verify --receipt ID"])


def _current_registered(ctx: Context) -> str | None:
    current = ctx.state().get("current_agent")
    if isinstance(current, str) and current and ctx.api.call(
        "GET", path("/v1/agents/{}", current), missing_is_none=True
    ):
        return current
    return None


def _isatty(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False
