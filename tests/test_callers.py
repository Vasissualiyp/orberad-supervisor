"""A process below another agent's pane does not pass for the supervisor or for a person."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace

import pytest
from orberad.kernel.errors import Refused

from conftest import PERSON, Caller, agent, call, ref
from orberad_supervisor import callers, control


def tree(root, parents: dict[int, int]):
    """A made-up /proc: pid -> the pid above it."""
    for pid, above in parents.items():
        (root / str(pid)).mkdir()
        (root / str(pid) / "stat").write_text(f"{pid} (a ) b) S {above} 1 1")
    return root


def test_the_agent_whose_pane_it_is(tmp_path):
    proc = tree(tmp_path, {70: 60, 60: 50, 50: 1, 41: 40, 40: 1})
    known = [agent("claude-00000000000a", pid=50), agent("claude-00000000000b", pid=99)]
    assert callers.agent_above(known, 70, proc=proc) == "box1/claude-00000000000a"
    assert callers.agent_above(known, 50, proc=proc) == "box1/claude-00000000000a"
    assert callers.agent_above(known, 41, proc=proc) is None
    assert callers.agent_above([], 70, proc=proc) is None
    assert callers.agent_above(known, 70, proc=tmp_path / "none") is None


@pytest.mark.parametrize("more", [{"state": "dead"}, {"kind": "tmux"}, {"origin": "discovered"}])
def test_a_person_in_a_plain_pane_is_no_agent(tmp_path, more):
    proc = tree(tmp_path, {70: 1})
    assert callers.agent_above([agent(pid=70, **more)], 70, proc=proc) is None


def test_a_circle_ends(tmp_path):
    proc = tree(tmp_path, {70: 71, 71: 70})
    assert callers.agent_above([agent(pid=5)], 70, proc=proc) is None


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="no /proc on this system")
def test_a_real_child_of_this_process():
    script = (
        "import sys; from orberad_supervisor import callers; from conftest import agent;"
        "print(callers.agent_above([agent(pid=int(sys.argv[1]))]))"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    done = subprocess.run(
        [sys.executable, "-c", script, str(os.getpid())],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.stdout.strip() == ref(agent()), done.stderr


def test_the_name_of_the_supervisor_is_not_enough(world, supervisor, monkeypatch):
    other = "box1/claude-0000000000ee"
    monkeypatch.setattr(callers, "agent_above", lambda: other)
    with pytest.raises(Refused) as found:
        call("supervisor_feed", {"timeout_s": 1}, Caller(supervisor))
    assert found.value.code == "not_yours"
    monkeypatch.setattr(callers, "agent_above", lambda: ref(supervisor))
    assert "changes" in call("supervisor_feed", {"timeout_s": 1}, Caller(replace(supervisor)))


def test_an_agent_that_drops_its_name_is_no_person(world, configure, monkeypatch):
    configure()
    monkeypatch.setattr(callers, "agent_above", lambda: "box1/claude-0000000000ee")
    for act in (control.start, control.stop):
        with pytest.raises(Refused) as found:
            act(PERSON)
        assert found.value.code == "inside_agent"
    assert not world.starts
