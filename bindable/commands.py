"""The commands. Each returns a ``Result``; ``cli`` prints it.

A command wraps Bindable's API and Developers site pages. It holds no
accountability logic of its own, and it never accepts on a person's behalf:
sign-in, the terms, Principal accountability and a Gate connection are
accepted by the person, in the browser, on Bindable's pages.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

from . import errors
from .api import HOSTED_MCP_GATE, Api, path
from .config import Target
from .errors import NotConfirmed, NotSignedIn, Refused, Stop, Usage, Waiting
from .handoff import Done, Options, Pending, hand_off
from .keys import new_key_pair, public_key_of
from .output import Output
from .store import Store

CLIENTS = {
    "claude-code": "Claude Code",
    "codex": "Codex CLI",
    "gemini": "Gemini CLI",
}
# Clients whose connection through the hosted MCP Gate Bindable has tested.
CONFIRMED_CLIENTS = frozenset({"claude-code"})

CREDENTIAL_WARNING = (
    "This agent already has a credential. Creating a new one cancels it and disconnects "
    "the other machine."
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
    target: Target | None = None

    @property
    def env(self) -> str:
        return self.target.env if self.target else "custom"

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


def asks(ctx: Context) -> bool:
    """Whether a person can be asked to choose: a terminal, without ``--json``
    or ``--no-wait``."""
    return ctx.out.interactive and ctx.wait.wait


def resolve_agent(ctx: Context, given: str | None) -> str:
    """The agent a command is for, as an Agent ID: the one named (an Agent ID or
    a name), else the only one, else the one the person picks from a list."""
    if given:
        return str(_agent_by_id_or_name(ctx, given)["agent_id"])
    agents = [a for a in _pages(ctx, "/v1/agents", "agents") if a.get("state") != "retired"]
    if len(agents) == 1:
        return str(agents[0]["agent_id"])
    if not agents:
        raise Usage("This Account has no agent yet. Run: bindable agent create --name NAME",
                    code="no_agent")
    choices = [{"name": a.get("display_name"), "agent_id": str(a["agent_id"]),
                "did_web": a.get("did_web"), "state": a.get("state"),
                "gate": _gate_of(ctx, str(a["agent_id"]))} for a in agents]
    lines = _choice_lines(choices)
    if not asks(ctx):
        needed = NotConfirmed("This Account has several agents, so name one of them and run the "
                              "command again.", code="agent_needed", agents=choices)
        needed.lines = lines
        raise needed
    ctx.out.say("Which agent?")
    for line in lines:
        ctx.out.say(line)

    def find(answer: str) -> str | None:
        number = _number(answer, len(choices))
        if number is not None:
            return str(choices[number]["agent_id"])
        found = [a for a in agents if a["agent_id"] == answer] or _named(agents, answer)
        if len(found) > 1:
            ctx.out.say(f"Several agents are named {answer!r}. Give the number.")
        return str(found[0]["agent_id"]) if len(found) == 1 else None

    picked = _pick(ctx, "Number or name", find)
    if picked is None:
        raise Usage("No agent was chosen. Run the command again, or run: bindable agent list",
                    code="agent_not_chosen")
    chosen = next(c for c in choices if c["agent_id"] == picked)
    ctx.out.say(f"Agent ID:    {chosen['agent_id']}")
    ctx.out.say(f"Web address: {chosen['did_web'] or '?'}")
    return picked


def _choice_lines(choices: list[dict[str, Any]]) -> list[str]:
    """The agents to pick from, one line each: number, name, state, Gate."""
    names = [str(c["name"] or "(no name)") for c in choices]
    states = [str(c["state"] or "?") for c in choices]
    return [f"{i:>3}. {name.ljust(max(map(len, names)))}  {state.ljust(max(map(len, states)))}  "
            f"{choice['gate'] or 'no Gate'}"
            for i, (name, state, choice) in enumerate(zip(names, states, choices, strict=True),
                                                      start=1)]


def _number(answer: str, count: int) -> int | None:
    """The place in a list of ``count`` that a typed number stands for."""
    if answer.isdecimal() and 1 <= int(answer) <= count:
        return int(answer) - 1
    return None


def _pick(ctx: Context, question: str, find: Callable[[str], str | None]) -> str | None:
    """Ask, and once more when the answer is not in the list."""
    for again in (True, False):
        found = find(ctx.out.ask_text(question))
        if found is not None:
            return found
        ctx.out.say("That does not choose one." + (" Try once more." if again else ""))
    return None


def _named(agents: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The agents that are not retired and carry this name (any case)."""
    wanted = name.strip().casefold()
    return [a for a in agents if str(a.get("display_name") or "").strip().casefold() == wanted
            and a.get("state") != "retired"]


def _agent_by_id_or_name(ctx: Context, given: str) -> dict[str, Any]:
    """An agent in the list, by its Agent ID or by its name (any case)."""
    agents = list(_pages(ctx, "/v1/agents", "agents"))
    wanted = given.strip()
    found = [a for a in agents if a.get("agent_id") == wanted] or _named(agents, wanted)
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        raise Usage(f"Several agents are named {given!r}. Give its Agent ID instead; "
                    "run: bindable agent list", code="agent_ambiguous")
    raise Usage(f"No agent {given!r} in this Account. Run: bindable agent list",
                code="agent_unknown")


