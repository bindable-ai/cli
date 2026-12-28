"""A recorded fake of the Bindable API, and a way to run the tool against it.

The fake replays the answers in ``recorded/api.json``. It also plays the
person in the browser: after a set number of checks it signs them in or
accepts the agent's registration. A client's connection is approved only when
a test calls ``sign_in_from_client``, as the person does from the client; the
tool never waits for it. The tool itself never makes those calls, and
``test_never_accepts`` proves it.
"""

from __future__ import annotations

import copy
import io
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from bindable.cli import main
from bindable.handoff import Options

RECORDED = json.loads((Path(__file__).parent / "recorded" / "api.json").read_text("utf-8"))
SESSION = "session-token-from-the-fake"
API = "https://api.fake.test"


def recorded(name: str) -> dict[str, Any]:
    return copy.deepcopy(RECORDED[name])


@dataclass
class Fake:
    """The API's state, and how the person in the browser behaves."""

    sign_in_offered: bool = True
    sign_in_link: bool = True
    sign_in_started: dict[str, Any] | None = None
    sign_in_steps: list[str] = field(default_factory=lambda: ["pending", "approved"])
    registration_expires: bool = False
    accept_offered: bool = True
    accept_after: int = 1
    hosted_gate: bool = True
    agents: dict[str, dict[str, Any]] = field(default_factory=dict)
    opened: dict[str, dict[str, Any]] = field(default_factory=dict)
    authority: set[str] = field(default_factory=set)
    connections: list[dict[str, Any]] = field(default_factory=list)
    tools: list[dict[str, Any]] = field(default_factory=lambda: [
        {"name": "search_docs", "mcp_url": "https://tools.example/docs", "removed_at": None},
        {"name": "Calendar", "mcp_url": "https://tools.example/cal", "removed_at": None},
        {"name": "old_tool", "mcp_url": "https://tools.example/old",
         "removed_at": "2026-12-01T00:00:00Z"},
    ])
    gate_read_tools: list[dict[str, Any]] | None = None
    track: list[dict[str, Any]] = field(default_factory=lambda: [
        {"receipt_id": f"7c0a0000-0000-4000-8000-00000000000{n}", "outcome": outcome,
         "action_type": action, "decided_at": f"2026-12-21T1{n}:00:00.000Z",
         "verdict": "passed" if outcome == "released" else "failed"}
        for n, outcome, action in ((3, "released", "search_docs"),
                                   (2, "blocked", "send_email"),
                                   (1, "released", "read_file"))])
    outcomes: dict[str, str] = field(default_factory=lambda: {"rcpt-1": "released"})
    credential: dict[str, Any] | None = None
    issued: int = 0
    refuse: dict[tuple[str, str], tuple[int, dict[str, Any]]] = field(default_factory=dict)
    down: bool = False
    requests: list[httpx.Request] = field(default_factory=list)
    _checks: dict[str, int] = field(default_factory=dict)

    # -------------------------------------------------- the person, in the browser

    def _count(self, what: str) -> int:
        self._checks[what] = self._checks.get(what, 0) + 1
        return self._checks[what]

    def sign_in_step(self) -> str:
        index = min(self._count("sign_in") - 1, len(self.sign_in_steps) - 1)
        return self.sign_in_steps[index]

    def maybe_accept(self, agent_id: str) -> None:
        if agent_id in self.agents or agent_id not in self.opened:
            return
        if self._count(f"accept {agent_id}") >= self.accept_after:
            opened = self.opened[agent_id]
            agent = recorded("agent")
            agent.update(agent_id=agent_id, did=agent_id, display_name=opened["display_name"])
            self.agents[agent_id] = agent

    def sign_in_from_client(self, agent_id: str) -> None:
        """The person signs in from the client and approves the connection."""
        if not any(c["agent_id"] == agent_id for c in self.connections):
            connection = recorded("connection")
            connection["agent_id"] = agent_id
            self.connections.append(connection)

    # -------------------------------------------------- the API

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("down", request=request)
        method, path = request.method, unquote(request.url.path)
        for (m, prefix), (status, body) in self.refuse.items():
            if m == method and path.startswith(prefix):
                return httpx.Response(status, json=body)
        public = {"/v1/status", "/v1/verify", "/v1/verify/pair", "/v1/cli-sign-ins"}
        is_public = path in public or path.startswith(("/v1/cli-sign-ins/", "/v1/receipts/"))
        if not is_public and request.headers.get("Authorization") != f"Bearer {SESSION}":
            return _refusal(401, "session_required")
        body = json.loads(request.content) if request.content else None
        return self._route(method, path, body, request)

    def _route(self, method: str, path: str, body: Any, request: httpx.Request) -> httpx.Response:
        if (method, path) == ("GET", "/v1/status"):
            return httpx.Response(200, json=recorded("status"))
        if (method, path) == ("GET", "/v1/me"):
            return httpx.Response(200, json=recorded("me"))
        if (method, path) == ("POST", "/v1/session/sign-out"):
            return httpx.Response(204)
        if (method, path) == ("POST", "/v1/cli-sign-ins"):
            if not self.sign_in_offered:
                return httpx.Response(404, json={"detail": "Not Found"})
            started = self.sign_in_started or recorded("cli_sign_in_started")
            if not self.sign_in_link:
                started["link"] = None
            return httpx.Response(201, json=started)
        if (method, path) == ("POST", "/v1/cli-sign-ins/poll"):
            if body.get("poll_token") != RECORDED["cli_sign_in_started"]["poll_token"]:
                return _refusal(404, "cli_sign_in_not_found")
            step = self.sign_in_step()
            if step == "rate_limited":
                refused = _refusal(429, "rate_limited")
                refused.headers["Retry-After"] = "7"
                return refused
            answer: dict[str, Any] = {"state": step}
            if step == "approved":
                answer["session"] = {"session_token": SESSION,
                                     "expires_at": "2999-12-31T00:00:00Z"}
            return httpx.Response(200, json=answer)
        if (method, path) == ("POST", "/v1/agent-registrations"):
            return self._open(body)
        if method == "GET" and path.startswith("/v1/agent-registrations/"):
            wanted = path.removeprefix("/v1/agent-registrations/")
            found = [o for o in self.opened.values() if o["registration_id"] == wanted]
            if not found:
                return _refusal(404, "registration_not_found")
            opened = found[0]
            agent_id = opened["agent_id"]
            if not self.registration_expires:
                self.maybe_accept(agent_id)
            read = recorded("registration_read")
            read.update(registration_id=wanted, agent_id=agent_id,
                        display_name=opened["display_name"])
            if agent_id in self.agents:
                read.update(state="accepted", accepted_at="2026-12-21T12:00:00Z")
            elif self.registration_expires:
                read["state"] = "expired"
            return httpx.Response(200, json=read)
        if method == "GET" and path.startswith("/v1/agents/") and path.endswith("/track"):
            agent_id = path.removeprefix("/v1/agents/").removesuffix("/track")
            if agent_id not in self.agents:
                return _refusal(404, "agent_not_found")
            assert request.url.params.get("order") == "newest_first"
            limit = int(request.url.params.get("limit", "50"))
            return httpx.Response(200, json={"track": self.track[:limit],
                                             "has_more": len(self.track) > limit,
                                             "next_cursor": "c" if len(self.track) > limit
                                             else None, "order": "newest_first"})
        if method == "GET" and path.startswith("/v1/agents/"):
            agent_id = path.removeprefix("/v1/agents/")
            if agent_id not in self.agents:
                return _refusal(404, "agent_not_found")
            agent = copy.deepcopy(self.agents[agent_id])
            agent["credential"] = self.credential
            if agent_id in self.authority:
                agent["gates"] = [{"gate_id": RECORDED["hosted_gate"]["gate_id"],
                                   "display_name": "Bindable MCP Gate", "bindable_operated": True}]
            return httpx.Response(200, json=agent)
        if (method, path) == ("GET", "/v1/agents"):
            return httpx.Response(200, json={"agents": list(self.agents.values()),
                                             "has_more": False, "next_cursor": None})
        if method == "POST" and path.startswith("/v1/agents/") and path.endswith("/state"):
            agent_id = path.removeprefix("/v1/agents/").removesuffix("/state")
            if agent_id not in self.agents:
                return _refusal(404, "agent_not_found")
            before = self.agents[agent_id]["state"]
            if body.get("state") == "retired" and body.get("confirm") is not True:
                return _refusal(400, "request_invalid")
            self.agents[agent_id]["state"] = body["state"]
            return httpx.Response(200, json={"state": body["state"], "previous_state": before,
                                             "occurred_at": "2026-12-21T12:00:00Z"})
        if method == "POST" and path.endswith("/credential"):
            self.issued += 1
            issued = recorded("credential_issued")
            self.credential = {"issued_at": issued["issued_at"], "revoked_at": None}
            return httpx.Response(201, json=issued)
        if (method, path) == ("GET", "/v1/gates"):
            agent_id = request.url.params.get("agent_id")
            gates = [recorded("hosted_gate")] if self.hosted_gate else []
            if agent_id is not None and agent_id not in self.authority:
                gates = []
            return httpx.Response(200, json={"gates": gates, "has_more": False,
                                             "next_cursor": None})
        if method == "GET" and path.startswith("/v1/gates/"):
            gate = recorded("hosted_gate")
            if path.removeprefix("/v1/gates/") != gate["gate_id"]:
                return _refusal(404, "gate_not_found")
            gate.update(authority_history=[], credentials=[])
            if self.gate_read_tools is not None:
                gate["tools"] = self.gate_read_tools
            return httpx.Response(200, json=gate)
        if (method, path) == ("GET", "/v1/downstream-tools"):
            return httpx.Response(200, json={"tools": self.tools, "has_more": False,
                                             "next_cursor": None})
        if method == "POST" and path.startswith("/v1/gates/") and path.endswith("/authority"):
            self.authority.add(body["agent_id"])
            return httpx.Response(201, json={"agent_id": body["agent_id"]})
        if (method, path) == ("GET", "/v1/agent-app-connections"):
            agent_id = request.url.params.get("agent_id", "")
            mine = [c for c in self.connections if c["agent_id"] == agent_id]
            return httpx.Response(200, json={"connections": mine})
        if method == "GET" and path.endswith("/trackpoint/public"):
            which = path.removeprefix("/v1/receipts/").removesuffix("/trackpoint/public")
            if which not in self.outcomes:
                return _refusal(404, "trackpoint_not_recorded")
            return httpx.Response(200, json={"outcome": self.outcomes[which]})
        if method == "GET" and path.startswith("/v1/receipts/") and path.endswith("/public"):
            return httpx.Response(200, json={"record": "public copy from the fake"})
        if method == "GET" and path.startswith("/v1/receipts/"):
            if path.removeprefix("/v1/receipts/") not in ("rcpt-1", "rcpt-2"):
                return _refusal(404, "receipt_not_found")
            return httpx.Response(200, json={
                "agent_id": "did:webvh:QmFake1:api.fake.test:a",
                "receipt": {"action_type": "search_docs", "verdict": "passed",
                            "decided_at": "2026-12-21T13:00:00.000Z",
                            "signing_key_id": "key-from-the-fake", "signature": "3045ab",
                            "nonce": "n-1", "note": "from the fake"}})
        if (method, path) == ("POST", "/v1/verify"):
            fine = body["record"].get("intact", True)
            return httpx.Response(200, json=recorded("verified" if fine else "not_verified"))
        if (method, path) == ("POST", "/v1/verify/pair"):
            return httpx.Response(200, json=recorded("pair_verified"))
        return _refusal(404, "no_such_route")

    def _open(self, body: dict[str, Any]) -> httpx.Response:
        known = [a for a, o in self.opened.items() if o["public_key"] == body["public_key"]]
        new = f"did:webvh:QmFake{len(self.opened) + 1}:api.fake.test:agents:a"
        agent_id = known[0] if known else new
        number = list(self.opened).index(agent_id) + 1 if known else len(self.opened) + 1
        opened = recorded("registration_opened")
        opened.update(agent_id=agent_id, display_name=body["display_name"],
                      public_key=body["public_key"], registration_id=f"reg_{number}",
                      accept_url=f"https://site.example/v1/agents/accept?registration=reg_{number}")
        if not self.accept_offered:
            opened["accept_url"] = None
        self.opened[agent_id] = opened
        answer = {k: v for k, v in opened.items() if k != "public_key"}
        return httpx.Response(201, json=answer)

    def calls(self, method: str | None = None, path: str | None = None) -> list[httpx.Request]:
        return [r for r in self.requests
                if (method is None or r.method == method)
                and (path is None or unquote(r.url.path) == path)]


