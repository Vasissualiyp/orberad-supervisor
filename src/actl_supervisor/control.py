"""Start, stop and look at the supervisor, on this machine or through the node of another.

Who the supervisor is, is what this plugin's own store says, written by `start` after core
returned the new agent. Nothing a record says about itself counts."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Any

from agentctl_core import agents
from agentctl_core.agents import rails
from agentctl_core.harness import registry
from agentctl_core.hosts import fleet, inventory, node, protocol, route
from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import ActlError, NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, StartSpec

from actl_supervisor import callers, home, ledger, runtime, safetext, settings

SESSION = "actl-supervisor"
NODE_TIMEOUT_S = 60
OFF = "the supervisor is off: set enabled = true under [plugins.supervisor] in config.toml"
NO_FLAGS = (
    "the triage plugin's service is not available: install and enable the triage plugin,"
    " then try again"
)
PERSON_ONLY = "only a person starts the supervisor"


def _state() -> dict[str, Any]:
    found = runtime.get().store("state").read()
    if "token" in found:
        found = _finish_start()
    return found if isinstance(found.get("ref"), str) else {}


def _finish_start() -> dict[str, Any]:
    """The state after a start that was cut off before it stored the agent. That agent carries
    the token stored before the start; nothing else about a record says that it is ours."""
    rt = runtime.get()
    store = rt.store("state")
    with store.lock():  # a start that is under way holds it until it is done
        state = store.read()
        token = state.get("token")
        if token is None:
            return state
        found = [r for r in agents.list_agents(include_dead=False) if _carries(r, token)]
        if not found:
            return store.write({})
        ref = _store_started(found[0], state["kind"], state["model"])
        state = store.read()
    rt.event("supervisor.started", {"ref": ref}, ref)
    return state


def _carries(rec: Agent, token: Any) -> bool:
    mark = rec.x.get("supervisor")
    return (
        isinstance(token, str)
        and isinstance(mark, dict)
        and mark.get("token") == token
        and rec.tools == "read"
        and not rec.parent
    )


def _store_started(rec: Agent, kind: str, model: str) -> str:
    rt = runtime.get()
    ref = ids.ref(rec.host, rec.key)
    state = {"ref": ref, "host": rec.host, "key": rec.key, "kind": kind, "model": model}
    rt.store("state").write({**state, "started_at": iso(clock=rt.clock), "remote": False})
    rt.store("cursor").write({})  # a new supervisor has seen nothing
    return ref


def supervisor_ref(*, wait: bool = True) -> str | None:
    """The ref of the supervisor of this machine, also of a dead one. A start that is under way
    is waited for; without `wait` there is none until it is done (for a caller that holds the
    lock of the cursor, which the start needs)."""
    found = _state() if wait else runtime.get().store("state").read()
    return None if found.get("remote") else found.get("ref")


def _lookup(ref: str) -> Agent | None:
    try:
        return route.get(ref)
    except NotFound:
        return None


def running() -> Agent | None:
    ref = supervisor_ref()
    rec = None if ref is None else _lookup(ref)
    return None if rec is None or rec.state == "dead" else rec


def _elsewhere(host: str) -> str | None:
    return host if host and host != inventory.own() else None


def _call(host: str, op: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return node.call(host, f"supervisor.{op}", payload, timeout=NODE_TIMEOUT_S)
    except Refused as refused:
        if refused.code == "unsupported" and "no node op" in str(refused):
            text = f"the supervisor plugin is not installed on {host}"
            raise Refused("unsupported", text) from None
        raise


def _person(actor: Actor, text: str) -> None:
    if actor.agent or callers.agent_above():  # also one that dropped its name
        raise Refused("inside_agent", text)


def start(actor: Actor, *, kind: str | None = None, model: str | None = None) -> dict[str, Any]:
    """On the machine of the setting `host`, else here."""
    _person(actor, PERSON_ONLY)
    s = settings.in_force()
    state = _state()
    host = state.get("host") if state.get("remote") else _elsewhere(s.host)
    if not host or (state and not state.get("remote") and running()):
        return start_here(actor, kind=kind, model=model)
    if state.get("remote") and host != (_elsewhere(s.host) or inventory.own()):
        # the setting has changed: look where it was, not to have two
        found = _remote_status(host)
        if not found["running"]:
            runtime.get().store("state").write({})
            return start(actor, kind=kind, model=model)
    if not s.enabled:
        raise Refused("bad_request", OFF)
    payload = {"kind": kind or s.kind, "model": s.model if model is None else model}
    found = _call(host, "start", {**payload, "actor": protocol.actor_to(actor)})
    out = _clean_start(found, host)
    runtime.get().store("state").write({"ref": out["ref"], "host": host, "remote": True})
    return out


def start_here(
    actor: Actor, *, kind: str | None = None, model: str | None = None
) -> dict[str, Any]:
    _person(actor, PERSON_ONLY)
    rt = runtime.get()
    s = settings.in_force()
    if not s.enabled:
        raise Refused("bad_request", OFF)
    if rt.flags() is None:
        raise Refused("unsupported", NO_FLAGS)
    kind = kind or s.kind or settings.default_kind()
    model = s.model if model is None else model
    policy = settings.policy_path(s)
    if policy is None:
        raise Refused("bad_request", "policy_file starts with ~ and HOME is not set")
    store = rt.store("state")
    with store.lock():
        if found := running():
            return _already(found, policy)
        with ledger.lock():
            ledger.admit("starts", s.starts_per_hour, rt.clock.now())
            entry = ledger.add("starts", rt.clock.now())
        folder, written = settings.home_dir(), False
        try:
            home.prepare(folder, _fleet_tools())
            written = home.write_policy(policy)
            token = secrets.token_hex(16)
            store.write({"token": token, "kind": kind, "model": model})
            rec = route.start(_spec(kind, model, folder, actor, token))
        except ActlError as refused:  # core leaves nothing of a start that failed
            store.write({})
            ledger.remove("starts", entry["id"])
            if written:  # as if nothing had happened
                policy.unlink(missing_ok=True)
            if "reading tools only" not in str(refused):
                raise
            text = f"{refused}. The supervisor only starts with reading tools: set another kind"
            raise Refused(refused.code, f"{text} under [plugins.supervisor]") from None
        ref = _store_started(rec, kind, model)
    rt.event("supervisor.started", {"ref": ref}, ref)
    return {
        "started": True,
        "ref": ref,
        "name": rec.name or "",
        "host": rec.host,
        "kind": kind,
        "model": model,
        "policy_file": str(policy),
        "starter_written": written,
        "enforced_tools": True,
    }


def _spec(kind: str, model: str, folder: Path, actor: Actor, token: str) -> StartSpec:
    registry.get(kind)  # an unknown kind is named before anything else is said
    return StartSpec(
        kind=kind,
        cwd=str(folder),
        actor=actor,
        prompt=home.FIRST_PROMPT,
        model=model or None,
        tmux_session=SESSION,
        origin="supervisor",
        refs={"supervisor": "1"},
        x={"supervisor": {"token": token}},
        tools="read",
    )


def _already(rec: Agent, policy: Path) -> dict[str, Any]:
    state = _state()
    return {
        "started": False,
        "ref": ids.ref(rec.host, rec.key),
        "name": rec.name or "",
        "host": rec.host,
        "kind": rec.kind,
        "model": state.get("model", ""),
        "policy_file": str(policy),
        "starter_written": False,
        "enforced_tools": True,
    }


def _fleet_tools() -> set[str]:
    """The name of every tool of core's MCP server, ours and the other plugins' included."""
    from agentctl_core.mcp import tools as core_tools

    found = {tool.name for tool in core_tools.CORE}
    points = runtime.get().points
    if points is not None:
        found.update(tool.name for tool in points.items("core.mcp_tools"))
    return found


def stop(actor: Actor) -> dict[str, Any]:
    _person(actor, "only a person stops the supervisor")
    state = _state()
    host = state.get("host") if state.get("remote") else None
    if not state:
        host = _elsewhere(settings.in_force().host)
    if host:
        found = _call(host, "stop", {"actor": protocol.actor_to(actor)})
        runtime.get().store("state").write({})
        return {"stopped": found.get("stopped") is True, "ref": _ref_on(found.get("ref"), host)}
    return stop_here(actor)


def stop_here(actor: Actor) -> dict[str, Any]:
    _person(actor, "only a person stops the supervisor")
    store = runtime.get().store("state")
    with store.lock():
        ref = supervisor_ref()
        if ref is None:
            return {"stopped": False, "ref": None}
        rec = _lookup(ref)
        stopped = rec is not None and rec.state != "dead"
        if stopped:
            route.kill(ref, actor=actor)
        store.write({})
    if stopped:
        runtime.get().event("supervisor.stopped", {"ref": ref}, ref)
    return {"stopped": stopped, "ref": ref}


def status() -> dict[str, Any]:
    state = _state()
    host = state.get("host") if state.get("remote") else None
    if not state:
        host = _elsewhere(settings.in_force().host)
    return _remote_status(host) if host else status_here()


def status_here() -> dict[str, Any]:
    rt = runtime.get()
    s = settings.in_force()
    state = _state() if supervisor_ref() else {}
    ref = state.get("ref")
    rec = None if ref is None else _lookup(ref)
    now = rt.clock.now()
    policy = settings.policy_path(s)
    escalations = _escalations()
    return {
        "enabled": s.enabled,
        "reply": s.reply,
        "running": rec is not None and rec.state != "dead",
        "ref": None if rec is None else ref,
        "name": (rec.name or "") if rec else "",
        "host": rec.host if rec else inventory.own(),
        "state": rec.state if rec else "",
        "for_s": max(0, int(now - parse(rec.state_since))) if rec else 0,
        "kind": rec.kind if rec else (s.kind or settings.default_kind()),
        "model": state.get("model", s.model),
        "policy_file": "" if policy is None else str(policy),
        "policy_mtime": _mtime(policy),
        "replies_last_hour": ledger.count("replies", now),
        "replies_per_hour": s.replies_per_hour,
        "open_escalations": sum(e["open"] for e in escalations),
        "escalations": escalations[:10],
    }


def _mtime(path: Path | None) -> float | None:
    try:
        return None if path is None else os.stat(path).st_mtime
    except OSError:
        return None


def _escalations() -> list[dict[str, Any]]:
    found = ledger.recent_escalations(500)
    if not found:
        return []
    since = {ids.ref(r.host, r.key): r.state_since for r in fleet.records()}
    return [
        {
            "id": e.get("id", ""),
            "at": e["at"],
            "ref": e["ref"],
            "name": str(e.get("name", "")),
            "text": str(e.get("text", "")),
            "open": since.get(e["ref"]) == e.get("since"),
        }
        for e in found
    ]


# What another machine answers is cut to known fields and types.


def _ref_on(value: Any, host: str) -> str | None:
    """A ref of the machine that was asked, else None."""
    if not isinstance(value, str):
        return None
    _, key = ids.parse_ref(value)
    return ids.ref(host, key) if ids.valid_key(key) else None


def _count(value: Any) -> int:
    return value if type(value) is int and 0 <= value < 10**9 else 0


def _time(value: Any, now: float) -> float | None:
    """A time in the past: one in the future is cut to now."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return min(value, now) if 0 <= value < 10**11 else None


