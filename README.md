# bindable

Tag, track, and control your agents across domains and ecosystems.

`bindable` is the Bindable command line tool. It takes you from installing the
tool to your agent's first tracked action, staying in the terminal except
where a person has to act in the browser: signing in, accepting the terms,
accepting accountability for the agent, and approving a client's connection.

> **Not released yet.** Signing in and registering an agent from the terminal
> need a Bindable service that offers them. Where one does not, `bindable login`
> says so and stops.

## Install

Python 3.10 or newer.

```bash
pipx install git+https://github.com/bindable-ai/cli
bindable --version
```

`pip install git+https://github.com/bindable-ai/cli` works too.

## The quick way

```bash
bindable setup --name "My agent" --client claude-code
```

`setup` runs the four steps below in order. Run it again at any time: it skips
what is done and goes on from where it stopped. Run `bindable` on its own for a
menu (arrow keys and Enter).

## 1. Sign in

```bash
bindable login
```

The tool prints a link and a confirmation code, and opens the link in your
browser. Sign in or sign up there, check that the page shows the same code,
and approve. The tool waits, then keeps the session. The link works once and
lasts 10 minutes. You never type a password or a code into the terminal.

If you are new and your sign-up waits for review, the tool says so and stops.
Once you are approved, run `bindable login` again.

## 2. Register an agent

```bash
bindable agent register --name "My agent"
```

The tool makes the agent's key pair on your machine and sends only the public
key. Your browser opens on the accountability statement for the agent, with its
Agent ID. Read it and accept it there; the tool waits, then shows the Agent ID.
The private key stays on your machine.

## 3. Connect a Gate

The hosted MCP Gate runs at `https://mcp.bindable-ai.com/mcp`, so there is
nothing to install on your machine. Connect it to your agent:

```bash
bindable gate install
```

Then add it to your AI client:

```bash
bindable gate connect --client claude-code
```

The tool prints the exact command for your client and waits while you approve
the connection:

| Client | Command | Then |
| --- | --- | --- |
| Claude Code | `claude mcp add --transport http --scope user bindable https://mcp.bindable-ai.com/mcp` | start Claude Code, run `/mcp`, choose `bindable` and sign in |
| Codex CLI | `codex mcp add bindable --url https://mcp.bindable-ai.com/mcp` then `codex mcp login bindable` | the browser opens |

Your browser opens a Bindable approval page: choose your agent and approve.
Sign-in from Codex CLI has not been confirmed by Bindable yet.

A client that cannot sign in needs an agent credential instead:

```bash
bindable agent credential
```

Asking for a new credential when the agent already has one disconnects the
machine using the old one. The tool asks before it does that (with `--json`, pass
`--replace`). The credential is kept in your keyring and never shown; to hand it
to a program, use `bindable agent credential --print | <program>`.

## 4. Your first tracked action

The hosted MCP Gate offers your agent the MCP tools registered for your
Account. Register one on the Developers site, then ask your agent to use it.
Each tool call through the Gate is recorded before it happens.

Check where you stand at any time:

```bash
bindable status
```

Verify a Receipt with Bindable, by its ID or from a downloaded file:

```bash
bindable verify --receipt <ID>
bindable verify receipt.json
```

## For agents and scripts

Every command takes `--json` and then prints one JSON object on standard output:
`{"ok": true, "result": {...}}`, or `{"ok": false, "error": {"code": ..., "message": ...}}`.
Anything said along the way goes to standard error.

`--no-wait` stops at a browser step instead of waiting, with the link in the
answer. Show the link to the person, then run the same command again.

| Exit code | Meaning |
| --- | --- |
| 0 | done |
| 1 | Bindable refused, or the record did not verify |
| 2 | the command or its input is wrong |
| 3 | a person still has to act in the browser; run the command again later |
| 4 | Bindable could not be reached |
| 5 | not signed in on this machine: run `bindable login` |
| 6 | a step needs a yes that was not given |

An agent driving the tool cannot accept anything for the person. Signing in,
the terms, accountability and connection approval are always done by the
person, in the browser.

## Options

| Option | |
| --- | --- |
| `--api URL` | the Bindable API, default `https://api.bindable-ai.com` (also `BINDABLE_API_URL`) |
| `--no-browser` | show links without opening them |
| `--timeout SECONDS` | how long to wait for a browser step (default 900) |
| `BINDABLE_API_KEY` | without a session, `gate install`, `gate connect`, `agent credential` and `status` use this developer API key. It is never stored or printed. Signing in and registering an agent always need the browser |

## What is kept on your machine

See [SECURITY.md](SECURITY.md).

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
python release/build.py dist
```

The tests run every command against a recorded fake of the Bindable API, and a
wording check over every file, commit message and branch name.

## Licence

Apache-2.0. See [LICENSE](LICENSE).
