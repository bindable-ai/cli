# Changelog

## 0.5.0 (not released)

- 0.5.0 replaces the earlier `bindable` library on PyPI (0.2.0 and before) with
  the command line tool.
- Every command for one agent (`agent show`, `agent retire`, `agent
  credential`, `gate install`, `gate connect`, `gate status`, `receipt list`)
  lets you pick it when you name none and have more than one: a numbered list
  with each agent's name, state and Gate; type the number or the name, and the
  tool prints the chosen agent's Agent ID and web address. With one agent, it
  is used without asking. These commands no longer go by the agent this
  machine used last.
- With `--json` or `--no-wait`, or without a terminal, nothing is asked: the
  command stops with exit code 3 and lists the agents.
- `bindable agent retire --yes` is refused unless you name the agent to retire.
- When a session has ended, the message names `bindable auth login`.
- `bindable receipt list` on a terminal numbers the Receipts and offers to
  show one, by number or Receipt ID, as `bindable receipt show ID` does.
- The Bindable logo is at the top of `bindable`, `bindable --help`,
  `bindable menu`, `bindable status` and `bindable setup`, on a terminal at
  least 80 columns wide that shows 24-bit colour. Everywhere else (a narrower
  terminal, `NO_COLOR`, a pipe) it is one line, `BINDABLE AI`. With `--json`
  there is neither.

## 0.4.0 (tagged, not published)

- `bindable setup --name NAME` uses your agent of that name if you have one,
  and creates it if not. It never uses another agent in its place. Every step
  prints the agent's name beside its Agent ID.
- `bindable gate connect` and the last step of `bindable setup` print the
  client's command (or run it, with `--apply`), then stop with exit code 3
  and the next step: sign in from the client, which opens the Bindable
  approval page, then run `bindable gate status`. The tool no longer waits
  for an approval it did not start.
- `bindable gate status` lists the names of the MCP tools registered on the
  Gate.
- The Gate is added to a client as `bindable`, or `bindable-staging` when the
  env is staging. With `--apply`, if Claude Code already has a server by that
  name, the tool says so, changes nothing and points to `/mcp`.
- Every next step names the agent by its name, not its Agent ID.
- The hosted Gate is always printed as the Bindable MCP Gate.
- `bindable gate status` shows the clients in its state: `Gate installed, no
  client`, or `connected (Claude Code, Codex)`. The separate clients line is
  gone.
- `bindable agent show` and `bindable status` print the mode as Tracking or
  Control; `--json` gives `tracking` or `control`.
- New `bindable receipt list --agent NAME [--limit N]`: the agent's Receipts,
  newest first, with the time, outcome (Released or Blocked), action and
  Receipt ID; `--json` too.
- `bindable receipt show` sums the Receipt up first: action, outcome, when it
  was decided, who signed it, and the Agent ID. Every field is in `--json`.

## 0.3.0 (not released)

The command line tool, in its own repository. The `bindable` package now
carries only the tool.

- Commands are a noun, then a verb, each with `--help` and one example:
  `auth login|status|logout`, `whoami`, `agent list|create|show|retire|credential`,
  `gate install|connect|status`, `receipt verify|show`, `config set|show`,
  `setup`, `status`, `doctor` and `menu`. `login`, `logout`, `agent register`
  and `verify` still work as the earlier names.
- `bindable` on its own shows the Bindable AI banner and the command groups;
  `bindable --help` lists every command by group with an example.
- `bindable auth login`: prints a link and a confirmation code and opens the
  browser; the person approves there and the tool keeps the session. A new
  sign-up waiting for approval is told to run `bindable auth login` again once
  approved.
- `bindable agent create --name NAME`: the key pair is made on this machine and
  only its public key is sent. Accountability is accepted on the website.
  Waiting shows a spinner and repeats the link after a minute.
- `bindable agent credential`: into the keyring, never printed; warns and asks
  before a new one cancels the earlier one.
- `bindable gate connect --client claude-code|codex|gemini [--apply]`: the
  hosted MCP Gate, with the exact command for the client, or runs it.
- `bindable receipt verify`: asks Bindable to verify a Receipt, and says why
  not when it does not.
- `bindable config set env staging|production`, `--env` for one command;
  production by default. `BINDABLE_API_URL` still works.
- `bindable doctor` checks the machine, with a fix for each problem.
- Every command takes `--json` and `--no-wait`. Exit codes: 0 ok, 1 error,
  3 action needed, 5 not signed in. Every error names the next command.
- Secrets are kept in the system keyring, or in `~/.bindable/secrets.json` (0600).
- On Python 3.11, `importlib-metadata` stays below 10.2.

Earlier releases of the `bindable` package on PyPI (0.0.1 to 0.2.0) were a
different library and are not continued here.
