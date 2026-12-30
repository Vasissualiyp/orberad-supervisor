"""Which agent of this machine a process runs under. A name in the environment is only a claim;
the process that an agent's pane runs is known from core's record of it.

It stops an agent that names itself after the supervisor, or drops its name, in its own shell. One
that lets another program start the process is not seen: the caps are for that."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from agentctl_core.agents import records
from agentctl_core.model import ids
from agentctl_core.model.types import Agent

DEPTH = 64


def ancestors(pid: int, proc: Path) -> list[int]:
    """`pid` and the processes above it; empty where there is no /proc."""
    found: list[int] = []
    while pid > 1 and len(found) < DEPTH:
        try:
            stat = (proc / str(pid) / "stat").read_text(errors="replace")
            found.append(pid)
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return found


def agent_above(
    known: Iterable[Agent] | None = None, pid: int | None = None, *, proc: Path = Path("/proc")
) -> str | None:
    """The ref of the living agent whose pane this process runs in, or None."""
    known = records.context().store.all() if known is None else known
    panes = {
        rec.pid: ids.ref(rec.host, rec.key)
        for rec in known
        if rec.pid and rec.state != "dead" and rec.kind != "tmux" and rec.origin != "discovered"
    }
    if not panes:
        return None
    above = ancestors(os.getpid() if pid is None else pid, proc)
    return next((panes[p] for p in above if p in panes), None)
