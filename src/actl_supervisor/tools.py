"""The fleet tools of the supervisor. Only it may use them. Heavy imports wait for a call."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import McpTool
from agentctl_core.kernel.errors import Refused

ONLY = "only the supervisor agent may use this tool"
SWITCHED_OFF = "the owner switched the supervisor off"
ANSWERED = "already answered this turn"
NOTE_MARK = "supervisor: "
NOTE_MAX = 200
FRESH_S = 5.0  # how old what is known of another machine may be when a reply is decided


def _only_supervisor(caller: Any) -> None:
    from actl_supervisor import callers, control

    ref = control.supervisor_ref()
    if caller.ref is None or ref is None or caller.ref != ref:
        raise Refused("not_yours", ONLY)
    if caller.record is None or caller.record.state == "dead":
        raise Refused("not_yours", ONLY)
    if callers.agent_above() not in (None, ref):  # another agent that goes by its name
        raise Refused("not_yours", ONLY)


def _acting(caller: Any) -> Any:
    """The settings as they are now, for a tool that does something."""
    from actl_supervisor import settings

    _only_supervisor(caller)
    s = settings.in_force()
    if not s.enabled:
        raise Refused("bad_request", SWITCHED_OFF)
    return s


def feed_tool(args: dict, caller: Any) -> dict:
    from actl_supervisor import feed

    _only_supervisor(caller)
    wait = args.get("timeout_s", 45)
    return feed.read(timeout_s=wait, take=True, me=caller.ref, cancelled=caller.cancelled)


def reply_tool(args: dict, caller: Any) -> dict:
    from agentctl_core.agents import stamp
    from agentctl_core.hosts import route
    from agentctl_core.model import ids

    from actl_supervisor import checks, ledger, runtime

    s = _acting(caller)
    target = route.resolve(args["ref"], max_age=FRESH_S)
    ref, since = ids.ref(target.host, target.key), args["expect_since"]
    if ledger.done("replies", ref, since):
        raise Refused("busy", ANSWERED)
    code, why = checks.why_not(
        target, supervisor_ref=caller.ref, reply_on=s.reply, projects=s.reply_projects
    )
    if code:
        raise Refused(code, why)
    if target.state_since != since:
        raise Refused("stale", "the agent has moved on since the feed said so")
    text, problem = checks.message(args["text"])
    if problem:
        raise Refused("bad_request", problem)
    stamped = stamp.stamp(caller.ref, caller.record, text)
    rt = runtime.get()
    with ledger.lock():
        if ledger.done("replies", ref, since):
            raise Refused("busy", ANSWERED)
        ledger.admit("replies", s.replies_per_hour, rt.clock.now())
        entry = ledger.add("replies", rt.clock.now(), ref=ref, since=since)
    try:
        after = route.send(ref, stamped, actor=caller.actor, expect_since=since)
    except Refused as refused:
        if refused.code != "host_down":  # it was not sent; a machine that timed out may have
            ledger.remove("replies", entry["id"])
        raise
    rt.event("supervisor.replied", {"ref": ref}, ref)
    return {"ref": ref, "state": after.state}


def escalate_tool(args: dict, caller: Any) -> dict:
    from agentctl_core.hosts import route
    from agentctl_core.model import ids

    from actl_supervisor import ledger, runtime, safetext

    s = _acting(caller)
    target = route.resolve(args["ref"])
    ref, since = ids.ref(target.host, target.key), target.state_since
    text = safetext.one_line(args["text"], NOTE_MAX)
    if not text:
        raise Refused("bad_request", "say in one line what the owner is asked")
    label = safetext.one_line(target.name, 60) or ids.sid(target.host, target.key)
    rt = runtime.get()
    with ledger.lock():
        if ledger.done("escalations", ref, since):
            return {"escalated": False, "why": "already escalated this turn"}
        ledger.admit("escalations", s.escalations_per_hour, rt.clock.now())
        entry = ledger.add(
            "escalations", rt.clock.now(), ref=ref, since=since, name=label, text=text
        )
    note = {
        "kind": "supervisor.asks",
        "title": f"{label} needs you (supervisor)",
        "text": NOTE_MARK + text,
        "ref": ref,
    }
    try:
        rt.event("notify.request", note, ref)
    except Exception:  # it was not raised: it may be tried again
        with ledger.lock():
            ledger.remove("escalations", entry["id"])
        raise
    rt.event("supervisor.escalated", {"ref": ref, "id": entry["id"]}, ref)
    return {"escalated": True, "id": entry["id"]}


def project_tool(args: dict, caller: Any) -> dict:
    from agentctl_core.hosts import inventory, route

    from actl_supervisor import checks, project

    s = _acting(caller)
    target = route.resolve(args["ref"])
    if not checks.project_allowed(target.project, s.reply_projects):
        raise Refused("bad_request", checks.OTHER_PROJECT)
    return project.read(target, args["file"], inventory.own())


def _object(required: tuple[str, ...], **properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
    }


def tools() -> list[McpTool]:
    ref = {"type": "string", "maxLength": 200}
    since = {"type": "string", "maxLength": 64}
    files = {"type": "string", "enum": ["README.md", "CLAUDE.md", "AGENTS.md"]}
    return [
        McpTool(
            "supervisor_feed",
            _object((), timeout_s={"type": "integer", "minimum": 1, "maximum": 50}),
            feed_tool,
            "read",
            "Supervisor only: wait until agents change state or get triage flags; returns the"
            " changes and the policy.",
        ),
        McpTool(
            "supervisor_reply",
            _object(
                ("ref", "expect_since", "text"),
                ref=ref,
                expect_since=since,
                text={"type": "string", "minLength": 1, "maxLength": 2000},
            ),
            reply_tool,
            "send",
            "Supervisor only: answer an agent's clarification as the owner's policy says. Never"
            " for permission prompts.",
        ),
        McpTool(
            "supervisor_escalate",
            _object(
                ("ref", "text"),
                ref=ref,
                text={"type": "string", "minLength": 1, "maxLength": NOTE_MAX},
            ),
            escalate_tool,
            "read",
            "Supervisor only: bring an agent's question to the owner, in one line.",
        ),
        McpTool(
            "supervisor_project",
            _object(("ref", "file"), ref=ref, file=files),
            project_tool,
            "read",
            "Supervisor only: README.md, CLAUDE.md or AGENTS.md of an agent's project.",
        ),
    ]