def label(name: Any, agent_id: str) -> str:
    """An agent as people read it: its name, then its Agent ID."""
    return f"{name} ({agent_id})" if name else agent_id


def _name_of(ctx: Context, agent_id: str) -> str | None:
    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id), missing_is_none=True) or {}
    name = detail.get("display_name")
    return str(name) if name else None


def _as_argument(name: str | None, agent_id: str) -> str:
    """How to name the agent in a command to type: its name if it has one."""
    import shlex

    return shlex.quote(name) if name else agent_id


def _hosted_gate(gates: Iterator[dict[str, Any]]) -> dict[str, Any] | None:
    return next((g for g in gates if g.get("bindable_operated")), None)


def _gate_url(gate: dict[str, Any]) -> str:
    urls = gate.get("mcp_urls")
    url = urls.get("url") if isinstance(urls, dict) else None
    return str(url) if url else HOSTED_MCP_GATE


# The name the Gate gets in the client, per env, so production and staging can
# sit side by side in one client.
SERVER_NAMES = {"production": "bindable", "staging": "bindable-staging"}

# The hosted Gate, as this tool always names it.
HOSTED_GATE_NAME = "Bindable MCP Gate"


def server_name(env: str) -> str:
    """The client's name for the Gate: bindable, or bindable-staging on staging."""
    return SERVER_NAMES.get(env, "bindable")


# The agent's mode as the website names it.
MODES = {"observe": "Tracking", "control": "Control"}


def mode_name(mode: Any) -> str | None:
    """Tracking or Control, as people read it."""
    if not mode:
        return None
    return MODES.get(str(mode), str(mode).capitalize())


def mode_key(mode: Any) -> str | None:
    """tracking or control, for --json."""
    name = mode_name(mode)
    return name.lower() if name else None


def gate_name(gate: dict[str, Any] | None) -> str | None:
    """A Gate's name as printed: the hosted one is always the Bindable MCP Gate."""
    if not gate:
        return None
    if gate.get("bindable_operated"):
        return HOSTED_GATE_NAME
    return str(gate.get("display_name") or "Gate")


def client_commands(client: str, url: str, server: str = "bindable") -> list[str]:
    """The exact commands that add the hosted MCP Gate to a client."""
    if client == "claude-code":
        return [f"claude mcp add --transport http --scope user {server} {url}"]
    if client == "codex":
        return [f"codex mcp add {server} --url {url}", f"codex mcp login {server}"]
    if client == "gemini":
        return [f"gemini mcp add --transport http --scope user {server} {url}"]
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
                              "Run: bindable auth login", code=refused.code,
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
            raise Waiting("Your sign-up is waiting for approval. Run bindable auth login "
                          "again once approved.",
                          step="sign_in", status="waiting_for_approval")
        endings = {
            "denied": "Sign-in was declined in the browser. Nothing was changed.",
            "expired": "The sign-in link expired before it was approved. Run: bindable auth login",
            "used": "This sign-in was already used. Run: bindable auth login",
        }
        raise Refused(endings.get(str(state), f"Bindable answered the sign-in with {state!r}. "
                                              "Run: bindable auth login"),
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
        raise Refused("Bindable did not start a sign-in. Run: bindable auth login",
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
        raise Usage("Give the agent a name: bindable agent create --name NAME",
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
    ctx.out.say(f"Preview Agent ID for {name}: {agent_id}")
    ctx.out.say("Accepting accountability for this agent happens on the website, never here.")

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
        extra={"agent_id": agent_id, "expires_at": opened.get("expires_at")},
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
        [f"Created {agent.get('display_name')}.", f"Agent ID: {agent_id}",
         f"The private key stays on this machine, in {ctx.store.where}.",
         "Next: bindable gate connect --agent "
         f"{_as_argument(agent.get('display_name'), agent_id)} --client claude-code"],
    )


def agent_credential(ctx: Context, *, agent: str | None, replace: bool) -> Result:
    """Issue an agent credential, for a client that cannot sign in itself.

    It goes into the keyring and is never printed. An agent holds one
    credential at a time: issuing a new one cancels the earlier one, so the
    tool warns and asks first.
    """
    agent_id = resolve_agent(ctx, agent)
    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id)) or {}
    held = detail.get("credential")
    in_force = isinstance(held, dict) and not held.get("revoked_at")
    if in_force:
        if ctx.out.interactive:
            ctx.out.say(CREDENTIAL_WARNING)
            if not ctx.out.ask_yes("Continue?"):
                raise NotConfirmed("Nothing was changed. The current credential still works. "
                                   "To replace it: bindable agent credential --replace")
        elif not replace:
            raise NotConfirmed(f"{CREDENTIAL_WARNING} To replace it: bindable agent credential "
                               f"--agent {_as_argument(detail.get('display_name'), agent_id)} "
                               "--replace",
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
         f"It is kept in {ctx.store.where} and is never shown.",
         "Next: bindable gate status --agent "
         f"{_as_argument(detail.get('display_name'), agent_id)}"],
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
        {"agent_id": agent_id, "gate": gate_name(hosted), "url": url,
         "already": already},
        [(f"The {HOSTED_GATE_NAME} was already connected to this agent." if already
          else f"The {HOSTED_GATE_NAME} is connected to this agent."),
         f"Address: {url}",
         f"Next: bindable gate connect --agent {_as_argument(_name_of(ctx, agent_id), agent_id)}"
         " --client claude-code (or codex, gemini)"],
    )


