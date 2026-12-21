# Security

## Reporting a problem

Please do not open a public issue for a security problem. Report it privately
through GitHub: on this repository, open **Security**, then **Report a
vulnerability**. Say what you found, how to reproduce it, and which version of
`bindable` you ran (`bindable --version`).

## What the tool keeps, and where

- **The session** from signing in, **each agent's private key**, and **an agent
  credential** if you ask for one. They are kept in your system keyring. Where
  there is no keyring, they are kept in `~/.bindable/secrets.json`, readable by
  your user only (file 0600, folder 0700).
- **Progress that is not secret**, such as which agent is current, in
  `~/.bindable/state.json` (0600).
- **The env you chose** with `bindable config set env`, in
  `~/.config/bindable/config.json`.

The tool never prints a session, a private key or a credential, and it reaches
the system keyring only through the `keyring` library.

## What the tool sends

- Your agent's **public key** when you register it. The private key never
  leaves your machine.
- The records you ask it to verify.
- Your session, with the calls that need one.

You type no password and no one-time code into the terminal. Signing in, the
terms, accountability for an agent and approving a client's connection all
happen in your browser, on Bindable's pages. The tool never accepts them for
you, and neither can an agent that runs it.

## Supported versions

Only the latest release gets security fixes.
