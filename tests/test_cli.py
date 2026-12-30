"""`orberad supervisor`, with the functions behind it stood in for."""

from __future__ import annotations

import argparse
import io
import json

import pytest
from orberad.kernel.errors import Refused

from conftest import NOW
from orberad_supervisor import cli, control, feed

HOSTILE = "mag\x1b[31mp\u202eie"
STARTED = {
    "started": True,
    "ref": "box1/claude-000000000001",
    "name": "marmot",
    "host": "box1",
    "kind": "claude",
    "model": "",
    "policy_file": "/srv/demo/policy.md",
    "starter_written": True,
    "enforced_tools": True,
}
STATUS = {
    "enabled": True,
    "reply": True,
    "running": True,
    "ref": "box1/claude-000000000001",
    "name": "marmot",
    "host": "box1",
    "state": "idle",
    "for_s": 400,
    "kind": "claude",
    "model": "",
    "policy_file": "/srv/demo/policy.md",
    "policy_mtime": None,
    "replies_last_hour": 7,
    "replies_per_hour": 12,
    "open_escalations": 1,
    "escalations": [
        {"id": "e-1", "at": NOW, "ref": "box1/a", "name": HOSTILE, "text": HOSTILE, "open": True},
        {"id": "e-2", "at": NOW, "ref": "box1/b", "name": "tapir", "text": "x", "open": False},
    ],
}


def run(*argv, as_json=False) -> str:
    parser = argparse.ArgumentParser()
    cli.Command.configure(parser)
    args = parser.parse_args(argv)
    args.json = as_json
    out = io.StringIO()
    assert cli.Command.run(args, out) == 0
    return out.getvalue()


def test_start(monkeypatch, rt):
    monkeypatch.setattr(control, "start", lambda actor: dict(STARTED))
    lines = run("start").splitlines()
    assert lines[0] == (
        "supervisor started: box1/claude-000000000001 (marmot), kind claude, model default"
    )
    assert lines[1].startswith("policy: /srv/demo/policy.md (starter written")
    assert "orberad answer marmot" in lines[2]
    assert json.loads(run("start", as_json=True)) == STARTED
    monkeypatch.setattr(control, "start", lambda actor: {**STARTED, "started": False})
    assert run("start") == "supervisor already runs: box1/claude-000000000001 (marmot)\n"


def test_stop(monkeypatch, rt):
    monkeypatch.setattr(control, "stop", lambda actor: {"stopped": True, "ref": "box1/x"})
    assert run("stop") == "supervisor stopped: box1/x\n"
    monkeypatch.setattr(control, "stop", lambda actor: {"stopped": False, "ref": None})
    assert run("stop") == "supervisor is not running\n"
    assert json.loads(run("stop", as_json=True)) == {"stopped": False, "ref": None}


def test_status(monkeypatch, rt):
    monkeypatch.setattr(control, "status", lambda: STATUS)
    out = run("status")
    lines = out.splitlines()
    assert lines[0] == (
        "supervisor: running  box1/claude-000000000001 (marmot)  idle 6m"
        "  kind claude  model default"
    )
    assert lines[1] == "policy: /srv/demo/policy.md (no file yet)"
    assert lines[2] == "replies in the last hour: 7 of 12 · escalations open: 1"
    assert "  magpie  open    magpie" in lines[3] and "tapir  closed  x" in lines[4]
    assert "\x1b" not in out and "\u202e" not in out
    assert json.loads(run("status", as_json=True))["replies_per_hour"] == 12


def test_status_when_nothing_runs(rt, monkeypatch, configure):
    monkeypatch.setenv("HOME", "/nonexistent-home")
    configure(enabled=False)
    out = run("status").splitlines()
    assert out[0] == "supervisor: not running"
    assert out[1] == "off: set enabled = true under [plugins.supervisor] in config.toml"
    assert out[-1].endswith("replies are off (reply = false)")


def test_feed_prints_json(monkeypatch, rt):
    seen = []

    def read(**kw):
        seen.append(kw)
        return {"changes": []}

    monkeypatch.setattr(feed, "read", read)
    assert json.loads(run("feed")) == {"changes": []}
    run("feed", "--timeout", "7")
    assert seen == [{"timeout_s": 0, "take": False}, {"timeout_s": 7, "take": False}]


@pytest.mark.parametrize("agent", [None, "claude-0000000000aa"])
def test_only_the_supervisor_takes(monkeypatch, rt, agent):
    from orberad.agents import rails

    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    if agent:
        monkeypatch.setenv("ORBERAD_AGENT", agent)
    rt.store("state").write({"ref": "box1/claude-000000000001"})
    with pytest.raises(Refused) as found:
        run("feed", "--take")
    assert found.value.code == "not_yours"


def test_the_supervisor_takes(monkeypatch, rt):
    monkeypatch.setenv("ORBERAD_AGENT", "claude-000000000001")
    rt.store("state").write({"ref": "box1/claude-000000000001"})
    monkeypatch.setattr(feed, "read", lambda **kw: {"taken": kw["take"]})
    assert json.loads(run("feed", "--take")) == {"taken": True}


def test_the_timeout_has_an_end():
    with pytest.raises(SystemExit):
        run("feed", "--timeout", "51")
