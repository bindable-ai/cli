# bindable

Tag, track, and control your agents across domains and ecosystems.

`bindable` is the Bindable command line tool. It takes you from installing the
tool to your agent's first tracked action, staying in the terminal except
where a person has to act in the browser: signing in, accepting the terms,
accepting accountability for the agent, and approving a client's connection.

> **Not released yet.** It is not on PyPI or Homebrew yet. Until it is, install
> it from this repository: `pipx install git+https://github.com/bindable-ai/cli`

## Quick start

Python 3.10 or newer.

```bash
pipx install bindable
bindable auth login
bindable agent create --name "My agent"
bindable gate connect --client claude-code
bindable status
```

`brew install bindable` will work too once it is published. Run `bindable` on
its own for the command groups, and `bindable --help` for an example of each.
`bindable setup --client claude-code --name "My agent"` runs the same steps in
order and resumes where it stopped. With `--name`, setup uses your agent of
that name if you have one, or creates it; it never picks another agent.

## Commands

Commands are a noun, then a verb. Every command has `--help` with one example.

| Group | Commands |
| --- | --- |
| auth | `auth login`, `auth status`, `auth logout`, `whoami` |
| agent | `agent list`, `agent create`, `agent show`, `agent retire`, `agent credential` |
| gate | `gate install`, `gate connect`, `gate status` |
| receipt | `receipt list`, `receipt show`, `receipt verify` |
| config | `config set env staging\|production`, `config show` |
| more | `setup`, `status`, `doctor`, `menu` |

The earlier names still work: `login`, `logout`, `agent register`, `verify`.

## Sign in

```bash
bindable auth login
```

The tool prints a link and a confirmation code, and opens the link in your
browser. Sign in or sign up there, check that the page shows the same code,
and approve. The tool waits, then keeps the session in your system keyring.
The link works once and lasts 10 minutes. You never type a password or a code
into the terminal.

If you are new and your sign-up is waiting for approval, the tool says so and
stops. Run `bindable auth login` again once approved.

`bindable auth status` and `bindable whoami` say who is signed in, and to which
env. `bindable auth logout` signs out and clears the session from the keyring.

## Create an agent

```bash
bindable agent create --name "My agent"
```

The tool makes the agent's key pair on your machine and sends only the public
key. It shows the preview Agent ID and opens the accountability page on the
website. You accept accountability there, never in the terminal. While it
waits, the tool says "Waiting for you to accept in the browser (Ctrl+C to
cancel)", and repeats the link after a minute. Then it prints the Agent ID.
The private key stays on this machine, in the keyring.

```bash
bindable agent list
bindable agent show "My agent"
bindable agent retire "My agent"
```

`agent show` and `agent retire` take an Agent ID or a name.

Every command for one agent (these two, and those that take `--agent`) can be
run without naming it. If you have one agent, it is used. If you have more, the
tool lists them with their state and Gate, and you type a number or a name. It
then prints the Agent ID and web address of the one you chose. With `--json` or
`--no-wait`, or without a terminal, it does not ask: it stops with exit code 3
and lists the agents. `agent retire --yes` always needs the agent's name or
Agent ID.

Retiring an agent
stops it from acting and is permanent, so the tool asks first (`--yes` skips the
question).

A client that cannot sign in needs an agent credential:

```bash
bindable agent credential --agent "My agent"
```

It goes into your keyring and is never shown. An agent has one credential at a
time: a new one cancels the earlier one and disconnects the machine using it,
so the tool warns and asks first (`--replace` skips the question).

## Connect a Gate

The hosted MCP Gate runs at `https://mcp.bindable-ai.com/mcp`, so there is
nothing to install on your machine.

```bash
bindable gate connect --agent "My agent" --client claude-code
```

This connects the Gate to the agent (as `bindable gate install` does), then
prints the exact command for your client. Add `--apply` and the tool runs it
for you. Then it stops (exit code 3) and says what to do next, because the
next step happens in your client, not in this tool:

```
Next: start Claude Code, run /mcp, choose bindable and sign in; your browser
then opens the Bindable approval page. Then run bindable gate status --agent 'My agent'
```

On the approval page, choose your agent and approve.

