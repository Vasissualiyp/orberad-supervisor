"""The `[plugins.supervisor]` settings. All of them are of the config files alone, and are read
again from those files before every act: the web page cannot change them."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from agentctl_core.kernel import config
from agentctl_core.kernel.errors import ConfigError

from actl_supervisor import runtime

PATTERNS = {
    "kind": re.compile(r"([a-z][a-z0-9_]{0,15})?"),
    "host": re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]{0,63})?"),
    "model": re.compile(r"(?!-)[^\x00-\x1f]{0,100}"),
}
BOUNDS = {
    "replies_per_hour": (0, 200),
    "escalations_per_hour": (0, 100),
    "starts_per_hour": (0, 20),
}
POLICY_MAX = 20_000


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    reply: bool = False
    kind: str = ""
    model: str = ""
    host: str = ""
    policy_file: str = ""
    reply_projects: list[str] | None = field(default_factory=list)  # None: no project is allowed
    replies_per_hour: int = 20
    escalations_per_hour: int = 10
    starts_per_hour: int = 3


def clean_value(name: str, value: Any) -> Any:
    """A wrong value never allows more than the default does: a switch is off, a cap is nothing,
    an unreadable list of projects holds none. A number out of range is cut to the range."""
    default = getattr(Settings(), name)
    if name in BOUNDS:
        if not isinstance(value, int) or isinstance(value, bool):
            return 0
        low, high = BOUNDS[name]
        return min(max(value, low), high)
    if name == "reply_projects":
        good = isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)
        return list(value) if good else None
    if isinstance(default, bool):
        return value if isinstance(value, bool) else False
    if not isinstance(value, str):
        return default
    if name in PATTERNS and not PATTERNS[name].fullmatch(value):
        return default
    return value


def read(view: Mapping[str, Any]) -> Settings:
    return Settings(**{n: clean_value(n, view[n]) for n in _NAMES if n in view})


def in_force() -> Settings:
    """The settings as the config files say now. Files that cannot be read turn everything off."""
    try:
        return read(config.load(runtime.get().paths).section("plugins.supervisor"))
    except (ConfigError, TypeError, ValueError) as error:
        runtime.get().log.warning("the supervisor is off: the config cannot be read: %s", error)
        return Settings(replies_per_hour=0, escalations_per_hour=0, starts_per_hour=0)


def policy_path(s: Settings, env: Mapping[str, str] | None = None) -> Path | None:
    """The policy file; None when it is under `~` and there is no HOME."""
    env = os.environ if env is None else env
    base = runtime.get().paths.config_dir
    given = s.policy_file
    if not given:
        return base / "supervisor" / "policy.md"
    if given == "~" or given.startswith("~/"):
        home = env.get("HOME", "")
        return Path(home) / given[2:] if os.path.isabs(home) else None
    return base / given  # an absolute path replaces the base


def home_dir() -> Path:
    return runtime.get().folder / "home"


def default_kind() -> str:
    found = config.load(runtime.get().paths).get("agents.default_kind", "claude")
    return found or "claude"


_NAMES = tuple(f.name for f in fields(Settings))
_TITLES = {
    "enabled": "Let the supervisor be started and act",
    "reply": "Let it answer agents (else it only asks you)",
    "kind": "Harness of the supervisor (empty: the default one)",
    "model": "Model (empty: the harness's default)",
    "host": "Machine it runs on (empty: this one)",
    "policy_file": "Policy file (empty: supervisor/policy.md beside config.toml)",
    "reply_projects": "Projects it may answer (globs; empty: all)",
    "replies_per_hour": "Answers in an hour, at most",
    "escalations_per_hour": "Questions to you in an hour, at most",
    "starts_per_hour": "Starts in an hour, at most",
}


def _rule(name: str, title: str) -> dict[str, Any]:
    default = getattr(Settings(), name)
    rule: dict[str, Any] = {"title": title, "default": default, "x-file-only": True}
    if name == "reply_projects":
        return rule | {"type": "array", "items": {"type": "string"}}
    if name in BOUNDS:
        low, high = BOUNDS[name]
        return rule | {"type": "integer", "minimum": low, "maximum": high}
    return rule | {"type": "boolean" if isinstance(default, bool) else "string"}


SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {name: _rule(name, title) for name, title in _TITLES.items()},
}