# What the person does next in each client. The client, not this tool, starts
# the sign-in that opens the Bindable approval page.
SIGN_IN_IN_CLIENT = {
    "claude-code": "start Claude Code, run /mcp, choose {server} and sign in",
    "codex": "run codex mcp login {server} and sign in",
    "gemini": "start Gemini CLI, run /mcp auth {server} and sign in",
}


def connect_next(client: str, server: str, name: str | None, agent_id: str) -> str:
    """The next step after the client command, for the person to do."""
    return (f"Next: {SIGN_IN_IN_CLIENT[client].format(server=server)}; your browser then "
            "opens the Bindable approval page. Then run bindable gate status --agent "
            f"{_as_argument(name, agent_id)}")


def gate_connect(ctx: Context, *, agent: str | None, client: str, apply: bool = False,
                 runner: Any = None) -> Result:
    """Print the exact command that adds the Gate to the client (or run it, with
    ``--apply``), then stop with what the person does next in the client.

    The tool never waits here: the approval page opens only after the person
    signs in from the client, which this tool does not start.
    """
    if client not in CLIENTS:
        raise Usage(f"Choose a client: bindable gate connect --client "
                    f"{'|'.join(CLIENTS)}", code="client_unknown")
    agent_id = resolve_agent(ctx, agent)
    name = _name_of(ctx, agent_id)
    mine = _hosted_gate(_pages(ctx, "/v1/gates", "gates", {"agent_id": agent_id}))
    if mine is None:  # connect installs the Gate first, as gate install would
        installed = gate_install(ctx, agent=agent_id)
        ctx.out.say(installed.lines[0])
        mine = _hosted_gate(_pages(ctx, "/v1/gates", "gates", {"agent_id": agent_id}))
        if mine is None:
            raise Stop("The hosted MCP Gate is not connected to this agent yet. "
                       f"Run: bindable gate install --agent {_as_argument(name, agent_id)}",
                       code="gate_not_installed")
    server = server_name(ctx.env)
    commands = client_commands(client, _gate_url(mine), server)
    confirmed = client in CONFIRMED_CLIENTS
    ctx.out.say(f"Agent: {label(name, agent_id)}")
    if not confirmed:
        ctx.out.say(f"Note: {CLIENTS[client]} through the hosted MCP Gate is unconfirmed: "
                    "Bindable has not tested it yet.")
    already = False
    if apply:
        already = client == "claude-code" and _claude_has_server(server, runner)
        if already:
            ctx.out.say(f"Claude Code already has an MCP server named {server}, so nothing was "
                        f"added. In Claude Code, run /mcp and choose {server}.")
        else:
            for command in commands:
                ctx.out.say(f"Running: {command}")
                _run_client_command(command, runner)
    else:
        ctx.out.say(f"Add the Gate to {CLIENTS[client]} (or run this again with --apply):")
        for command in commands:
            ctx.out.say(f"  {command}")
        if client == "claude-code":
            ctx.out.say(f"If Claude Code says {server} already exists, it is already added: "
                        f"skip the command and run /mcp in Claude Code.")
    following = connect_next(client, server, name, agent_id)
    return Result(
        {"agent_id": agent_id, "display_name": name, "client": client, "server": server,
         "commands": commands, "applied": apply and not already, "already_added": already,
         "confirmed": confirmed, "next": following},
        [following], errors.ACTION_NEEDED,
    )


def _claude_has_server(server: str, runner: Any = None) -> bool:
    """Whether Claude Code already has an MCP server by this name
    (``claude mcp get NAME`` succeeds). Nothing is changed."""
    import shutil
    import subprocess

    words = ["claude", "mcp", "get", server]
    if runner is None:
        if shutil.which("claude") is None:
            raise Stop("claude is not installed or not on PATH. Install it, then run this "
                       "again; or run without --apply and copy the command.",
                       code="client_not_installed")
        runner = subprocess.run
    done = runner(words, check=False, capture_output=True)
    return getattr(done, "returncode", 1) == 0


def _run_client_command(command: str, runner: Any = None) -> None:
    """Run one client command as it is printed, without a shell."""
    import shlex
    import shutil
    import subprocess

    words = shlex.split(command)
    if runner is None:
        if shutil.which(words[0]) is None:
            raise Stop(f"{words[0]} is not installed or not on PATH. Install it, then run "
                       "this again; or run without --apply and copy the command.",
                       code="client_not_installed")
        runner = subprocess.run
    done = runner(words, check=False)
    if getattr(done, "returncode", 0) != 0:
        raise Stop(f"{words[0]} stopped with exit code {done.returncode}. Run it yourself to "
                   f"see why: {command}", code="client_command_failed")