def _refusal(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "message": f"Refused by the fake: {code}.",
                                        "request_id": "req_fake"})


class Terminal(io.StringIO):
    """A stream that says it is a terminal."""

    def isatty(self) -> bool:
        return True


@dataclass
class Run:
    code: int
    out: str
    err: str
    opened: list[str]

    @property
    def json(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.out)
        return loaded


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Every test keeps its secrets in a fresh folder, never the real keyring."""
    monkeypatch.setenv("BINDABLE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BINDABLE_KEYRING", "off")
    monkeypatch.setenv("BINDABLE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv("NO_COLOR", raising=False)
    for name in ("COLORTERM", "TERM_PROGRAM", "WT_SESSION"):  # not the tester's own terminal
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("BINDABLE_API_URL", raising=False)
    monkeypatch.delenv("BINDABLE_API_KEY", raising=False)
    yield tmp_path / "home"


@pytest.fixture
def fake() -> Iterator[Fake]:
    made = Fake()
    yield made
    accepting = {("POST", "/v1/agents"), ("POST", "/v1/principal"),
                 ("POST", "/v1/account/terms"), ("POST", "/v1/users"),
                 ("POST", "/v1/sign-ins"), ("POST", "/v1/applications/accept-link")}
    for request in made.requests:
        path = unquote(request.url.path)
        assert (request.method, path) not in accepting, f"the tool called {request.method} {path}"
        assert not (request.method == "POST" and path.startswith("/v1/applications/")), path


@pytest.fixture
def run(fake: Fake) -> Any:
    def go(*argv: str, stdin: str = "", tty: bool = False, wait: bool = True,
           slept: list[float] | None = None, api: bool = True,
           runner: Any = None) -> Run:
        opened: list[str] = []
        out = Terminal() if tty else io.StringIO()
        err = io.StringIO()
        now = [0.0]

        def sleep(seconds: float) -> None:
            now[0] += max(seconds, 1.0)
            if slept is not None:
                slept.append(seconds)

        options = Options(wait=wait, timeout=30, interval=1, sleep=sleep,
                          clock=lambda: now[0], opener=opened.append)
        code = main([*(["--api", API] if api else []), *argv],
                    stdin=Terminal(stdin) if tty else io.StringIO(stdin),
                    stdout=out, stderr=err, transport=httpx.MockTransport(fake.handle),
                    wait=options, runner=runner)
        return Run(code, out.getvalue(), err.getvalue(), opened)

    return go


@pytest.fixture
def signed_in(run: Any, fake: Fake) -> Fake:
    assert run("login").code == 0
    return fake


@pytest.fixture
def registered(run: Any, signed_in: Fake) -> str:
    result = run("--json", "agent", "register", "--name", "Docs helper")
    assert result.code == 0, result.out
    return str(result.json["result"]["agent_id"])
