"""Start, stop and status, here and on another machine."""

from __future__ import annotations

import json
import stat
from dataclasses import replace

import pytest
from orberad.kernel.errors import RateLimited, Refused
from orberad.model.types import Actor

from conftest import NOW, PERSON
from orberad_supervisor import control, instructions, ledger, settings

AGENT = Actor("cli", human=False, agent="box1/claude-0000000000ff")


def mode(path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_off_until_the_owner_says_so(world, rt, configure):
    with pytest.raises(Refused, match="enabled = true"):
        control.start(PERSON)
    configure(enabled=False)
    with pytest.raises(Refused, match="enabled = true"):
        control.start(PERSON)
    assert not world.starts


def test_an_agent_does_not_start_it(world, configure):
    configure()
    with pytest.raises(Refused) as found:
        control.start(AGENT)
    assert found.value.code == "inside_agent"
    with pytest.raises(Refused) as found:
        control.stop(AGENT)
    assert found.value.code == "inside_agent"
    assert not world.starts


def test_the_start(world, rt, configure):
    configure(model="small-model")
    result = control.start(PERSON)
    (spec,) = world.starts
    home = settings.home_dir()
    assert (spec.kind, spec.cwd, spec.actor, spec.model) == (
        "claude",
        str(home),
        PERSON,
        "small-model",
    )
    assert spec.tools == "read" and spec.args == ()
    assert spec.prompt == instructions.FIRST_PROMPT
    assert (spec.tmux_session, spec.origin, spec.refs) == (
        "orberad-supervisor",
        "supervisor",
        {"supervisor": "1"},
    )
    assert result["started"] and result["starter_written"] and result["enforced_tools"]
    assert (result["ref"], result["name"]) == ("box1/claude-000000000001", "marmot")
    assert control.supervisor_ref() == result["ref"]
    assert (home / "CLAUDE.md").read_text() == instructions.INSTRUCTIONS
    assert (home / "AGENTS.md").read_text() == instructions.INSTRUCTIONS
    policy = rt.paths.config_dir / "supervisor" / "policy.md"
    assert policy.read_text() == instructions.POLICY_STARTER
    assert mode(policy) == 0o600 and mode(home) == 0o700 and mode(home / "CLAUDE.md") == 0o600
    assert "supervisor.started" in journal(rt)


def journal(rt) -> list:
    found = []
    for file in sorted(rt.paths.journal_dir.glob("*.jsonl")):
        found += [json.loads(line)["name"] for line in file.read_text().splitlines()]
    return found


def test_the_claude_settings_of_its_directory(world, rt, configure):
    from orberad.kernel.contrib import McpTool

    class Points:
        def items(self, name):
            assert name == "core.mcp_tools"
            extra = McpTool("lamps_switch", {}, None)
            return [extra, McpTool("supervisor_feed", {}, None)]

    rt.points = Points()
    configure()
    control.start(PERSON)
    found = json.loads((settings.home_dir() / ".claude" / "settings.json").read_text())
    assert list(found) == ["permissions"]
    permissions = found["permissions"]
    assert permissions["defaultMode"] == "dontAsk"
    assert permissions["allow"] == [
        "mcp__orberad__supervisor_feed",
        "mcp__orberad__supervisor_reply",
        "mcp__orberad__supervisor_escalate",
        "mcp__orberad__supervisor_project",
    ]
    deny = permissions["deny"]
    assert deny[:3] == ["Read", "Grep", "Glob"]
    # a tool of another plugin, and every tool of core's own
    assert "mcp__orberad__lamps_switch" in deny
    for name in ("fleet_send", "fleet_spawn", "fleet_context", "fleet_publish_file"):
        assert f"mcp__orberad__{name}" in deny
    assert not set(deny) & set(permissions["allow"])


def test_what_is_there_is_not_written_through(world, rt, configure, tmp_path):
    configure()
    home = settings.home_dir()
    home.mkdir(parents=True)
    target = tmp_path / "other.txt"
    target.write_text("mine")
    (home / "CLAUDE.md").symlink_to(target)
    policy = rt.paths.config_dir / "supervisor" / "policy.md"
    policy.parent.mkdir(parents=True)
    policy.write_text("Escalate all of it.\n")
    result = control.start(PERSON)
    assert target.read_text() == "mine" and not (home / "CLAUDE.md").is_symlink()
    assert policy.read_text() == "Escalate all of it.\n" and not result["starter_written"]


def test_one_at_a_time(world, configure):
    configure()
    first = control.start(PERSON)
    again = control.start(PERSON)
    assert not again["started"] and again["ref"] == first["ref"] and len(world.starts) == 1
    world.kill(first["ref"], actor=PERSON)
    third = control.start(PERSON)
    assert third["started"] and third["ref"] != first["ref"]
    assert control.supervisor_ref() == third["ref"]


def test_a_new_supervisor_has_seen_nothing(world, rt, configure):
    configure()
    control.start(PERSON)
    rt.store("cursor").write({"seen": {"box1/x": []}})
    world.kill(control.supervisor_ref(), actor=PERSON)
    control.start(PERSON)
    assert "seen" not in rt.store("cursor").read()


def test_so_many_starts_an_hour(world, clock, configure):
    configure(starts_per_hour=2)
    for _ in range(2):
        control.start(PERSON)
        control.stop(PERSON)
    with pytest.raises(RateLimited):
        control.start(PERSON)
    assert len(world.starts) == 2
    clock.advance(3601)
    assert control.start(PERSON)["started"]


def test_a_refused_start_is_not_counted_and_says_why(world, configure, clock):
    configure(kind="codex", starts_per_hour=1)
    world.refuse = Refused("bad_request", "Codex cannot start with reading tools only")
    with pytest.raises(Refused) as found:
        control.start(PERSON)
    text = str(found.value)
    assert "Codex cannot start" in text and "another kind" in text
    assert ledger.count("starts", clock.now()) == 0 and control.supervisor_ref() is None
    assert not settings.policy_path(settings.in_force()).exists()


def test_without_triage_it_says_so(world, rt, flags, configure):
    configure()
    flags.broken = True
    with pytest.raises(Refused, match="triage"):
        control.start(PERSON)
    rt.services.triage = None
    with pytest.raises(Refused, match="triage"):
        control.start(PERSON)
    assert not world.starts


def test_stop_and_status(world, rt, configure, clock):
    configure(reply=True)
    assert control.status()["running"] is False and control.status()["ref"] is None
    assert control.stop(PERSON) == {"stopped": False, "ref": None}
    started = control.start(PERSON)
    found = control.status()
    assert found["running"] and found["ref"] == started["ref"] and found["name"] == "marmot"
    assert found["kind"] == "claude" and found["replies_per_hour"] == 20
    assert found["policy_mtime"] and found["enabled"] and found["reply"]
    assert control.stop(PERSON) == {"stopped": True, "ref": started["ref"]}
    assert world.killed == [(started["ref"], PERSON)]
    assert control.status()["running"] is False and control.supervisor_ref() is None
    assert "supervisor.stopped" in journal(rt)


def test_a_dead_one_is_shown_as_dead(world, configure):
    configure()
    started = control.start(PERSON)
    world.kill(started["ref"], actor=PERSON)
    found = control.status()
    assert not found["running"] and found["state"] == "dead" and found["ref"] == started["ref"]
    assert control.stop(PERSON) == {"stopped": False, "ref": started["ref"]}


def test_stop_works_when_switched_off(world, configure):
    configure()
    control.start(PERSON)
    configure(enabled=False)
    assert control.stop(PERSON)["stopped"]


@pytest.fixture
def remote(monkeypatch, configure):
    configure(host="box2", kind="claude", model="small-model")
    calls: list = []
    answers: dict = {
        "supervisor.start": {
            "started": True,
            "ref": "box2/claude-00000000000a",
            "name": "tapir\x1b[31m",
            "kind": "claude",
            "extra": "dropped",
        },
        "supervisor.stop": {"stopped": True, "ref": "box2/claude-00000000000a"},
        "supervisor.status": {
            "running": True,
            "ref": "box9/claude-00000000000a",
            "name": "a\u202eb",
            "for_s": -4,
            "policy_mtime": NOW * 2,
            "escalations": [
                {"at": NOW * 2, "text": "x\x1b]0;t\x07y" * 100, "open": "yes"},
                "nonsense",
            ],
        },
    }

    def call(host, op, payload, timeout=0):
        calls.append((host, op, payload))
        return answers[op]

    monkeypatch.setattr(control.node, "call", call)
    return calls, answers


def test_another_machine(world, remote, clock):
    calls, _ = remote
    result = control.start(PERSON)
    assert calls[-1] == (
        "box2",
        "supervisor.start",
        {
            "kind": "claude",
            "model": "small-model",
            "actor": {"surface": "cli", "human": True, "agent": None, "role": "owner"},
        },
    )
    assert result["name"] == "tapir" and "extra" not in result and not world.starts
    assert control.supervisor_ref() is None  # it is not of this machine

    found = control.status()
    assert calls[-1][:2] == ("box2", "supervisor.status")
    assert found["host"] == "box2" and found["ref"] == "box2/claude-00000000000a"
    assert found["name"] == "ab" and found["for_s"] == 0 and found["policy_mtime"] == NOW
    (row,) = found["escalations"]
    assert row["at"] == NOW and len(row["text"]) <= 200 and "\x1b" not in row["text"]
    assert row["open"] is False

    assert control.stop(PERSON) == {"stopped": True, "ref": "box2/claude-00000000000a"}
    assert calls[-1][:2] == ("box2", "supervisor.stop")


def test_a_machine_without_the_plugin(world, remote, monkeypatch):
    def call(host, op, payload, timeout=0):
        raise Refused("unsupported", "no node op 'supervisor.start'")

    monkeypatch.setattr(control.node, "call", call)
    with pytest.raises(Refused, match="not installed on box2"):
        control.start(PERSON)


@pytest.mark.parametrize("op", [control.node_start, control.node_stop])
@pytest.mark.parametrize(
    "actor",
    [
        None,
        {"surface": "cli", "human": True, "agent": "box2/claude-00000000000b", "role": "owner"},
        {"surface": "cli", "human": False, "agent": None, "role": "owner"},
    ],
)
def test_a_node_takes_a_person_only(world, configure, op, actor):
    configure()
    with pytest.raises(Refused):
        op({"from": "box2", "actor": actor})
    assert not world.starts and not world.killed


def test_a_node_starts_with_its_own_settings(world, configure):
    configure(host="box3")  # not looked at on the node
    actor = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
    payload = {"from": "box2", "actor": actor, "kind": "claude", "model": "--x"}
    assert control.node_start(payload)["started"]
    assert world.starts[-1].model is None
    assert control.node_status({"from": "box2"})["running"]
    assert control.node_stop(payload)["stopped"]
    configure(enabled=False)
    with pytest.raises(Refused, match="enabled"):
        control.node_start(payload)


def test_a_policy_that_cannot_be_written_is_said(world, configure, clock, tmp_path):
    (tmp_path / "plain").write_text("a file, not a directory")
    configure(policy_file=str(tmp_path / "plain" / "policy.md"))
    with pytest.raises(Refused, match="cannot be written"):
        control.start(PERSON)
    assert not world.starts and ledger.count("starts", clock.now()) == 0


class Cut(BaseException):
    """The process ends here."""


def cut_off(world, rt, monkeypatch, *, made: bool):
    """A start that ends after core made the agent (or before), without a word to the store."""
    real = control.route.start

    def start(spec):
        if made:
            real(spec)
        raise Cut

    with monkeypatch.context() as patch:
        patch.setattr(control.route, "start", start)
        with pytest.raises(Cut):
            control.start(PERSON)
    assert "ref" not in rt.store("state").read()


def test_a_start_that_was_cut_off_is_found_again(world, rt, configure, monkeypatch):
    configure()
    cut_off(world, rt, monkeypatch, made=True)
    (spec,) = world.starts
    token = spec.x["supervisor"]["token"]
    assert len(token) == 32 and token not in json.dumps(control.status())
    again = control.start(PERSON)
    assert not again["started"] and len(world.starts) == 1
    assert control.supervisor_ref() == again["ref"] == "box1/claude-000000000001"
    assert "token" not in rt.store("state").read()
    assert "supervisor.started" in journal(rt)
    assert control.stop(PERSON)["stopped"]


def test_a_start_that_made_nothing_is_forgotten(world, rt, configure, monkeypatch):
    configure()
    cut_off(world, rt, monkeypatch, made=False)
    world.add("claude-0000000000aa", x={"supervisor": {"token": "guessed"}}, tools="read")
    world.add("claude-0000000000ab", x={"supervisor": "odd"}, refs={"supervisor": "1"})
    assert control.supervisor_ref() is None
    assert control.start(PERSON)["started"] and len(world.starts) == 1


@pytest.mark.parametrize("more", [{"state": "dead"}, {"tools": "all"}, {"parent": "claude-1"}])
def test_the_token_alone_is_not_enough(world, rt, configure, monkeypatch, more):
    configure()
    cut_off(world, rt, monkeypatch, made=True)
    (known,) = world.agents
    world.agents[known] = replace(world.agents[known], **more)
    if more.get("state"):
        monkeypatch.setattr(control.agents, "list_agents", lambda **kw: [])
    assert control.supervisor_ref() is None
