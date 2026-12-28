"""``bindable``: tag, track, and control your agents across domains and ecosystems.

Commands are a noun, then a verb (``bindable agent list``), as in other
developer tools. Each has ``--help`` with its purpose and one example.
``bindable --help`` lists them all, by group. The earlier names (``login``,
``logout``, ``agent register``, ``verify``) still work as aliases.

Every command takes ``--json`` (one JSON object on standard output, prose on
standard error) and ``--no-wait`` (stop with exit code 3 instead of waiting
for a person), so an agent can drive it. Exit codes are in ``bindable.errors``.

Without a session, the commands that Bindable allows with a developer API key
use one from the ``BINDABLE_API_KEY`` environment variable. It is never stored
or printed.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn, TextIO

import httpx

from . import commands, config, errors
from ._version import __version__
from .api import Api
from .banner import TAGLINE, banner
from .errors import Stop, Usage
from .handoff import Options
from .menu import choose
from .output import Output
from .store import Store

GROUPS = ("auth", "agent", "gate", "receipt", "config", "more")


@dataclass(frozen=True)
class Command:
    words: str
    group: str
    purpose: str
    example: str
    alias_of: str | None = None


COMMANDS = [
    Command("auth login", "auth", "Sign in through the browser, with a link and a code",
            "bindable auth login"),
    Command("auth status", "auth", "Show whether you are signed in, and to which env",
            "bindable auth status"),
    Command("auth logout", "auth", "Sign out and clear the session from the keyring",
            "bindable auth logout"),
    Command("whoami", "auth", "Show who is signed in, and the env", "bindable whoami"),
    Command("agent list", "agent", "List your agents: name, Agent ID, state, Gate",
            "bindable agent list --json"),
    Command("agent create", "agent",
            "Create an agent; you accept accountability on the website",
            'bindable agent create --name "Docs helper"'),
    Command("agent show", "agent", "Show one agent, by Agent ID or name",
            'bindable agent show "Docs helper"'),
    Command("agent retire", "agent", "Retire an agent (permanent; asks to confirm)",
            'bindable agent retire "Docs helper"'),
    Command("agent credential", "agent",
            "Issue an agent credential into the keyring (never printed)",
            'bindable agent credential --agent "Docs helper"'),
    Command("gate install", "gate", "Connect the hosted MCP Gate to an agent",
            'bindable gate install --agent "Docs helper"'),
    Command("gate connect", "gate", "Add the Gate to Claude Code, Codex or Gemini",
            'bindable gate connect --agent "Docs helper" --client claude-code'),
    Command("gate status", "gate", "Show the Gate, its state, clients, tools and last action",
            'bindable gate status --agent "Docs helper"'),
    Command("receipt verify", "receipt", "Ask Bindable to verify a Receipt",
            "bindable receipt verify receipt.json"),
    Command("receipt show", "receipt", "Show one Receipt", "bindable receipt show ID"),
    Command("receipt list", "receipt", "List an agent's Receipts, newest first",
            "bindable receipt list --agent \"Docs helper\" --limit 10"),
    Command("config set", "config", "Save a setting: env staging or production",
            "bindable config set env staging"),
    Command("config show", "config", "Show the env and where it comes from",
            "bindable config show"),
    Command("setup", "more", "Sign in, find or create the agent and connect the Gate, in order",
            "bindable setup --client claude-code --name \"Docs helper\""),
    Command("status", "more", "Where this machine stands, and the next step",
            "bindable status"),
    Command("doctor", "more", "Check Python, keyring, env, Bindable and sign-in",
            "bindable doctor"),
    Command("menu", "more", "Choose a command from a menu", "bindable menu"),
    Command("login", "alias", "Same as: bindable auth login", "bindable login",
            alias_of="auth login"),
    Command("logout", "alias", "Same as: bindable auth logout", "bindable logout",
            alias_of="auth logout"),
    Command("agent register", "alias", "Same as: bindable agent create",
            'bindable agent register --name "Docs helper"', alias_of="agent create"),
    Command("verify", "alias", "Same as: bindable receipt verify",
            "bindable verify receipt.json", alias_of="receipt verify"),
]
BY_WORDS = {c.words: c for c in COMMANDS}
GROUP_TITLES = {"auth": "Auth", "agent": "Agents", "gate": "Gate", "receipt": "Receipts",
                "config": "Config", "more": "More", "alias": "Earlier names, still working"}


class _ArgumentError(Exception):
    def __init__(self, message: str, prog: str) -> None:
        super().__init__(message)
        self.message = message
        self.prog = prog


class Parser(argparse.ArgumentParser):
    """Exit code 1 on a usage error, and a message that names the next command."""

    def error(self, message: str) -> NoReturn:
        raise _ArgumentError(message, self.prog)


def _common(parser: argparse.ArgumentParser, *, top: bool) -> None:
    """The options every command takes, before or after the command name."""
    default: Any = None if top else argparse.SUPPRESS
    flag: Any = False if top else argparse.SUPPRESS
    options = parser.add_argument_group("options for every command")
    options.add_argument("--json", action="store_true", default=flag,
                         help="print one JSON object, for an agent or a script")
    options.add_argument("--env", default=default, choices=sorted(config.ENVS),
                         help="use this env for one command (else the saved one)")
    options.add_argument("--api", default=default, metavar="URL",
                         help="use this Bindable API address for one command")
    options.add_argument("--no-wait", action="store_true", default=flag,
                         help="do not wait for a person; exit 3, and run again later")
    options.add_argument("--no-browser", action="store_true", default=flag,
                         help="show links without opening them")
    options.add_argument("--timeout", type=float, default=900.0 if top else default,
                         metavar="SECONDS", help="how long to wait for a person")


def _leaf(into: Any, name: str, words: str) -> argparse.ArgumentParser:
    command = BY_WORDS[words]
    made: argparse.ArgumentParser = into.add_parser(
        name, description=f"{command.purpose}.",
        epilog=f"Example:\n  {command.example}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    made.set_defaults(words=command.alias_of or words, said=words)
    _common(made, top=False)
    return made


def _group(sub: Any, name: str) -> tuple[argparse.ArgumentParser, Any]:
    listed = [c for c in COMMANDS if c.words.startswith(name + " ")]
    text = "\n".join(f"  {c.words:<18} {c.purpose}" for c in listed)
    example = next(c.example for c in listed if c.alias_of is None)
    made = sub.add_parser(name, description=f"bindable {name} commands:\n\n{text}",
                          epilog=f"Example:\n  {example}",
                          formatter_class=argparse.RawDescriptionHelpFormatter)
    made.set_defaults(words=None, group=name)
    _common(made, top=False)
    return made, made.add_subparsers(metavar="COMMAND", parser_class=Parser,
                                     title="commands", help="one of the commands above")


def _limit(given: str) -> int:
    try:
        number = int(given)
    except ValueError:
        number = 0
    if not 1 <= number <= 200:
        raise argparse.ArgumentTypeError("give a number from 1 to 200")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = Parser(prog="bindable", add_help=False)
    parser.add_argument("-h", "--help", action="store_true", default=False)
    parser.add_argument("--version", action="version", version=f"bindable {__version__}")
    _common(parser, top=True)
    parser.set_defaults(words=None, said=None, group=None)
    sub = parser.add_subparsers(metavar="COMMAND", parser_class=Parser)

    _, auth = _group(sub, "auth")
    _leaf(auth, "login", "auth login").add_argument(
        "--again", action="store_true", help="sign in again even with a session here")
    _leaf(auth, "status", "auth status")
    _leaf(auth, "logout", "auth logout")
    _leaf(sub, "whoami", "whoami")
    _leaf(sub, "login", "login").add_argument("--again", action="store_true",
                                              help="sign in again even with a session here")
    _leaf(sub, "logout", "logout")

    _, agent = _group(sub, "agent")
    _leaf(agent, "list", "agent list")
    for name in ("create", "register"):
        _leaf(agent, name, f"agent {name}").add_argument("--name", help="the agent's name")
    which = "an Agent ID or an agent's name; without it, you pick from a list"
    _leaf(agent, "show", "agent show").add_argument("agent", metavar="ID_OR_NAME", nargs="?",
                                                    help=which)
    retire = _leaf(agent, "retire", "agent retire")
    retire.add_argument("agent", metavar="ID_OR_NAME", nargs="?", help=which)
    retire.add_argument("--yes", action="store_true", help="do not ask; retire it")
    credential = _leaf(agent, "credential", "agent credential")
    credential.add_argument("--agent", metavar="ID_OR_NAME", help=which)
    credential.add_argument("--replace", action="store_true",
                            help="replace (and cancel) a credential in force, without asking")

    _, gate = _group(sub, "gate")
    install = _leaf(gate, "install", "gate install")
    install.add_argument("--agent", metavar="ID_OR_NAME", help=which)
    install.add_argument("--gate", default="hosted-mcp", choices=["hosted-mcp"])
    connect = _leaf(gate, "connect", "gate connect")
    connect.add_argument("--agent", metavar="ID_OR_NAME", help=which)
    connect.add_argument("--client", choices=list(commands.CLIENTS))
    connect.add_argument("--apply", action="store_true",
                         help="run the client's command instead of printing it")
    _leaf(gate, "status", "gate status").add_argument("--agent", metavar="ID_OR_NAME", help=which)

    _, receipt = _group(sub, "receipt")
    for into, name, words in ((receipt, "verify", "receipt verify"), (sub, "verify", "verify")):
        check = _leaf(into, name, words)
        check.add_argument("file", nargs="?", help="a JSON file, or - for standard input")
        check.add_argument("--receipt", dest="receipt", metavar="ID",
                           help="the ID of a Receipt; its public copy is verified")
    _leaf(receipt, "show", "receipt show").add_argument("which", metavar="ID",
                                                       help="the ID of a Receipt")
    listing = _leaf(receipt, "list", "receipt list")
    listing.add_argument("--agent", metavar="ID_OR_NAME", help=which)
    listing.add_argument("--limit", type=_limit, default=20, metavar="N",
                         help="how many, 1 to 200 (default 20)")

    _, settings = _group(sub, "config")
    setting = _leaf(settings, "set", "config set")
    setting.add_argument("key", choices=["env"])
    setting.add_argument("value", metavar="VALUE", help="staging or production")
    _leaf(settings, "show", "config show")

    setup = _leaf(sub, "setup", "setup")
    setup.add_argument("--client", choices=list(commands.CLIENTS))
    setup.add_argument("--name", help="the agent's name")
    setup.add_argument("--with-credential", action="store_true",
                       help="also issue an agent credential")
    setup.add_argument("--apply", action="store_true",
                       help="run the client's command instead of printing it")
    _leaf(sub, "status", "status")
    _leaf(sub, "doctor", "doctor")
    _leaf(sub, "menu", "menu")
    return parser


def grouped(*, examples: bool) -> list[str]:
    """Every command by group, with its purpose (and, for --help, its example)."""
    lines: list[str] = []
    for group in (*GROUPS, "alias"):
        listed = [c for c in COMMANDS if c.group == group]
        lines.append(f"{GROUP_TITLES[group]}:")
        for c in listed:
            lines.append(f"  {c.words:<18} {c.purpose}")
            if examples and c.alias_of is None:
                lines.append(f"  {'':<18}   $ {c.example}")
        lines.append("")
    return lines


def top_help() -> str:
    return "\n".join([
        f"Bindable: {TAGLINE}", "",
        "Usage: bindable <command> [options]", "",
        *grouped(examples=True),
        "Options for every command:",
        "  --json             print one JSON object, for an agent or a script",
        "  --env ENV          staging or production, for one command",
        "  --api URL          a Bindable API address, for one command",
        "  --no-wait          do not wait for a person; exit 3, and run again later",
        "  --no-browser       show links without opening them",
        "  --timeout SECONDS  how long to wait for a person (default 900)",
        "  -h, --help         this help; bindable <command> --help for one command",
        "  --version          the version", "",
        "Env: production unless saved with bindable config set env, or BINDABLE_API_URL.",
        "Exit codes: 0 ok, 1 error, 3 action needed, 5 not signed in.",
    ]) + "\n"


def welcome(top: str) -> str:
    return "\n".join([top, TAGLINE, "", *grouped(examples=False),
                      "Run bindable --help for an example of each, or "
                      "bindable <command> --help."]) + "\n"


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    transport: httpx.BaseTransport | None = None,
    wait: Options | None = None,
    runner: Callable[..., Any] | None = None,
) -> int:
    given = list(sys.argv[1:] if argv is None else argv)
    out_stream = stdout or sys.stdout
    err_stream = stderr or sys.stderr
    try:
        args = build_parser().parse_args(given)
    except _ArgumentError as wrong:
        words = " ".join([w for w in given if not w.startswith("-")][:2])
        out = Output(as_json="--json" in given, command=words, api="",
                     out=out_stream, err=err_stream)
        return out.failed(Usage(f"{wrong.message}. Run: {wrong.prog} --help",
                                code="usage"))
    if args.help:
        top = "" if args.json else f"{banner(out_stream, stdin)}\n\n"
        out_stream.write(top + top_help())
        return errors.OK
    if args.words is None and args.group is None:
        if args.json:  # for an agent: every command, as data
            Output(as_json=True, command="", api="", out=out_stream, err=err_stream).done(
                {"version": __version__, "commands": [
                    {"command": f"bindable {c.words}", "group": c.group, "purpose": c.purpose,
                     "example": c.example,
                     "same_as": f"bindable {c.alias_of}" if c.alias_of else None}
                    for c in COMMANDS]})
            return errors.OK
        out_stream.write(welcome(banner(out_stream, stdin)))
        return errors.OK
    if args.words is None:  # a group without a verb, such as: bindable agent
        build_parser().parse_args([args.group, "--help"])
        return errors.OK  # pragma: no cover - argparse exits on --help

    try:
        target = config.target(api_flag=args.api, env_flag=args.env)
    except Stop as stop:
        return Output(as_json=args.json, command=args.words, api="", out=out_stream,
                      err=err_stream).failed(stop)
    out = Output(as_json=args.json, command=args.words, api=target.api, env=target.env,
                 out=out_stream, err=err_stream, stdin=stdin)
    store = Store(target.api)
    api = Api(target.api, session=store.get_secret("session"),
              api_key=os.environ.get("BINDABLE_API_KEY", "").strip() or None, transport=transport)
    options = wait or Options()
    options.wait = options.wait and not args.no_wait
    options.open_browser = options.open_browser and not args.no_browser
    options.timeout = args.timeout if wait is None else options.timeout
    ctx = commands.Context(out=out, api=api, store=store, wait=options, target=target)
    try:
        if args.words == "menu":
            return _menu(ctx, args, runner)
        if args.words in ("status", "setup") and not args.json:
            out.say(f"{banner(out.out, out.stdin)}\n")
        return _run(ctx, args, args.words, runner)
    except Stop as stop:
        return out.failed(stop)
    except KeyboardInterrupt:
        return out.failed(Stop("Stopped. Run the same command again to go on.",
                               code="interrupted"))
    except Exception as failed:  # a person never sees a traceback
        return out.failed(Stop(
            f"Something unexpected happened ({type(failed).__name__}). Nothing secret was "
            "printed. Run the command again; if it happens again, report it with the output "
            "of: bindable doctor", code="unexpected"))
    finally:
        api.close()


def _run(ctx: commands.Context, args: argparse.Namespace, words: str,
         runner: Callable[..., Any] | None) -> int:
    result = _dispatch(ctx, args, words, runner)
    ctx.out.done(result.result, result.lines, ok=result.exit_code == errors.OK)
    if words == "receipt list":
        picked = commands.pick_receipt(ctx, result)
        if picked:
            shown = commands.receipt_show(ctx, which=picked)
            ctx.out.done(shown.result, shown.lines)
    return result.exit_code


def _dispatch(ctx: commands.Context, args: argparse.Namespace, words: str,
              runner: Callable[..., Any] | None) -> commands.Result:
    if words == "auth login":
        return commands.login(ctx, again=args.again)
    if words == "auth status":
        return commands.auth_status(ctx)
    if words == "auth logout":
        return commands.logout(ctx)
    if words == "whoami":
        return commands.whoami(ctx)
    if words == "agent list":
        return commands.agent_list(ctx)
    if words == "agent create":
        given = args.name
        if not given and ctx.out.interactive:
            given = ctx.out.ask_text("Name for the agent")
        return commands.agent_register(ctx, name=given or "")
    if words == "agent show":
        return commands.agent_show(ctx, agent=args.agent)
    if words == "agent retire":
        return commands.agent_retire(ctx, agent=args.agent, yes=args.yes)
    if words == "agent credential":
        return commands.agent_credential(ctx, agent=args.agent, replace=args.replace)
    if words == "gate install":
        return commands.gate_install(ctx, agent=args.agent, gate=args.gate)
    if words == "gate connect":
        agent_id = commands.resolve_agent(ctx, args.agent)
        client = args.client or (_pick_client(ctx) if ctx.out.interactive else None)
        if not client:
            raise Usage("Choose a client: bindable gate connect --client "
                        f"{'|'.join(commands.CLIENTS)}", code="client_missing")
        return commands.gate_connect(ctx, agent=agent_id, client=client, apply=args.apply,
                                     runner=runner)
    if words == "gate status":
        return commands.gate_status(ctx, agent=args.agent)
    if words == "receipt verify":
        return commands.verify(ctx, file=args.file, receipt=args.receipt, stdin=ctx.out.stdin)
    if words == "receipt list":
        return commands.receipt_list(ctx, agent=args.agent, limit=args.limit)
    if words == "receipt show":
        return commands.receipt_show(ctx, which=args.which)
    if words == "config set":
        return commands.config_set(ctx, key=args.key, value=args.value)
    if words == "config show":
        return commands.config_show(ctx)
    if words == "status":
        return commands.status(ctx)
    if words == "doctor":
        return commands.doctor(ctx)
    if words == "setup":
        return commands.setup(ctx, name=args.name, client=args.client,
                              choose_client=lambda: _pick_client(ctx),
                              with_credential=args.with_credential, apply=args.apply,
                              runner=runner)
    raise Usage(f"Unknown command: bindable {words}. Run: bindable --help")


def _pick_client(ctx: commands.Context) -> str | None:
    keys = list(commands.CLIENTS)
    picked = choose("Which client runs this agent?", [commands.CLIENTS[k] for k in keys],
                    out=ctx.out.out)
    return keys[picked] if picked is not None else None


MENU = [
    ("Set up everything, step by step", "setup"),
    ("Sign in", "auth login"),
    ("List agents", "agent list"),
    ("Create an agent", "agent create"),
    ("Connect an AI client", "gate connect"),
    ("Verify a Receipt", "receipt verify"),
    ("Status", "status"),
    ("Check this machine", "doctor"),
    ("Sign out", "auth logout"),
    ("Quit", ""),
]


def _menu(ctx: commands.Context, args: argparse.Namespace,
          runner: Callable[..., Any] | None) -> int:
    if not ctx.out.interactive:
        raise Usage("The menu needs a terminal. Run: bindable --help", code="no_terminal")
    ctx.out.say(f"{banner(ctx.out.out, ctx.out.stdin)}\n")
    ctx.out.say(f"Bindable {__version__}")
    picked = choose("What would you like to do?", [label for label, _ in MENU], out=ctx.out.out)
    if picked is None or not MENU[picked][1]:
        return errors.OK
    words = MENU[picked][1]
    defaults = {"again": False, "name": None, "agent": None, "client": None, "gate": "hosted-mcp",
                "replace": False, "apply": False, "file": None, "receipt": None, "limit": 20,
                "with_credential": False}
    for key, value in defaults.items():
        setattr(args, key, value)
    if words == "receipt verify":
        given = ctx.out.ask_text("Receipt ID, or the path of a downloaded file")
        if os.path.exists(given) or given == "-":
            args.file = given
        else:
            args.receipt = given or None
    ctx.out.command = words
    return _run(ctx, args, words, runner)


if __name__ == "__main__":
    sys.exit(main())