def gate_tools(ctx: Context, gate: dict[str, Any]) -> list[str] | None:
    """The names of the MCP tools registered on the Gate, from the Gate read.

    When the Gate read carries no tool list, the tools come from the list of
    MCP tools registered for the Account, which the hosted MCP Gate serves.
    None when Bindable refuses to say.
    """
    try:
        read = ctx.api.call("GET", path("/v1/gates/{}", str(gate.get("gate_id"))),
                            missing_is_none=True) or {}
        rows = read.get("tools")
        if not isinstance(rows, list):
            rows = list(_pages(ctx, "/v1/downstream-tools", "tools"))
    except Refused:
        return None
    names = {str(t["name"]) for t in rows
             if isinstance(t, dict) and t.get("name") and not t.get("removed_at")}
    return sorted(names, key=str.casefold)


def gate_status(ctx: Context, *, agent: str | None) -> Result:
    """The agent's Gate: its name, its state (which takes in the connected
    clients), its tools and its last action."""
    agent_id = resolve_agent(ctx, agent)
    listed = next((a for a in _pages(ctx, "/v1/agents", "agents")
                   if a.get("agent_id") == agent_id), {})
    mine = _hosted_gate(_pages(ctx, "/v1/gates", "gates", {"agent_id": agent_id}))
    answer = ctx.api.call("GET", "/v1/agent-app-connections",
                          params={"agent_id": agent_id}) or {}
    live = [c for c in answer.get("connections") or []
            if isinstance(c, dict) and not c.get("ended_at")]
    clients = list(dict.fromkeys(
        str(c.get("client_name") or c.get("client_id_host") or "an app") for c in live))
    used = sorted(str(c["last_used_at"]) for c in live if c.get("last_used_at"))
    last = used[-1] if used else None
    if not mine:
        state, shown_state = "not_installed", "Gate not installed"
    elif not clients:
        state, shown_state = "installed", "Gate installed, no client"
    else:
        state, shown_state = "connected", f"connected ({', '.join(clients)})"
    tools = gate_tools(ctx, mine) if mine else []
    as_arg = _as_argument(listed.get("display_name"), agent_id)
    shown = "could not be read" if tools is None else (", ".join(tools) or "none registered")
    result = {"agent_id": agent_id, "display_name": listed.get("display_name"),
              "gate": gate_name(mine), "state": state,
              "url": _gate_url(mine) if mine else None, "clients": clients,
              "tools": tools, "last_action_at": last}
    lines = [f"Agent:       {label(listed.get('display_name'), agent_id)}",
             f"Gate:        {gate_name(mine) or 'none'}",
             f"State:       {shown_state}",
             f"Tools:       {shown}",
             f"Last action: {last or 'none yet'}"]
    if not mine:
        lines.append(f"Next: bindable gate install --agent {as_arg}")
    elif not clients:
        lines.append(f"Next: bindable gate connect --agent {as_arg} --client claude-code")
    return Result(result, lines)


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
    reasons = [] if verified else not_verified_because(answer)
    lines = (["Verified"] if verified
             else [f"Not verified: {'; '.join(reasons) or 'Bindable gave no reason'}"])
    for key in ("agent_statement", "statement"):
        if answer.get(key):
            lines.append(str(answer[key]))
    answer = {**answer, "reasons": reasons}
    return Result(answer, lines, errors.OK if verified else errors.ERROR)


def not_verified_because(answer: dict[str, Any]) -> list[str]:
    """Bindable's own checks that failed, in words. The tool checks nothing itself."""
    reasons: list[str] = []
    parts = [("", answer)]
    for name in ("receipt", "trackpoint"):
        if isinstance(answer.get(name), dict):
            parts.append((f"the {name.capitalize()}'s ", answer[name]))
    for prefix, part in parts:
        if part.get("hash_valid") is False:
            reasons.append(f"{prefix}hash does not match its content")
        if part.get("signature_valid") is False:
            reasons.append(f"{prefix}signature does not check")
    if answer.get("receipt_linked") is False:
        reasons.append("the Trackpoint does not name this Receipt")
    if answer.get("same_agent") is False:
        reasons.append("the Receipt and the Trackpoint name different agents")
    return [r[0].upper() + r[1:] if i == 0 else r for i, r in enumerate(reasons)]


OUTCOMES = {"released": "Released", "blocked": "Blocked"}


