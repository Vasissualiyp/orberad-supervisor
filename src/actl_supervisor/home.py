"""The agent's own directory: its instructions, its Claude settings, and the starter policy."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path

from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import ensure_dir

from actl_supervisor.instructions import (
    FIRST_PROMPT,
    INSTRUCTIONS,
    POLICY_STARTER,
    claude_settings,
)

__all__ = ["FIRST_PROMPT", "prepare", "write_policy"]


def _write(path: Path, text: str) -> None:
    """Replace the file, never writing through a link that is there."""
    part = path.with_name(f".{path.name}.part")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    fd = os.open(part, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(part, path)


def prepare(folder: Path, fleet_tools: Iterable[str]) -> None:
    """Written at every start."""
    ensure_dir(folder / ".claude")
    for name in ("CLAUDE.md", "AGENTS.md"):
        _write(folder / name, INSTRUCTIONS)
    text = json.dumps(claude_settings(fleet_tools), indent=2) + "\n"
    _write(folder / ".claude" / "settings.json", text)


def write_policy(path: Path) -> bool:
    """The starter policy where there is no file; the owner's is never touched."""
    try:
        ensure_dir(path.parent)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
    except OSError as error:
        text = f"the policy file {path} cannot be written: {error.strerror}"
        raise Refused("bad_request", text) from None
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(POLICY_STARTER)
    return True