def _clean_start(found: dict[str, Any], host: str) -> dict[str, Any]:
    ref = _ref_on(found.get("ref"), host)
    if ref is None:
        raise Refused("unsupported", f"{host} did not say which agent it started")
    return {
        "started": found.get("started") is True,
        "ref": ref,
        "name": safetext.clean(found.get("name"), 60),
        "host": host,
        "kind": safetext.clean(found.get("kind"), 16),
        "model": safetext.clean(found.get("model"), 100),
        "policy_file": safetext.clean(found.get("policy_file"), 400),
        "starter_written": found.get("starter_written") is True,
        "enforced_tools": found.get("enforced_tools") is True,
    }


def _remote_status(host: str) -> dict[str, Any]:
    found = _call(host, "status", {})
    now = runtime.get().clock.now()
    rows = found.get("escalations")
    escalations = [
        {
            "id": safetext.clean(e.get("id"), 20),
            "at": _time(e.get("at"), now) or now,
            "ref": safetext.clean(e.get("ref"), 120),
            "name": safetext.clean(e.get("name"), 60),
            "text": safetext.clean(e.get("text"), 200),
            "open": e.get("open") is True,
        }
        for e in (rows if isinstance(rows, list) else [])[:10]
        if isinstance(e, dict)
    ]
    return {
        "enabled": found.get("enabled") is True,
        "reply": found.get("reply") is True,
        "running": found.get("running") is True,
        "ref": _ref_on(found.get("ref"), host),
        "name": safetext.clean(found.get("name"), 60),
        "host": host,
        "state": safetext.clean(found.get("state"), 20),
        "for_s": _count(found.get("for_s")),
        "kind": safetext.clean(found.get("kind"), 16),
        "model": safetext.clean(found.get("model"), 100),
        "policy_file": safetext.clean(found.get("policy_file"), 400),
        "policy_mtime": _time(found.get("policy_mtime"), now),
        "replies_last_hour": _count(found.get("replies_last_hour")),
        "replies_per_hour": _count(found.get("replies_per_hour")),
        "open_escalations": _count(found.get("open_escalations")),
        "escalations": escalations,
    }


def node_start(payload: dict[str, Any]) -> dict[str, Any]:
    actor = protocol.actor_from(payload)
    if not rails.person(actor):
        raise Refused("human_only", PERSON_ONLY)
    kind, model = payload.get("kind"), payload.get("model")
    kind = settings.clean_value("kind", kind) if isinstance(kind, str) else ""
    model = settings.clean_value("model", model) if isinstance(model, str) else ""
    return start_here(actor, kind=kind or None, model=model or None)


def node_stop(payload: dict[str, Any]) -> dict[str, Any]:
    actor = protocol.actor_from(payload)
    if not rails.person(actor):
        raise Refused("human_only", "only a person stops the supervisor")
    return stop_here(actor)


def node_status(payload: dict[str, Any]) -> dict[str, Any]:
    return status_here()