def receipt_list(ctx: Context, *, agent: str | None, limit: int = 20) -> Result:
    """The agent's latest Receipts, newest first, from its Track: when each was
    decided, its outcome, the action and the Receipt's ID."""
    agent_id = resolve_agent(ctx, agent)
    name = _name_of(ctx, agent_id)
    answer = ctx.api.call("GET", path("/v1/agents/{}/track", agent_id),
                          params={"order": "newest_first", "limit": str(limit)}) or {}
    rows = [{"time": item.get("decided_at"),
             "outcome": OUTCOMES.get(str(item.get("outcome")), str(item.get("outcome") or "")),
             "action": item.get("action_type"), "receipt_id": item.get("receipt_id")}
            for item in (answer.get("track") or [])[:limit] if isinstance(item, dict)]
    result = {"agent_id": agent_id, "display_name": name, "receipts": rows,
              "has_more": bool(answer.get("has_more"))}
    as_arg = _as_argument(name, agent_id)
    if not rows:
        return Result(result, [f"No Receipts yet for {label(name, agent_id)}.",
                               "Run a task through the Gate, then: bindable receipt list "
                               f"--agent {as_arg}"])
    table = [("TIME", "OUTCOME", "ACTION", "RECEIPT ID")] + [
        (str(r["time"] or ""), str(r["outcome"]), str(r["action"] or ""),
         str(r["receipt_id"] or "")) for r in rows]
    if asks(ctx):  # numbered, to pick one from
        table = [(f"{'' if i == 0 else i:>3}  {row[0]}", *row[1:]) for i, row in enumerate(table)]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    lines = [f"Receipts for {label(name, agent_id)}, newest first:"]
    lines += ["  ".join([*(row[i].ljust(widths[i]) for i in range(3)), row[3]])
              for row in table]
    if result["has_more"]:
        lines.append(f"More: bindable receipt list --agent {as_arg} --limit {min(200, limit * 2)}")
    lines.append("To see one: bindable receipt show ID")
    return Result(result, lines)


def pick_receipt(ctx: Context, listed: Result) -> str | None:
    """After the list, the ID of the Receipt the person picks from it, or None
    when they leave."""
    rows = listed.result["receipts"]
    if not rows or not asks(ctx):
        return None

    def find(answer: str) -> str | None:
        if not answer:
            return ""
        number = _number(answer, len(rows))
        if number is not None:
            return str(rows[number]["receipt_id"])
        listed_ids = {str(r["receipt_id"]).lower(): str(r["receipt_id"]) for r in rows}
        return listed_ids.get(answer.lower()) or (answer if _is_uuid(answer) else None)

    picked = _pick(ctx, "Number or ID of a Receipt to show (Enter to leave)", find)
    if picked is None:
        raise Usage("No Receipt was chosen. To see one: bindable receipt show ID",
                    code="receipt_not_chosen")
    return picked or None


def _is_uuid(text: str) -> bool:
    """A Receipt ID's form. One not in the list is looked up as given."""
    try:
        return str(uuid.UUID(text)) == text.lower()
    except ValueError:
        return False


def receipt_show(ctx: Context, *, which: str) -> Result:
    """One Receipt: a summary for people (the action, its outcome, when it was
    decided, who signed it, the Agent ID). ``--json`` gives the Receipt as
    Bindable holds it, every field."""
    view = ctx.api.call("GET", path("/v1/receipts/{}", which)) or {}
    held = view.get("receipt")
    record: dict[str, Any] = held if isinstance(held, dict) else {}
    outcome = _outcome_of(ctx, which)
    key = record.get("signing_key_id")
    summary = {"action": record.get("action_type"),
               "outcome": OUTCOMES.get(outcome, outcome) if outcome else None,
               "decided_at": record.get("decided_at"),
               "signed_by": f"Bindable (key {key})" if key else "Bindable",
               "agent_id": view.get("agent_id")}
    lines = [f"Receipt {which}",
             f"Action:     {summary['action'] or '?'}",
             f"Outcome:    {summary['outcome'] or 'not reported yet'}",
             f"Decided at: {summary['decided_at'] or '?'}",
             f"Signed by:  {summary['signed_by']}",
             f"Agent ID:   {summary['agent_id'] or '?'}",
             f"All fields: bindable --json receipt show {which}",
             f"To verify it: bindable receipt verify --receipt {which}"]
    return Result({**view, "summary": summary}, lines)


def _outcome_of(ctx: Context, which: str) -> str | None:
    """The outcome its Trackpoint records (released or blocked), or None when
    none is recorded yet."""
    try:
        point = ctx.api.call("GET", path("/v1/receipts/{}/trackpoint/public", which),
                             signed_in=False, missing_is_none=True) or {}
    except Refused:
        return None
    for holder in (point, point.get("trackpoint"), point.get("record")):
        if isinstance(holder, dict) and holder.get("outcome"):
            return str(holder["outcome"])
    return None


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
    result["env"] = ctx.env
    lines = [
        f"Env: {ctx.env} ({ctx.api.base_url})",
        f"Bindable {service.get('version') or '?'}: " + str(service.get("health") or "unknown"),
    ]
    state = ctx.state()
    pending = sorted((state.get("registrations") or {}).keys())
    if pending:
        result["registrations_waiting"] = pending
    if me is None and not ctx.api.api_key:
        lines.append("Not signed in.")
        result["next"] = "bindable auth login"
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
                         "mode": mode_key(a.get("mode"))} for a in agents]
    current = state.get("current_agent")
    if current not in {a.get("agent_id") for a in agents}:
        current = agents[0]["agent_id"] if len(agents) == 1 else None
    if pending:
        lines.append(f"Waiting for acceptance: {', '.join(pending)}")
    if not agents:
        lines.append("No agent yet.")
        result["next"] = "bindable agent create --name NAME"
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
            "mode": mode_key(detail.get("mode")), "hosted_mcp_gate": hosted,
            "connected_apps": connected,
            "credential": bool(isinstance(held, dict) and not held.get("revoked_at")),
            "credential_on_this_machine": ctx.store.get_secret(_credential_key(str(current)))
            is not None,
        }
        lines.append(f"Agent: {label(detail.get('display_name'), str(current))}, "
                     f"Mode: {mode_name(detail.get('mode')) or '?'}")
        lines.append(f"Hosted MCP Gate: {'connected' if hosted else 'not connected'}")
        lines.append(f"Apps signed in: {', '.join(str(c) for c in connected) or 'none'}")
        as_arg = _as_argument(detail.get("display_name"), str(current))
        if not hosted:
            result["next"] = f"bindable gate install --agent {as_arg}"
        elif not connected:
            result["next"] = f"bindable gate connect --agent {as_arg} --client claude-code"
        else:
            result["next"] = None
    lines.append(f"Next: {result['next']}" if result.get("next") else "Ready.")
    return Result(result, lines)


