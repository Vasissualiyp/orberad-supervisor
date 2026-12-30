"""Shared fixtures. Every value here is made up."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import pytest
from agentctl_core.agents import records
from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor, Agent

import homeguard  # noqa: F401 - before anything of the plugin: from here on no home is the real one
from actl_supervisor import control, feed, runtime, tools

pytest_plugins = ["agentctl_core.testing.isolation"]

TREE = Path(__file__).resolve().parent.parent
STAND_INS = TREE / "tests" / "plugins"
PERSON = Actor("cli", human=True)
NOW = 1_900_000_000.0


@pytest.fixture(autouse=True)
def _own_records(monkeypatch):
    """Core builds its records context once a process: each test builds it for its own home."""
    monkeypatch.setattr(records, "_current", None)


class Flags:
    def __init__(self) -> None:
        self.found: dict = {}
        self.broken = False

    def flags(self) -> dict:
        if self.broken:
            raise RuntimeError("broken")
        return self.found


class Services:
    def __init__(self, flags: Flags) -> None:
        self.triage: Flags | None = flags

    def get(self, name: str, spec: str = ""):
        return self.triage if name == "triage.flags" else None


@pytest.fixture
def clock():
    return FakeClock(NOW)


@pytest.fixture
def flags():
    return Flags()


@pytest.fixture
def rt(clock, flags):
    paths = Paths.from_env()
    paths.ensure()
    found = runtime.Runtime(
        paths, clock, logging.getLogger("test"), lambda: Journal(paths.journal_dir)
    )
    found.services = Services(flags)
    runtime.bind(found)
    return found


@pytest.fixture
def configure(rt):
    """Write the `[plugins.supervisor]` section, as the person would."""

    def write(**values) -> None:
        values = {"enabled": True, **values}
        lines = [f"{name} = {toml(value)}" for name, value in values.items()]
        rt.paths.config_d.mkdir(parents=True, exist_ok=True)
        file = rt.paths.config_d / "20-supervisor.toml"
        file.write_text("\n".join(["[plugins.supervisor]", *lines, ""]))

    return write


def toml(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(toml(v) for v in value) + "]"
    return repr(value) if isinstance(value, (int, float)) else f'"{value}"'


def agent(key: str = "claude-000000000001", **more) -> Agent:
    fields = {
        "key": key,
        "host": "box1",
        "kind": "claude",
        "state": "done",
        "state_since": iso(NOW - 120),
        "cwd": "/srv/demo/kite",
        "project": "kite",
        "origin": "user",
    }
    return Agent(**{**fields, **more})


def ref(rec: Agent) -> str:
    return f"{rec.host}/{rec.key}"


class World:
    """The fleet and the acts of core, held in memory."""

    def __init__(self, clock) -> None:
        self.clock = clock
        self.agents: dict[str, Agent] = {}
        self.starts: list = []
        self.sent: list = []
        self.killed: list = []
        self.refuse: Exception | None = None

    def add(self, key: str = "claude-000000000001", **more) -> Agent:
        rec = agent(key, **more)
        self.agents[ref(rec)] = rec
        return rec

    def start(self, spec):
        if self.refuse:
            raise self.refuse
        self.starts.append(spec)
        key = f"{spec.kind}-{len(self.starts):012x}"
        return self.add(
            key,
            kind=spec.kind,
            state="working",
            name="marmot",
            origin=spec.origin,
            tools=spec.tools,
            x=spec.x,
        )

    def get(self, text, **kw):
        found = self.agents.get(text) or next(
            (a for a in self.agents.values() if a.name == text), None
        )
        if found is None:
            raise NotFound(f"no agent {text!r}")
        return found

    def send(self, to, text, *, actor, expect_since=None, **kw):
        if self.refuse:
            raise self.refuse
        assert not kw.get("force")
        self.sent.append((to, text, actor, expect_since))
        rec = replace(self.get(to), state="working", state_since=iso(self.clock.now()))
        self.agents[to] = rec
        return rec

    def kill(self, to, *, actor, **kw):
        self.killed.append((to, actor))
        self.agents[to] = replace(self.get(to), state="dead")
        return self.agents[to]

    def records(self, **kw):
        return list(self.agents.values())


@pytest.fixture
def world(monkeypatch, clock):
    made = World(clock)
    for name, function in (
        ("start", made.start),
        ("get", made.get),
        ("resolve", made.get),
        ("send", made.send),
        ("kill", made.kill),
    ):
        monkeypatch.setattr(control.route, name, function)
    monkeypatch.setattr(control.agents, "list_agents", made.records)
    monkeypatch.setattr(control.fleet, "records", made.records)
    monkeypatch.setattr(feed.fleet, "records", made.records)
    return made


@pytest.fixture
def supervisor(world, configure, rt):
    """A supervisor that was started, with replies allowed."""
    configure(reply=True)
    control.start(PERSON)
    return world.get("box1/claude-000000000001")


class Caller:
    def __init__(self, rec: Agent | None) -> None:
        self.ref = None if rec is None else ref(rec)
        self.record = rec
        self.actor = Actor("mcp", human=False, agent=self.ref or "unknown")
        self.cancelled = None


def call(name: str, args: dict, caller: Caller) -> dict:
    tool = next(t for t in tools.tools() if t.name == name)
    return tool.handler(args, caller)