The Gate is added to your client as `bindable`, or as `bindable-staging` when
the env is staging, so both can sit side by side. If your client already has a
server by that name, `--apply` says so and changes nothing: run `/mcp` in the
client and choose it.

| Client | Command |
| --- | --- |
| Claude Code | `claude mcp add --transport http --scope user bindable https://mcp.bindable-ai.com/mcp`, then start Claude Code, run `/mcp`, choose `bindable` and sign in |
| Codex CLI (unconfirmed) | `codex mcp add bindable --url https://mcp.bindable-ai.com/mcp`, then `codex mcp login bindable` |
| Gemini CLI (unconfirmed) | `gemini mcp add --transport http --scope user bindable https://mcp.bindable-ai.com/mcp`, then run `/mcp auth bindable` in Gemini CLI |

On staging, each `bindable` above is `bindable-staging`, and the address is
the one Bindable gives for its hosted MCP Gate.

Codex CLI and Gemini CLI are unconfirmed: Bindable has not tested them yet.

`bindable gate status --agent "My agent"` shows the Gate, its state, the
names of the MCP tools registered on the Gate, and the time of the last
action. The state is `Gate not installed`, `Gate installed, no client`, or
`connected (Claude Code, Codex)` with the clients signed in.

## Receipts

```bash
bindable receipt list --agent "My agent" --limit 10
bindable receipt show ID
bindable receipt verify receipt.json
bindable receipt verify --receipt ID
```

`receipt list` shows the agent's Receipts, newest first: the time, the
outcome (Released or Blocked), the action and the Receipt ID. On a terminal the
list is numbered: type a number or a Receipt ID to show that Receipt, or Enter
to leave. `receipt show` sums one up: the action, its outcome, when it was
decided, who signed it and the Agent ID. `bindable --json receipt show ID` gives every field.

`receipt verify` asks Bindable to verify the Receipt online and prints
Verified, or Not verified with the reason. The tool does no checking of its
own.

## Environments

The tool talks to production unless you choose otherwise:

```bash
bindable config set env staging
bindable config show
bindable --env production status
```

The choice is saved in your user config folder (`~/.config/bindable/config.json`,
or under `$XDG_CONFIG_HOME`). `--env` changes it for one command.
`BINDABLE_API_URL`, and `--api URL` for one command, still work. Each env keeps
its own session. `status`, `whoami` and every `--json` answer say which env
was used.

## When something is wrong

```bash
bindable doctor
```

It checks your Python version, the keyring, the env, whether Bindable can be
reached, and whether you are signed in. Each failed check comes with a fix.

## For agents and scripts

Every command takes `--json`, and then prints one JSON object on standard
output: `{"ok": true, "command": ..., "api": ..., "env": ..., "result": {...}}`,
or the same with `"ok": false` and `"error": {"code": ..., "message": ...}`.
Anything said along the way goes to standard error. `bindable --json` lists
every command.

`--no-wait` stops at a step where a person has to act, with the link in the
answer. Show the link to the person, then run the same command again.

| Exit code | Meaning |
| --- | --- |
| 0 | ok |
| 1 | error: Bindable refused, a Receipt did not verify, the command was wrong, or Bindable could not be reached |
| 3 | action needed: a person has to act, or say yes; run the same command again |
| 5 | not signed in: run `bindable auth login` |

Every error message names the next command to run. An agent driving the tool
cannot accept anything for the person.

| Option | |
| --- | --- |
| `--json` | one JSON object on standard output |
| `--env ENV` | staging or production, for one command |
| `--api URL` | a Bindable API address, for one command (also `BINDABLE_API_URL`) |
| `--no-wait` | do not wait for a person; exit 3 |
| `--no-browser` | show links without opening them |
| `--timeout SECONDS` | how long to wait for a person (default 900) |
| `BINDABLE_API_KEY` | without a session, the commands that accept a developer API key use this one. It is never stored or printed |

## What is kept on your machine

See [SECURITY.md](https://github.com/bindable-ai/cli/blob/main/SECURITY.md).

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
python release/build.py dist
```

The tests run every command against a recorded fake of the Bindable API, and a
wording check over every file, commit message and branch name.

## Licence

Apache-2.0. See [LICENSE](https://github.com/bindable-ai/cli/blob/main/LICENSE).