# ---------------------------------------------------------------- setup


def setup(ctx: Context, *, name: str | None, client: str | None,
          choose_client: Any = None, with_credential: bool = False, apply: bool = False,
          runner: Any = None) -> Result:
    """Sign in, find or create the agent, give it a credential if asked, and
    print the client command, in order. Each step says done, skipped or action
    needed, so running it again resumes where it stopped.

    The last step stops with exit 3: the person signs in from the client, which
    opens the Bindable approval page. The tool does not wait for that.
    """
    steps: dict[str, Any] = {}

    def report(number: int, title: str, outcome: str, detail: str = "") -> None:
        steps[title] = {"outcome": outcome, **({"detail": detail} if detail else {})}
        ctx.out.say(f"[{number}/4] {title}: {outcome}" + (f" ({detail})" if detail else ""))

    if not client:
        if ctx.out.interactive and choose_client is not None:
            client = choose_client()
        if not client:
            raise Usage("Choose a client: bindable setup --client claude-code|codex|gemini",
                        code="client_missing")
    if client not in CLIENTS:
        raise Usage(f"Choose a client: bindable setup --client {'|'.join(CLIENTS)}",
                    code="client_unknown")

    signed = login(ctx)
    report(1, "sign in", "skipped" if signed.result.get("already") else "done",
           str(signed.result.get("full_name") or ""))

    agent_id, agent_name = _setup_agent(ctx, name=name, client=client, report=report)
    who = label(agent_name, agent_id)

    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id)) or {}
    held = detail.get("credential")
    if isinstance(held, dict) and not held.get("revoked_at"):
        report(3, "credential", "skipped", f"{who} has one")
    elif not with_credential:
        report(3, "credential", "skipped",
               f"{who}: {CLIENTS[client]} signs in through the Gate; "
               "add --with-credential to issue one")
    else:
        agent_credential(ctx, agent=agent_id, replace=False)
        report(3, "credential", "done", f"{who}, kept in {ctx.store.where}")

    result: dict[str, Any] = {"agent_id": agent_id, "display_name": agent_name,
                              "client": client, "steps": steps}
    answer = ctx.api.call("GET", "/v1/agent-app-connections",
                          params={"agent_id": agent_id}) or {}
    if [c for c in answer.get("connections") or [] if not c.get("ended_at")]:
        report(4, "gate connect", "skipped", f"{who}: an app is already connected")
        return Result(result, ["", "Set up. Run a task; then: bindable gate status --agent "
                               f"{_as_argument(agent_name, agent_id)}"])
    connected = gate_connect(ctx, agent=agent_id, client=client, apply=apply, runner=runner)
    report(4, "gate connect", "action needed",
           f"{who}: sign in from {CLIENTS[client]} to finish")
    result.update(commands=connected.result["commands"], applied=apply,
                  next=connected.result["next"])
    return Result(result, connected.lines, errors.ACTION_NEEDED)


def _setup_agent(ctx: Context, *, name: str | None, client: str,
                 report: Any) -> tuple[str, str | None]:
    """Step 2 of setup: the agent named ``--name`` if the Account has one, else a
    new agent by that name. Never another agent. Without ``--name``, the agent
    this machine is using."""
    if name and name.strip():
        name = name.strip()
        found = _named(list(_pages(ctx, "/v1/agents", "agents")), name)
        if len(found) > 1:
            raise Usage(f"Several agents are named {name!r}. Run: bindable agent list, then "
                        "set up with a name only one agent has.", code="agent_ambiguous")
        if found:
            agent_id = str(found[0]["agent_id"])
            agent_name = str(found[0].get("display_name") or name)
            _use(ctx, agent_id)
            report(2, "create agent", "skipped",
                   f"{label(agent_name, agent_id)} already exists")
            return agent_id, agent_name
    else:
        current = _current_registered(ctx)
        if current is not None:
            current_name = _name_of(ctx, current)
            report(2, "create agent", "skipped",
                   f"this machine uses {label(current_name, current)}")
            return current, current_name
        waiting = sorted((ctx.state().get("registrations") or {}).keys())
        if len(waiting) == 1:
            name = waiting[0]
        elif ctx.out.interactive:
            name = ctx.out.ask_text("Name for the agent")
        else:
            raise Usage("Give the agent a name: bindable setup --client "
                        f"{client} --name NAME", code="name_missing")
    created = agent_register(ctx, name=name or "")
    agent_id = str(created.result["agent_id"])
    agent_name = str(created.result.get("display_name") or name)
    report(2, "create agent", "done", label(agent_name, agent_id))
    return agent_id, agent_name


