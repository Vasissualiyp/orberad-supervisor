"""`actl supervisor`: start, stop, status, feed."""

from __future__ import annotations

import argparse
import os
import time
from typing import Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.cli.output import emit_json
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids

from actl_supervisor import callers, control, feed, safetext

TRUST = (
    "It may show Claude's folder-trust dialog first: answer it with `actl answer {who}` or on the"
    " agent's page."
)


def _timeout(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 50:
        raise argparse.ArgumentTypeError("0 to 50")
    return number


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
        sub.add_parser("start", help="start the supervising agent")
        sub.add_parser("stop", help="end it")
        sub.add_parser("status", help="whether it runs, and what it asked you")
        look = sub.add_parser("feed", help="what the supervisor would be told")
        look.add_argument("--timeout", type=_timeout, default=0, help="seconds to wait, 0-50")
        look.add_argument("--take", action="store_true", help="mark as seen (the supervisor only)")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        action = {"start": _start, "stop": _stop, "status": _status, "feed": _feed}
        action[args.action](args, out)
        return 0


def _who(data: dict[str, Any]) -> str:
    name = safetext.clean(data.get("name"), 60)
    return f"{safetext.clean(data.get('ref'), 120)}" + (f" ({name})" if name else "")


def _short(path: str) -> str:
    home = os.environ.get("HOME", "")
    path = safetext.clean(path, 400)
    return "~" + path[len(home) :] if home and path.startswith(home + os.sep) else path


def _start(args: argparse.Namespace, out: TextIO) -> None:
    found = control.start(rails.cli_actor())
    if args.json:
        return emit_json(out, found)
    if not found["started"]:
        print(f"supervisor already runs: {_who(found)}", file=out)
        return None
    model = safetext.clean(found["model"], 100) or "default"
    print(f"supervisor started: {_who(found)}, kind {found['kind']}, model {model}", file=out)
    note = " (starter written: edit it, the supervisor rereads it)"
    written = note if found["starter_written"] else ""
    print(f"policy: {_short(found['policy_file'])}{written}", file=out)
    if found["kind"] == "claude":
        who = safetext.clean(found["name"], 60) or ids.parse_ref(found["ref"])[1]
        print(TRUST.format(who=who), file=out)
    return None


def _stop(args: argparse.Namespace, out: TextIO) -> None:
    found = control.stop(rails.cli_actor())
    if args.json:
        return emit_json(out, found)
    if found["stopped"]:
        print(f"supervisor stopped: {safetext.clean(found['ref'], 120)}", file=out)
    else:
        print("supervisor is not running", file=out)
    return None


def _ago(seconds: float) -> str:
    seconds = max(0, seconds)
    for unit, size in (("d", 86400), ("h", 3600)):
        if seconds >= size:
            return f"{int(seconds // size)}{unit}"
    return f"{int(seconds // 60)}m"


def _status(args: argparse.Namespace, out: TextIO) -> None:
    found = control.status()
    if args.json:
        return emit_json(out, found)
    if found["ref"]:
        word = "running" if found["running"] else safetext.clean(found["state"], 20)
        idle = f"  idle {_ago(found['for_s'])}" if found["state"] in ("idle", "done") else ""
        model = safetext.clean(found["model"], 100) or "default"
        line = f"supervisor: {word}  {_who(found)}{idle}  kind {found['kind']}  model {model}"
        print(line, file=out)
    else:
        print("supervisor: not running", file=out)
    if not found["enabled"]:
        print(f"off: {control.OFF.partition(': ')[2]}", file=out)
    changed = found["policy_mtime"]
    age = f" (changed {_ago(time.time() - changed)} ago)" if changed else " (no file yet)"
    print(f"policy: {_short(found['policy_file'])}{age}", file=out)
    mode = "" if found["reply"] else " · replies are off (reply = false)"
    print(
        f"replies in the last hour: {found['replies_last_hour']} of {found['replies_per_hour']}"
        f" · escalations open: {found['open_escalations']}{mode}",
        file=out,
    )
    for entry in found["escalations"]:
        at = time.strftime("%H:%M", time.localtime(entry["at"]))
        name = safetext.clean(entry["name"], 60)
        flag = "open  " if entry["open"] else "closed"
        print(f"  {at}  {name}  {flag}  {safetext.clean(entry['text'], 200)}", file=out)
    return None


def _feed(args: argparse.Namespace, out: TextIO) -> None:
    if args.take:
        actor = rails.cli_actor()
        me = control.supervisor_ref()
        if me is None or actor.agent != me or callers.agent_above() not in (None, me):
            raise Refused("not_yours", "only the supervisor agent may take from the feed")
        return emit_json(out, feed.read(timeout_s=args.timeout, take=True, me=me))
    return emit_json(out, feed.read(timeout_s=args.timeout, take=False))
