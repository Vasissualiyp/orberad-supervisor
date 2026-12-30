"""What the feed tells, and what it remembers."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import replace

import pytest
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Permission, Question, QuestionPart

from actl_supervisor import feed, settings
from conftest import NOW, ref

ME = "box1/claude-0000000000fe"


@pytest.fixture(autouse=True)
def on(rt, configure):
    """Switched on, with a supervisor that is known."""
    configure()
    rt.store("state").write({"ref": ME})


def read(take=True, timeout_s=0.0, me=ME, **kw):
    return feed.read(timeout_s=timeout_s, take=take, me=me, **kw)


def refs(result):
    return [c["ref"] for c in result["changes"]]


def keys(*numbers):
    return [f"box1/claude-{n:012x}" for n in numbers]


def add(world, number, **more):
    return world.add(f"claude-{number:012x}", **more)


def test_the_first_look_tells_who_waits(world, rt, flags):
    add(world, 1, state="working")
    add(world, 2, state="waiting_input", state_since=iso(NOW - 50))
    add(world, 3, state="needs_permission", state_since=iso(NOW - 40))
    add(world, 4, state="idle")
    add(world, 5, state="done", state_since=iso(NOW - 30))
    add(world, 6, state="idle", state_since=iso(NOW - 20))
    flags.found = {keys(6)[0]: [{"rule": "quiet", "text": "no word for long", "since": 5}]}
    result = read()
    assert refs(result) == keys(2, 3, 5, 6)
    assert result["changes"][0]["previous_state"] is None
    assert read()["changes"] == []  # the quiet ones are seen too, not new the next time


def test_a_change_and_a_flag(world, rt, flags):
    one = add(world, 1, state="working")
    two = add(world, 2, state="idle")
    read()
    world.agents[ref(one)] = replace(one, state="done", state_since=iso(NOW - 1))
    result = read()
    assert refs(result) == [ref(one)] and result["changes"][0]["previous_state"] == "working"
    flags.found = {ref(two): [{"rule": "quiet", "text": "long", "since": 7, "escalate": True}]}
    result = read()
    assert refs(result) == [ref(two)]
    assert result["changes"][0]["flags"] == [{"rule": "quiet", "text": "long", "escalate": True}]
    assert read()["changes"] == []


def test_a_new_one_is_told(world, rt):
    add(world, 1)
    read()
    add(world, 2, state="working")
    assert refs(read()) == keys(2)


def test_a_death_is_told_once(world, rt):
    one = add(world, 1, state="working")
    add(world, 2, state="dead")
    assert read()["changes"] == []
    world.agents[ref(one)] = replace(one, state="dead", state_since=iso(NOW - 1))
    result = read()
    assert refs(result) == [ref(one)] and result["changes"][0]["state"] == "dead"
    assert result["changes"][0]["can_reply"] is False
    world.agents[ref(one)] = replace(world.agents[ref(one)], state_since=iso(NOW))
    assert read()["changes"] == []


def test_who_is_not_watched(world, rt, supervisor):
    since = iso(NOW - 10)
    add(world, 11, state_since=since, dismissed_since=since)
    add(world, 12, parent="claude-000000000011")
    add(world, 13, origin="discovered")
    back = add(world, 14, state_since=since, dismissed_since=iso(NOW - 99))
    world.agents[ref(supervisor)] = replace(supervisor, state="done")
    assert refs(read(me=ref(supervisor))) == [ref(back)]


def test_looking_does_not_take(world, rt):
    add(world, 1)
    assert refs(read(take=False)) == keys(1)
    assert refs(read(take=False)) == keys(1)
    assert rt.store("cursor").read()["rev"] == 0
    assert refs(read()) == keys(1)
    assert read(take=False)["changes"] == []


def test_the_policy_comes_when_it_changed(world, rt, configure):
    path = rt.paths.config_dir / "supervisor" / "policy.md"
    path.parent.mkdir(parents=True)
    path.write_text("Escalate it all.\n")
    first = read()
    assert first["policy"] == ["Escalate it all.\n"] and first["policy_file"] == str(path)
    assert read()["policy"] is None
    path.write_text("Answer about tests.\n")
    os.utime(path, (NOW, NOW))
    assert read()["policy"] == ["Answer about tests.\n"]
    assert read()["policy"] is None
    path.unlink()
    assert read()["policy"] == [feed.MISSING_POLICY]
    assert read()["policy"] is None
    assert read(take=False)["policy"] == [feed.MISSING_POLICY]


def test_a_long_policy_keeps_every_line(world, rt):
    path = rt.paths.config_dir / "supervisor" / "policy.md"
    path.parent.mkdir(parents=True)
    text = "".join(f"- rule {n}: escalate it.\n" for n in range(300))
    path.write_text(text)
    found = read()["policy"]
    assert "".join(found) == text and len(found) > 1
    assert all(len(part) <= 1900 and part.endswith("\n") for part in found)


def test_a_pipe_for_a_policy_does_not_block(world, rt):
    path = rt.paths.config_dir / "supervisor" / "policy.md"
    path.parent.mkdir(parents=True)
    os.mkfifo(path)
    assert read()["policy"] == [feed.MISSING_POLICY]


def test_thirty_at_a_time_the_rest_next(world, rt):
    for n in range(1, 36):
        add(world, n, state_since=iso(NOW - 1000 + n))
    first = read()
    assert refs(first) == keys(*range(1, 31))
    assert refs(read()) == keys(*range(31, 36))
    assert read()["changes"] == []


def test_long_texts_do_not_lose_an_agent(world, rt):
    from agentctl_core.mcp import results

    words = 'é"\\ ' * 400
    for n in range(1, 36):
        add(world, n, last_output=words, task=words, attention=words, state_since=iso(NOW - n))
    told = []
    for _ in range(10):
        result = read()
        sent = results.text_of(results.compact(result))
        assert "truncated" not in json.loads(sent) and len(sent) < results.RESULT_MAX
        told += refs(result)
    assert sorted(told) == keys(*range(1, 36))


def test_the_shape(world, rt):
    question = Question("codex", (QuestionPart("q0", "Which port does the demo take?"),))
    add(
        world,
        1,
        state="waiting_input",
        question=question,
        name="magpie",
        branch="main",
        attention="asks",
        permission=Permission("may I"),
        task="build it",
        last_output="done",
    )
    result = read()
    assert result["note"] == feed.DATA_NOTE and result["timed_out"] is False
    assert result["open_escalations"] == 0
    (one,) = result["changes"]
    assert (one["sid"] and one["name"], one["project"], one["branch"]) == ("magpie", "kite", "main")
    assert (one["word"], one["for_s"], one["can_reply"]) == ("waiting_input", 120, False)
    assert one["why_not"] == "replies are off"
    assert one["agent_text"]["question"] == [
        {"text": "Which port does the demo take?", "options": []}
    ]
    assert set(one["agent_text"]) == {
        "title",
        "task",
        "attention",
        "last_output",
        "question",
        "permission",
    }


def test_replies_on_shows_who_may_be_answered(world, rt, configure):
    configure(reply=True)
    add(world, 1)
    assert read()["changes"][0]["can_reply"] is True


def test_nothing_new_times_out(world, rt, monkeypatch):
    monkeypatch.setattr(feed, "POLL_S", 0.01)
    add(world, 1, state="working")
    result = read(timeout_s=0.05)
    assert result["timed_out"] and result["changes"] == []
    assert read()["timed_out"] is False  # 0 asks for one look


def test_it_waits_for_a_change(world, rt, monkeypatch):
    monkeypatch.setattr(feed, "POLL_S", 0.01)
    one = add(world, 1, state="working")
    looks = []
    real = world.records

    def records(**kw):
        looks.append(1)
        if len(looks) == 3:
            world.agents[ref(one)] = replace(one, state="done", state_since=iso(NOW))
        return real()

    monkeypatch.setattr(feed.fleet, "records", records)
    assert refs(read(timeout_s=30)) == [ref(one)]


def test_a_cancelled_call_stops_and_takes_nothing(world, rt):
    add(world, 1)
    cancelled = threading.Event()
    cancelled.set()
    read(timeout_s=30, cancelled=cancelled)
    assert refs(read()) == keys(1)


def test_without_flags_states_are_still_told(world, rt, flags, configure):
    add(world, 1)
    flags.broken = True
    result = read()
    assert refs(result) == keys(1) and result["flags_problem"] == feed.NO_FLAGS
    rt.services.triage = None
    assert read()["flags_problem"] == feed.NO_FLAGS


def test_switched_off_it_tells_nothing_and_takes_its_time(world, rt, configure, monkeypatch):
    monkeypatch.setattr(feed, "POLL_S", 0.01)
    configure(enabled=False)
    add(world, 1, last_output="words of an agent")
    before = rt.store("cursor").read()
    looked = []
    monkeypatch.setattr(feed.fleet, "records", lambda **kw: looked.append(1) or world.records())
    start = time.monotonic()
    result = read(timeout_s=2)
    assert time.monotonic() - start >= 2  # not at once, though there is a change to tell
    assert not looked and result["changes"] == [] and result["policy"] is None
    assert result["timed_out"] and result["notice"] == feed.OFF_WAIT
    assert "words" not in json.dumps(result)
    assert rt.store("cursor").read() == before
    # the person may look, and what was missed is told once it is on again
    seen = read(take=False)
    assert refs(seen) == keys(1) and seen["notice"] == feed.OFF
    configure()
    assert refs(read()) == keys(1)


def test_switched_off_while_it_waits(world, rt, configure, monkeypatch):
    monkeypatch.setattr(feed, "POLL_S", 0.01)

    def records(**kw):
        configure(enabled=False)
        return world.records()

    add(world, 1)
    monkeypatch.setattr(feed.fleet, "records", records)
    result = read(timeout_s=0.2)
    assert result["changes"] == [] and "seen" not in rt.store("cursor").read()


def test_one_that_was_replaced_takes_nothing(world, rt, monkeypatch):
    add(world, 1)

    def records(**kw):
        rt.store("state").write({"ref": "box1/claude-0000000000fd"})
        return world.records()

    monkeypatch.setattr(feed.fleet, "records", records)
    with pytest.raises(Refused, match="another supervisor"):
        read()
    assert "seen" not in rt.store("cursor").read()


def test_a_start_under_way_is_not_waited_for_with_the_cursor_held(world, rt, monkeypatch):
    """The start holds the state and then wants the cursor: waiting here would never end."""
    add(world, 1)
    rt.store("state").write({"token": "t", "kind": "claude", "model": ""})
    monkeypatch.setattr(feed.control, "_finish_start", lambda: pytest.fail("it waited"))
    with pytest.raises(Refused, match="another supervisor"):
        read()
    assert refs(read(take=False)) == keys(1)


@pytest.mark.parametrize("value", [None, [], "x", {"seen": 3}])
def test_a_cursor_of_another_shape_is_a_first_look(value):
    found, seen = feed.changes(
        [], {}, {"seen": value}, supervisor_ref="", now=NOW, s=settings.Settings()
    )
    assert found == [] and seen == {}