def _use(ctx: Context, agent_id: str) -> None:
    """Make this the agent later commands on this machine are for."""
    state = ctx.state()
    state["current_agent"] = agent_id
    ctx.store.save_state(state)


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


# ---------------------------------------------------------------- auth, whoami


def auth_status(ctx: Context) -> Result:
    """Whether this machine is signed in, to which env, and where the session is kept."""
    me = _signed_in(ctx)
    result: dict[str, Any] = {"env": ctx.env, "signed_in": me is not None,
                              "session_kept_in": ctx.store.where}
    lines = [f"Env: {ctx.env} ({ctx.api.base_url})"]
    if me is None:
        lines.append("Not signed in. Run: bindable auth login")
        return Result(result, lines, errors.NOT_SIGNED_IN)
    result.update(full_name=me.get("full_name"), email=me.get("email"))
    lines += [f"Signed in as {me.get('full_name')} ({me.get('email')}).",
              f"The session is kept in {ctx.store.where}."]
    return Result(result, lines)


def whoami(ctx: Context) -> Result:
    """Who is signed in, and to which env."""
    me = _signed_in(ctx)
    if me is None:
        raise NotSignedIn(f"Not signed in to {ctx.env} on this machine. Run: bindable auth login")
    return Result({"env": ctx.env, "full_name": me.get("full_name"), "email": me.get("email"),
                   "accounts": len(me.get("accounts") or [])},
                  [f"{me.get('full_name')} <{me.get('email')}>",
                   f"Env: {ctx.env} ({ctx.api.base_url})"])


# ---------------------------------------------------------------- agent list, show, retire


def _gate_of(ctx: Context, agent_id: str) -> str | None:
    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id), missing_is_none=True) or {}
    hosted = [g for g in detail.get("gates") or [] if isinstance(g, dict)]
    return gate_name(hosted[0]) if hosted else None


