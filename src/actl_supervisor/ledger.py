"""What the supervisor did: the answers, the questions to the owner, the starts. The caps are
counted here over all callers: "may I?" and the count under one lock, before the act."""

from __future__ import annotations

import math
import secrets
from collections.abc import Mapping
from contextlib import AbstractContextManager
from typing import Any

from agentctl_core.kernel.errors import RateLimited

from actl_supervisor import runtime

WINDOW_S = 3600.0
KEEP_S = 7 * 86400.0
MOST = 500
KINDS = ("replies", "escalations", "starts")


def lock() -> AbstractContextManager[None]:
    return runtime.get().store("ledger").lock()


def _number(value: Any) -> bool:
    """A time: finite, not negative and not huge."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e11


def entries(kind: str) -> list[dict[str, Any]]:
    found = runtime.get().store("ledger").read().get(kind)
    found = found if isinstance(found, list) else []
    return [e for e in found if isinstance(e, Mapping) and _number(e.get("at"))]


def _recent(kind: str, now: float) -> list[float]:
    return sorted(e["at"] for e in entries(kind) if abs(now - e["at"]) < WINDOW_S)


def count(kind: str, now: float) -> int:
    return len(_recent(kind, now))


def admit(kind: str, cap: int, now: float) -> None:
    """RateLimited when `cap` were counted in the last hour. Call with `lock` held."""
    found = _recent(kind, now)
    if len(found) >= cap:
        wait = found[len(found) - cap] + WINDOW_S - now if cap else WINDOW_S
        raise RateLimited(max(1, math.ceil(wait)))


def add(kind: str, now: float, **more: Any) -> dict[str, Any]:
    entry = {"id": f"{kind[0]}-{secrets.token_hex(4)}", "at": now, **more}

    def change(data: dict) -> dict:
        kept = [e for e in entries(kind) if now - e["at"] < KEEP_S]
        return {**data, kind: [*kept, entry][-MOST:]}

    runtime.get().store("ledger").update(change)
    return entry


def remove(kind: str, ident: str) -> None:
    """Take back what was counted for an act that certainly did not happen."""

    def change(data: dict) -> dict:
        return {**data, kind: [e for e in entries(kind) if e.get("id") != ident]}

    runtime.get().store("ledger").update(change)


def done(kind: str, ref: str, since: str) -> bool:
    """Whether this turn of the agent (`ref` in its state since `since`) has one already."""
    return any(e.get("ref") == ref and e.get("since") == since for e in entries(kind))


def recent_escalations(limit: int = 10) -> list[dict[str, Any]]:
    found = [e for e in entries("escalations") if isinstance(e.get("ref"), str)]
    return sorted(found, key=lambda e: e["at"], reverse=True)[:limit]
