"""What this process has of the program: paths, clock, journal and the services of others."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentctl_core.kernel.store import JsonStore
from agentctl_core.kernel.types import Event

FLAGS = "triage.flags"


@dataclass
class Runtime:
    paths: Any
    clock: Any
    log: Any
    journal: Any  # () -> Journal
    services: Any = None
    points: Any = None

    @property
    def folder(self) -> Path:
        return self.paths.plugin_state_dir / "supervisor"

    def store(self, name: str) -> JsonStore:
        return JsonStore(self.folder / f"{name}.json", clock=self.clock)

    def event(self, name: str, data: dict[str, Any], scope: str | None) -> None:
        self.journal().append(Event(name, data, scope=scope, origin="plugin:supervisor"))

    def flags(self) -> dict[str, list[dict[str, Any]]] | None:
        """The flags of the triage plugin; None when it is missing or broken."""
        service = None if self.services is None else self.services.get(FLAGS, ">=1,<2")
        if service is None:
            return None
        try:
            found = service.flags()
            return {str(ref): list(flags) for ref, flags in found.items()}
        except Exception:
            self.log.exception("%s failed", FLAGS)
            return None


_current: list[Runtime] = []


def bind(found: Runtime) -> None:
    _current[:] = [found]


def attach(booted: Any) -> None:
    get().services = booted.services
    get().points = booted.points


def get() -> Runtime:
    if not _current:
        raise RuntimeError("the supervisor plugin is not loaded")
    return _current[0]
