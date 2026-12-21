# Changelog

## 0.3.0 (not released)

The command line tool, in its own repository. The `bindable` package now
carries only the tool.

- `bindable login`: prints a link and a confirmation code and opens the
  browser; the person approves there and the tool keeps the session. A new
  sign-up waiting for review is told to run `bindable login` again once
  approved. A sign-in left waiting with `--no-wait` goes on at the next run.
- `bindable agent register --name NAME`: the agent's key pair is made on this
  machine and only its public key is sent. Accountability is accepted in the
  browser.
- `bindable agent credential`: an agent credential, only for a client that
  cannot sign in. Asks before replacing one in force.
- `bindable gate install` and `bindable gate connect --client claude-code|codex`:
  the hosted MCP Gate, with the exact command to add it to the client.
- `bindable verify`: asks Bindable to verify a Receipt.
- `bindable status` and `bindable setup`, and a menu when run with no command.
- Every command takes `--json` and `--no-wait`, and ends with a documented exit code.
- Secrets are kept in the system keyring, or in `~/.bindable/secrets.json` (0600).

Earlier releases of the `bindable` package on PyPI (0.0.1 to 0.2.0) were a
different library and are not continued here.
