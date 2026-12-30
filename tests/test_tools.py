"""The three acting tools and the feed: who may call them, and what they do."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import NotFound, RateLimited, Refused

from actl_supervisor import checks, control, ledger, tools
from conftest import NOW, PERSON, Caller, call, ref

ALL = ("supervisor_feed", "supervisor_reply", "supervisor_escalate", "supervisor_project")
ACTING = ALL[1:]


def args(name: str, target=None) -> dict:
    to = ref(target) if target else "box1/claude-000000000009"
    return {
        "supervisor_feed": {"timeout_s": 1},
        "supervisor_reply": {
            "ref": to,
            "expect_since": target.state_since if target else "",
            "text": "The policy says: use the second one.",
        },
        "supervisor_escalate": {"ref": to, "text": "Which one should it use?"},
        "supervisor_project": {"ref": to, "file": "README.md"},
    }[name]


@pytest.fixture
def target(world):
    return world.add("claude-000000000009", name="magpie")


def events(rt, name):
    found = []
    for file in sorted(rt.paths.journal_dir.glob("*.jsonl")):
        found += [json.loads(line) for line in file.read_text().splitlines()]
    return [e for e in found if e["name"] == name]


@pytest.mark.parametrize("name", ALL)
def test_only_the_supervisor(world, supervisor, target, name):
    forged = world.add("claude-000000000007", refs={"supervisor": "1"}, origin="supervisor")
    for caller in (Caller(target), Caller(None), Caller(forged)):
        with pytest.raises(Refused) as found:
            call(name, args(name, target), caller)
        assert found.value.code == "not_yours"
    assert not world.sent


@pytest.mark.parametrize("name", ALL)
def test_nobody_is_the_supervisor_before_a_start(world, rt, configure, target, name):
    configure(reply=True)
    with pytest.raises(Refused) as found:
        call(name, args(name, target), Caller(target))
    assert found.value.code == "not_yours"


@pytest.mark.parametrize("name", ACTING)
def test_switched_off_under_a_running_one(world, supervisor, target, configure, name):
    configure(enabled=False, reply=True)
    with pytest.raises(Refused, match="switched the supervisor off"):
        call(name, args(name, target), Caller(supervisor))
    assert not world.sent


def test_the_one_before_is_refused(world, supervisor, target, configure):
    control.stop(PERSON)
    control.start(PERSON)
    with pytest.raises(Refused) as found:
        call("supervisor_feed", {"timeout_s": 1}, Caller(supervisor))
    assert found.value.code == "not_yours"


def test_the_tools_and_their_rails():
    made = {t.name: t for t in tools.tools()}
    assert list(made) == list(ALL)
    assert [t.rails for t in made.values()] == ["read", "send", "read", "read"]
    assert made["supervisor_reply"].schema["required"] == ["ref", "expect_since", "text"]
    assert all(t.schema["additionalProperties"] is False for t in made.values())


def test_a_reply(world, rt, supervisor, target):
    caller = Caller(supervisor)
    result = call("supervisor_reply", args("supervisor_reply", target), caller)
    assert result == {"ref": ref(target), "state": "working"}
    ((to, text, actor, since),) = world.sent
    head, _, body = text.partition("\n")
    assert head == f"[actl-message from={ref(supervisor)} hop=1/3]"
    assert body == "The policy says: use the second one."
    assert (to, actor, since) == (ref(target), caller.actor, target.state_since)
    assert events(rt, "supervisor.replied")[0]["scope"] == ref(target)


def test_replies_off_by_default(world, supervisor, target, configure):
    configure()
    with pytest.raises(Refused, match="replies are off"):
        call("supervisor_reply", args("supervisor_reply", target), Caller(supervisor))
    assert not world.sent


def test_once_a_turn(world, supervisor, target):
    caller = Caller(supervisor)
    sent = args("supervisor_reply", target)
    call("supervisor_reply", sent, caller)
    world.agents[ref(target)] = target  # as if it had not moved yet
    with pytest.raises(Refused) as found:
        call("supervisor_reply", sent, caller)
    assert found.value.code == "busy" and len(world.sent) == 1


def test_the_turn_it_saw(world, supervisor, target):
    sent = {**args("supervisor_reply", target), "expect_since": iso(NOW - 999)}
    with pytest.raises(Refused) as found:
        call("supervisor_reply", sent, Caller(supervisor))
    assert found.value.code == "stale" and not world.sent


def test_never_a_permission_prompt(world, supervisor, target):
    world.agents[ref(target)] = replace(target, state="needs_permission")
    with pytest.raises(Refused) as found:
        call("supervisor_reply", args("supervisor_reply", target), Caller(supervisor))
    assert found.value.code == "permission_pending" and not world.sent


def test_a_forbidden_text(world, supervisor, target):
    sent = {**args("supervisor_reply", target), "text": "Now git push upstream trunk."}
    with pytest.raises(Refused, match="may not give"):
        call("supervisor_reply", sent, Caller(supervisor))
    assert not world.sent


def test_the_hops_end(world, supervisor, target):
    told = replace(supervisor, last_prompt="[actl-message from=box1/x hop=3/3]\nhi")
    with pytest.raises(Refused) as found:
        call("supervisor_reply", args("supervisor_reply", target), Caller(told))
    assert found.value.code == "hop_limit" and not world.sent


def others(world, n):
    return [world.add(f"claude-{100 + i:012x}") for i in range(n)]


def test_so_many_replies_an_hour(world, supervisor, configure, clock):
    configure(reply=True, replies_per_hour=2)
    caller = Caller(supervisor)
    one, two, three = others(world, 3)
    call("supervisor_reply", args("supervisor_reply", one), caller)
    call("supervisor_reply", args("supervisor_reply", two), caller)
    with pytest.raises(RateLimited):
        call("supervisor_reply", args("supervisor_reply", three), caller)
    assert len(world.sent) == 2
    clock.advance(3601)
    call("supervisor_reply", args("supervisor_reply", three), caller)


def test_a_reply_core_refused_is_not_counted(world, supervisor, target, clock):
    world.refuse = Refused("permission_pending", "a menu is shown")
    with pytest.raises(Refused):
        call("supervisor_reply", args("supervisor_reply", target), Caller(supervisor))
    assert ledger.count("replies", clock.now()) == 0


@pytest.mark.parametrize("error", [Refused("host_down", "no answer"), RuntimeError("tmux")])
def test_a_reply_that_may_have_gone_counts(world, supervisor, target, clock, error):
    world.refuse = error
    with pytest.raises(type(error)):
        call("supervisor_reply", args("supervisor_reply", target), Caller(supervisor))
    assert ledger.count("replies", clock.now()) == 1
    world.refuse = None
    with pytest.raises(Refused, match="already answered"):
        call("supervisor_reply", args("supervisor_reply", target), Caller(supervisor))


def test_an_escalation(world, rt, supervisor, target):
    result = call(
        "supervisor_escalate",
        {"ref": ref(target), "text": "Delete the old\n tables?  \x1b[31m"},
        Caller(supervisor),
    )
    assert result["escalated"] and result["id"].startswith("e-")
    (note,) = events(rt, "notify.request")
    assert note["data"] == {
        "kind": "supervisor.asks",
        "title": "magpie needs you (supervisor)",
        "text": "supervisor: Delete the old tables?",
        "ref": ref(target),
    }
    assert events(rt, "supervisor.escalated")[0]["data"]["id"] == result["id"]
    again = call("supervisor_escalate", args("supervisor_escalate", target), Caller(supervisor))
    assert again == {"escalated": False, "why": "already escalated this turn"}
    assert len(events(rt, "notify.request")) == 1
    assert control.status()["escalations"][0]["open"] is True
    world.agents[ref(target)] = replace(target, state_since=iso(NOW))
    assert control.status()["escalations"][0]["open"] is False


def test_so_many_escalations_an_hour(world, rt, supervisor, configure):
    configure(escalations_per_hour=1)
    one, two = others(world, 2)
    call("supervisor_escalate", args("supervisor_escalate", one), Caller(supervisor))
    with pytest.raises(RateLimited):
        call("supervisor_escalate", args("supervisor_escalate", two), Caller(supervisor))
    assert len(events(rt, "notify.request")) == 1


def test_an_unnamed_agent_is_called_by_its_short_id(world, rt, supervisor):
    target = world.add("claude-000000000123")
    call("supervisor_escalate", args("supervisor_escalate", target), Caller(supervisor))
    title = events(rt, "notify.request")[0]["data"]["title"]
    assert title.endswith(" needs you (supervisor)") and len(title.split()[0]) <= 12


def test_an_agent_that_is_not_there(supervisor):
    with pytest.raises(NotFound):
        call("supervisor_escalate", {"ref": "box1/claude-0", "text": "x"}, Caller(supervisor))


def test_the_feed(world, supervisor, target):
    result = call("supervisor_feed", {"timeout_s": 1}, Caller(supervisor))
    assert [c["ref"] for c in result["changes"]] == [ref(target)]


def test_what_was_checked_is_what_is_sent(world, supervisor, target):
    raw = "Take\x1b[8m the \u202esecond\u2066 one.\r\nIt is\u200b in\u2028 the \x9bpolicy.\n"
    sent = {**args("supervisor_reply", target), "text": raw}
    call("supervisor_reply", sent, Caller(supervisor))
    body = world.sent[0][1].partition("\n")[2]
    assert body == checks.message(raw)[0] == "Take the second one.\nIt is in the policy."


def test_an_order_hidden_by_controls_is_not_sent(world, supervisor, target):
    for raw in ("git \x1b[0mpu\u200bsh", "git pu\u202esh", "git\npush", "git \x1b]0;x\x07push"):
        with pytest.raises(Refused, match="may not give"):
            call(
                "supervisor_reply",
                {**args("supervisor_reply", target), "text": raw},
                Caller(supervisor),
            )
    assert not world.sent


def test_a_dead_supervisor_has_no_callers(world, supervisor, target):
    dead = Caller(replace(supervisor, state="dead"))
    for name in ALL:
        with pytest.raises(Refused) as found:
            call(name, args(name, target), dead)
        assert found.value.code == "not_yours"


def test_a_note_that_could_not_be_raised_may_be_tried_again(
    world, rt, supervisor, target, monkeypatch
):
    real, broken = rt.event, []

    def event(name, data, scope):
        if not broken:
            broken.append(name)
            raise OSError("disk full")
        real(name, data, scope)

    monkeypatch.setattr(rt, "event", event)
    with pytest.raises(OSError, match="disk full"):
        call("supervisor_escalate", args("supervisor_escalate", target), Caller(supervisor))
    assert call("supervisor_escalate", args("supervisor_escalate", target), Caller(supervisor))[
        "escalated"
    ]
    assert len(events(rt, "notify.request")) == 1


def test_files_of_other_projects_are_not_read(world, supervisor, target, configure):
    configure(reply_projects=["harbour"])
    with pytest.raises(Refused, match="project not allowed"):
        call("supervisor_project", args("supervisor_project", target), Caller(supervisor))