def agent_list(ctx: Context) -> Result:
    """Every agent in the Account: name, Agent ID, state, Gate."""
    agents = list(_pages(ctx, "/v1/agents", "agents"))
    rows = []
    for agent in agents:
        agent_id = str(agent.get("agent_id"))
        gate = _gate_of(ctx, agent_id)
        rows.append({"name": agent.get("display_name"), "agent_id": agent_id,
                     "state": agent.get("state"), "gate_connected": gate is not None,
                     "gate": gate})
    if not rows:
        return Result({"agents": []}, ["No agents yet. Run: bindable agent create --name NAME"])
    table: list[tuple[str, str, str, str]] = [("NAME", "AGENT ID", "STATE", "GATE")] + [
        (str(r["name"] or ""), str(r["agent_id"]), str(r["state"] or ""),
         "yes" if r["gate_connected"] else "no") for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    lines = ["  ".join(cell.ljust(widths[i]) if i < 3 else cell for i, cell in enumerate(row))
             .rstrip() for row in table]
    return Result({"agents": rows}, lines)


def agent_show(ctx: Context, *, agent: str | None) -> Result:
    """One agent, by Agent ID or name."""
    agent_id = resolve_agent(ctx, agent)
    detail = ctx.api.call("GET", path("/v1/agents/{}", agent_id)) or {}
    gates = [str(gate_name(g)) for g in detail.get("gates") or [] if isinstance(g, dict)]
    held = detail.get("credential")
    credential = bool(isinstance(held, dict) and not held.get("revoked_at"))
    result = {"agent_id": agent_id, "name": detail.get("display_name"),
              "state": detail.get("state"), "mode": mode_key(detail.get("mode")),
              "did_web": detail.get("did_web"), "gates": gates, "credential": credential,
              "public": detail.get("public"), "created_at": detail.get("created_at"),
              "private_key_on_this_machine":
                  ctx.store.get_secret(_agent_key(agent_id)) is not None}
    lines = [f"Name:       {result['name']}",
             f"Agent ID:   {agent_id}",
             f"Web name:   {result['did_web']}",
             f"State:      {result['state']}",
             f"Mode:       {mode_name(detail.get('mode')) or '?'}",
             f"Gate:       {', '.join(gates) or 'none'}",
             f"Credential: {'yes' if credential else 'no'}",
             f"Created:    {result['created_at']}",
             "Private key on this machine: "
             + ("yes" if result["private_key_on_this_machine"] else "no")]
    return Result(result, lines)


def agent_retire(ctx: Context, *, agent: str | None, yes: bool) -> Result:
    """Retire an agent. It stops it from acting, and it is permanent. With
    ``--yes`` nothing is asked, so the agent has to be named."""
    if yes and not agent:
        raise Usage("Name the agent to retire: bindable agent retire ID_OR_NAME --yes",
                    code="agent_missing")
    found = _agent_by_id_or_name(ctx, agent or resolve_agent(ctx, None))
    agent_id = str(found["agent_id"])
    if found.get("state") == "retired":
        return Result({"agent_id": agent_id, "state": "retired", "already": True},
                      [f"{found.get('display_name')} ({agent_id}) is already retired."])
    warning = (f"Retiring {found.get('display_name')} ({agent_id}) stops it from acting, "
               "and it is permanent.")
    if not yes:
        if not ctx.out.interactive:
            raise NotConfirmed(f"{warning} To go on: bindable agent retire "
                               f"{_as_argument(found.get('display_name'), agent_id)} --yes",
                               code="confirm_needed")
        ctx.out.say(warning)
        if not ctx.out.ask_yes("Retire it?"):
            raise NotConfirmed("Nothing was changed. To list your agents: bindable agent list")
    changed = ctx.api.call("POST", path("/v1/agents/{}/state", agent_id),
                           body={"state": "retired", "confirm": True}) or {}
    return Result({"agent_id": agent_id, "state": changed.get("state", "retired"),
                   "already": False},
                  [f"Retired {found.get('display_name')} ({agent_id}).",
                   "Next: bindable agent list"])


# ---------------------------------------------------------------- config


def config_set(ctx: Context, *, key: str, value: str) -> Result:
    from . import config

    if key != "env":
        raise Usage(f"Unknown setting {key!r}. Run: bindable config set env "
                    f"{'|'.join(config.ENVS)}", code="setting_unknown")
    name = config.check_env(value)
    data = config.read()
    data["env"] = name
    config.write(data)
    lines = [f"Env set to {name} ({config.ENVS[name]}), saved in {config.file()}."]
    if os.environ.get("BINDABLE_API_URL"):
        lines.append("Note: BINDABLE_API_URL is set in this shell, and it wins over the "
                     "saved env. To use the saved env: unset BINDABLE_API_URL")
    lines.append("Next: bindable auth login")
    return Result({"env": name, "api": config.ENVS[name], "saved_in": str(config.file())},
                  lines)


def config_show(ctx: Context) -> Result:
    from . import config

    saved = config.read().get("env")
    chosen_by = ctx.target.source if ctx.target else "default"
    return Result({"env": ctx.env, "api": ctx.api.base_url, "chosen_by": chosen_by,
                   "saved_env": saved, "config_file": str(config.file())},
                  [f"env:      {ctx.env}", f"api:      {ctx.api.base_url}",
                   f"set by:   {chosen_by}", f"saved:    {saved or 'nothing (production)'}",
                   f"file:     {config.file()}"])


# ---------------------------------------------------------------- doctor


def doctor(ctx: Context) -> Result:
    """Check this machine: Python, keyring, env, Bindable reachable, signed in."""
    import platform
    import sys

    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str, fix: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail, "fix": None if ok else fix})

    version = platform.python_version()
    check("python", sys.version_info >= (3, 10), f"Python {version}",
          "Install Python 3.10 or newer, then: pipx reinstall bindable")

    if os.environ.get("BINDABLE_KEYRING", "").lower() in ("off", "0", "no", "file"):
        check("keyring", True, f"off by BINDABLE_KEYRING; secrets go to {ctx.store.where}", "")
    elif ctx.store.keyring_name is None:
        check("keyring", False, f"no keyring found; secrets go to {ctx.store.where} (0600)",
              "Install a keyring for your system (see the keyring package), then run: "
              "bindable doctor")
    else:
        works = ctx.store.keyring_works()
        check("keyring", works, f"{ctx.store.keyring_name}" + ("" if works else " did not answer"),
              "Unlock your keyring, or set BINDABLE_KEYRING=off to use the file; then run: "
              "bindable doctor")

    source = ctx.target.source if ctx.target else "default"
    check("env", True, f"{ctx.env} ({ctx.api.base_url}), set by {source}", "")

    try:
        service = ctx.api.call("GET", "/v1/status", signed_in=False) or {}
        check("api", True, f"reachable, Bindable {service.get('version') or '?'} "
              f"({service.get('health') or 'unknown'})", "")
        reachable = True
    except Stop as stopped:
        check("api", False, stopped.message,
              "Check your network, or the env: bindable config show")
        reachable = False

    me = _signed_in(ctx) if reachable else None
    check("signed in", me is not None,
          f"as {me.get('full_name')}" if me else "not signed in",
          "Run: bindable auth login")

    lines = []
    for item in checks:
        mark = "ok " if item["ok"] else "!! "
        lines.append(f"{mark}{item['check']:<10} {item['detail']}")
        if item["fix"]:
            lines.append(f"   {'':<10} fix: {item['fix']}")
    healthy = all(item["ok"] for item in checks)
    lines.append("All good." if healthy else "Fix the lines marked !!, then run: bindable doctor")
    return Result({"checks": checks, "ok": healthy}, lines,
                  errors.OK if healthy else errors.ERROR)
