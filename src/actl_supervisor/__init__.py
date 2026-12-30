"""The Supervisor plugin of agentctl-core: one agent that watches the others and answers their
questions as the owner's written policy allows."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import CliCommand, NodeOp, NotifyKind, SettingsSchema
from agentctl_core.kernel.lazy import lazy

__version__ = "0.1.0"


class _Contributor:
    id = "supervisor"
    owner = "supervisor"
    requires = ("triage",)
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        from actl_supervisor import runtime, settings, tools

        runtime.bind(runtime.Runtime(api.paths, api.clock, api.log, api.journal))
        api.on_ready(runtime.attach)
        command = CliCommand(
            "supervisor",
            "start, stop and watch the supervising agent",
            "actl_supervisor.cli:Command",
            inside_agent="allow",
        )
        api.points.contribute("core.cli", command)
        for tool in tools.tools():
            api.points.contribute("core.mcp_tools", tool)
        for op in ("start", "stop", "status"):
            target = lazy(f"actl_supervisor.control:node_{op}")
            api.points.contribute("core.node_ops", NodeOp(f"supervisor.{op}", target))
        kind = NotifyKind("supervisor.asks", "Supervisor asks you", default=True)
        api.points.contribute("core.notify_kinds", kind)
        schema = SettingsSchema("supervisor", "server", settings.SCHEMA)
        api.points.contribute("core.settings", schema)


contributor = _Contributor()
