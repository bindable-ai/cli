"""Which Bindable the tool talks to: the environment, and where it is saved.

``bindable config set env staging|production`` saves the choice in the user
config folder (``$XDG_CONFIG_HOME/bindable/config.json``, else
``~/.config/bindable/config.json``; ``BINDABLE_CONFIG_DIR`` moves it). The
default is production. The order, first wins:

1. ``--api URL``, for one command;
2. ``--env NAME``, for one command;
3. the ``BINDABLE_API_URL`` environment variable;
4. the saved environment;
5. production.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import Usage

ENVS = {
    "production": "https://api.bindable-ai.com",
    "staging": "https://staging-api.bindable-ai.com",
}
DEFAULT_ENV = "production"


def folder() -> Path:
    given = os.environ.get("BINDABLE_CONFIG_DIR")
    if given:
        return Path(given)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "bindable"


def file() -> Path:
    return folder() / "config.json"


def read() -> dict[str, Any]:
    try:
        data = json.loads(file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write(data: dict[str, Any]) -> None:
    path = file()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def check_env(name: str) -> str:
    wanted = name.strip().lower()
    if wanted not in ENVS:
        raise Usage(f"Unknown environment {name!r}. Run: bindable config set env "
                    f"{'|'.join(ENVS)}", code="env_unknown")
    return wanted


@dataclass(frozen=True)
class Target:
    env: str  # production, staging, or custom
    api: str
    source: str  # what chose it: --api, --env, BINDABLE_API_URL, config, default


def env_of(url: str) -> str:
    for name, known in ENVS.items():
        if url.rstrip("/") == known:
            return name
    return "custom"


def target(*, api_flag: str | None, env_flag: str | None) -> Target:
    if api_flag and env_flag:
        raise Usage("Give --api or --env, not both. Run: bindable --help", code="api_and_env")
    if api_flag:
        url = api_flag.rstrip("/")
        return Target(env_of(url), url, "--api")
    if env_flag:
        name = check_env(env_flag)
        return Target(name, ENVS[name], "--env")
    from_environment = os.environ.get("BINDABLE_API_URL", "").strip().rstrip("/")
    if from_environment:
        return Target(env_of(from_environment), from_environment, "BINDABLE_API_URL")
    saved = read().get("env")
    if isinstance(saved, str) and saved in ENVS:
        return Target(saved, ENVS[saved], "config")
    return Target(DEFAULT_ENV, ENVS[DEFAULT_ENV], "default")
