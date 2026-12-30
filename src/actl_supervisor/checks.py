"""Whether the supervisor may answer an agent, and with what text. Pure."""

from __future__ import annotations

import re
from collections.abc import Sequence
from fnmatch import fnmatchcase

from agentctl_core.model.types import Agent

from actl_supervisor import safetext

DIALOG_KINDS = ("claude", "screen", "form")
REPLY_STATES = ("done", "idle", "waiting_input")
TEXT_MAX = 2000
OTHER_PROJECT = "project not allowed"
FORBIDDEN: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bgit\s+push\b",
        r"\bpush\b.{0,40}\b(origin|remote|upstream|main|master)\b",
        r"--force\b",
        r"\bforce[- ]push\b",
        r"\bactl\s+(kill|delete|answer)\b",
        r"\brm\s+-[a-z]*r",
        r"--no-verify\b",
        r"\bdangerously",
    )
)


def why_not(
    target: Agent,
    *,
    supervisor_ref: str,
    reply_on: bool,
    projects: Sequence[str] | None,
) -> tuple[str, str]:
    """("", "") when a reply is allowed, else (code, text). `projects`: globs, empty for all,
    None for none."""
    found = _of_agent(target, supervisor_ref)
    if found[0]:
        return found
    if not reply_on:
        return "bad_request", "replies are off"
    if not project_allowed(target.project, projects):
        return "bad_request", OTHER_PROJECT
    return "", ""


def project_allowed(name: str, projects: Sequence[str] | None) -> bool:
    if projects is None:
        return False
    return not projects or any(fnmatchcase(name, p) for p in projects)


def _of_agent(target: Agent, supervisor_ref: str) -> tuple[str, str]:
    if f"{target.host}/{target.key}" == supervisor_ref:
        return "bad_request", "that is the supervisor itself"
    if target.parent:
        return "subagent", "a subagent is answered through the agent that owns it"
    if target.state == "dead":
        return "dead", "the agent is dead"
    if target.kind == "tmux" or target.origin == "discovered":
        return "unsupported", "this is not an agent the supervisor may write to"
    if target.state == "needs_permission":
        return "permission_pending", "permission prompts are the owner's"
    if target.state == "waiting_input" and target.question and target.question.kind in DIALOG_KINDS:
        return "permission_pending", "a dialog is open: the owner answers it"
    if target.state == "working":
        return "busy", "it is working"
    if target.state not in REPLY_STATES:
        return "bad_request", f"it is {target.state}"
    return "", ""


def message(text: str) -> tuple[str, str]:
    """(what is sent of `text`, "" or why it is not sent). Only the first is ever sent: it is
    the text that was checked."""
    cleaned = safetext.block(text, TEXT_MAX + 1).strip()
    if not cleaned or len(cleaned) > TEXT_MAX:
        return cleaned, f"a reply has 1 to {TEXT_MAX} characters"
    # one line too: a word list is not to be passed by a line break
    for seen in (cleaned, safetext.clean(cleaned)):
        if any(pattern.search(seen) for pattern in FORBIDDEN):
            return cleaned, "this reply looks like an instruction the supervisor may not give"
    return cleaned, ""
