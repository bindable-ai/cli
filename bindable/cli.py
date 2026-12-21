"""``bindable``: from installing the tool to a first verified Receipt.

    bindable                      a menu (arrow keys, Enter)
    bindable setup                every step below, in order, resuming where it stopped
    bindable login                sign in through the browser
    bindable logout
    bindable agent register --name NAME
    bindable agent credential     only for a client that cannot sign in
    bindable gate install         connect the hosted MCP Gate to the agent
    bindable gate connect --client claude-code|codex
    bindable verify FILE | --receipt ID
    bindable status

Without a session, the commands that Bindable allows with a developer API key
(agent credential, gate install, gate connect, status) use one from the
``BINDABLE_API_KEY`` environment variable. It is never stored or printed.
Signing in and registering an agent always need the browser.

Every command takes ``--json`` (one JSON object on standard output) and
``--no-wait`` (stop with exit code 3 instead of waiting for the browser), so
an agent can drive it. Exit codes are listed in ``bindable.errors``.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from typing import Any, TextIO

import httpx

from . import commands, errors
from ._version import __version__
from .api import DEFAULT_API, Api
from .errors import Stop, Usage
from .handoff import Options
from .menu import choose
from .output import Output
from .store import Store


def _common(parser: argparse.ArgumentParser, *, top: bool) -> None:
    """The options every command takes, before or after the command name."""
    default: Any = None if top else argparse.SUPPRESS
    parser.add_argument("--json", action="store_true", default=False if top else default,
                        help="print one JSON object, for an agent")
    parser.add_argument("--api", default=default, metavar="URL",
                        help=f"Bindable API address (default {DEFAULT_API}, or BINDABLE_API_URL)")
    parser.add_argument("--no-wait", action="store_true", default=False if top else default,
                        help="do not wait for a browser step; exit 3 and run again later")
    parser.add_argument("--no-browser", action="store_true", default=False if top else default,
                        help="show links without opening them")
    parser.add_argument("--timeout", type=float, default=900.0 if top else default,
                        metavar="SECONDS", help="how long to wait for a browser step")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bindable",
        description="Bindable: tag, track, and control your agents across domains and ecosystems.",
        epilog="Run with no command for a menu.",
    )
    parser.add_argument("--version", action="version", version=f"bindable {__version__}")
    _common(parser, top=True)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def command(name: str, text: str, into: Any = sub) -> argparse.ArgumentParser:
        made: argparse.ArgumentParser = into.add_parser(name, help=text, description=text)
        _common(made, top=False)
        return made

    command("login", "sign in through the browser").add_argument(
        "--again", action="store_true", help="sign in again even with a session here")
    command("logout", "end the session on this machine")

    agent = sub.add_parser("agent", help="register an agent, or get its credential")
    agent_sub = agent.add_subparsers(dest="agent_command", metavar="COMMAND")
    register = command("register", "make the key pair here and register the agent", agent_sub)
    register.add_argument("--name", help="the agent's name")
    credential = command("credential", "issue an agent credential (only if the client "
                         "cannot sign in)", agent_sub)
    credential.add_argument("--agent", metavar="AGENT_ID")
    credential.add_argument("--replace", action="store_true",
                            help="replace a credential in force, without asking")
    credential.add_argument("--print", dest="print_value", action="store_true",
                            help="write the kept credential to a pipe or file")

    gate = sub.add_parser("gate", help="install and connect the Gate")
    gate_sub = gate.add_subparsers(dest="gate_command", metavar="COMMAND")
    install = command("install", "connect the hosted MCP Gate to the agent", gate_sub)
    install.add_argument("--agent", metavar="AGENT_ID")
    install.add_argument("--gate", default="hosted-mcp", choices=["hosted-mcp"])
    connect = command("connect", "add the Gate to your AI client and approve it", gate_sub)
    connect.add_argument("--agent", metavar="AGENT_ID")
    connect.add_argument("--client", choices=sorted(commands.CLIENTS))

    check = command("verify", "ask Bindable to verify a Receipt or Trackpoint")
    check.add_argument("file", nargs="?", help="a JSON file, or - for standard input")
    check.add_argument("--receipt", dest="receipt", metavar="ID",
                       help="the ID of a Receipt; its public copy is verified")

    command("status", "where this machine stands, and the next step")

    setup = command("setup", "run every step in order, resuming where it stopped")
    setup.add_argument("--name", help="the agent's name")
    setup.add_argument("--client", choices=sorted(commands.CLIENTS))
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    transport: httpx.BaseTransport | None = None,
    wait: Options | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    name = " ".join(p for p in (args.command, getattr(args, "agent_command", None),
                                getattr(args, "gate_command", None)) if p)
    api_url = (args.api or os.environ.get("BINDABLE_API_URL") or DEFAULT_API).rstrip("/")
    out = Output(as_json=args.json, command=name or "menu", api=api_url,
                 out=stdout, err=stderr, stdin=stdin)
    store = Store(api_url)
    api = Api(api_url, session=store.get_secret("session"),
              api_key=os.environ.get("BINDABLE_API_KEY", "").strip() or None, transport=transport)
    options = wait or Options()
    options.wait = options.wait and not args.no_wait
    options.open_browser = options.open_browser and not args.no_browser
    options.timeout = args.timeout if wait is None else options.timeout
    ctx = commands.Context(out=out, api=api, store=store, wait=options)
    try:
        if not args.command:
            if not out.interactive:
                parser.print_help(out.out if not args.json else out.err)
                raise Usage("Give a command, or run bindable in a terminal for the menu.")
            return _menu(ctx, args)
        return _run(ctx, args, name, out.out)
    except Stop as stop:
        return out.failed(stop)
    except KeyboardInterrupt:
        return out.failed(Stop("Stopped. Run the same command again to go on.",
                               code="interrupted"))
    except Exception as failed:  # a person never sees a traceback
        return out.failed(Stop(
            f"Something unexpected happened ({type(failed).__name__}). Nothing secret was "
            "printed. Run the command again; if it happens again, report it with "
            "bindable --version.", code="unexpected"))
    finally:
        api.close()


def _run(ctx: commands.Context, args: argparse.Namespace, name: str, stdout: TextIO) -> int:
    result = _dispatch(ctx, args, name, stdout)
    if name == "agent credential" and args.print_value:
        return result.exit_code
    ctx.out.done(result.result, result.lines, ok=result.exit_code == errors.OK)
    return result.exit_code


def _dispatch(ctx: commands.Context, args: argparse.Namespace, name: str,
              stdout: TextIO) -> commands.Result:
    if name == "login":
        return commands.login(ctx, again=args.again)
    if name == "logout":
        return commands.logout(ctx)
    if name == "agent register":
        given = args.name
        if not given and ctx.out.interactive:
            given = ctx.out.ask_text("Name for the agent")
        return commands.agent_register(ctx, name=given or "")
    if name == "agent credential":
        return commands.agent_credential(ctx, agent=args.agent, replace=args.replace,
                                         print_value=args.print_value, stdout=stdout)
    if name == "gate install":
        return commands.gate_install(ctx, agent=args.agent, gate=args.gate)
    if name == "gate connect":
        client = args.client or (_pick_client(ctx) if ctx.out.interactive else None)
        if not client:
            raise Usage("Choose a client with --client: claude-code or codex",
                        code="client_missing")
        return commands.gate_connect(ctx, agent=args.agent, client=client)
    if name == "verify":
        return commands.verify(ctx, file=args.file, receipt=args.receipt,
                               stdin=ctx.out.stdin)
    if name == "status":
        return commands.status(ctx)
    if name == "setup":
        return commands.setup(ctx, name=args.name, client=args.client,
                              choose_client=lambda: _pick_client(ctx))
    raise Usage(f"Unknown command: bindable {name}. Run: bindable --help")


def _pick_client(ctx: commands.Context) -> str | None:
    keys = list(commands.CLIENTS)
    picked = choose("Which client runs this agent?", [commands.CLIENTS[k] for k in keys],
                    out=ctx.out.out)
    return keys[picked] if picked is not None else None


MENU = [
    ("Set up everything, step by step", "setup"),
    ("Sign in", "login"),
    ("Register an agent", "agent register"),
    ("Install the Gate", "gate install"),
    ("Connect an AI client", "gate connect"),
    ("Verify a Receipt", "verify"),
    ("Status", "status"),
    ("Sign out", "logout"),
    ("Quit", ""),
]


def _menu(ctx: commands.Context, args: argparse.Namespace) -> int:
    ctx.out.say(f"Bindable {__version__}")
    picked = choose("What would you like to do?", [label for label, _ in MENU], out=ctx.out.out)
    if picked is None or not MENU[picked][1]:
        return errors.OK
    name = MENU[picked][1]
    defaults = {"again": False, "name": None, "agent": None, "client": None, "gate": "hosted-mcp",
                "replace": False, "print_value": False, "file": None, "receipt": None}
    for key, value in defaults.items():
        setattr(args, key, value)
    if name == "verify":
        given = ctx.out.ask_text("Receipt ID, or the path of a downloaded file")
        if os.path.exists(given) or given == "-":
            args.file = given
        else:
            args.receipt = given or None
    ctx.out.command = name
    return _run(ctx, args, name, ctx.out.out)


if __name__ == "__main__":
    sys.exit(main())
