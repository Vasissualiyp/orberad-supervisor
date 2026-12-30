"""The plugin on a real core: a real tmux, a real server, `orberad mcp` as the agents run it, and a
stand-in harness without a model."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from orberad import INTERFACE_VERSION
from orberad.testing import web
from orberad.testing.web import PERSON

from realserver import (
    TREE,
    WAIT_S,
    Mcp,
    cards,
    configure,
    journal,
    make_home,
    new_agent,
    node_call,
    orberad,
    orberad_json,
    project,
    set_flags,
    until,
)

pytestmark = pytest.mark.timeout(600)

# since interface 1.17 a person of another machine has to come over ssh, or be accepted by config
BELIEVES_ONLY_SSH = tuple(map(int, INTERFACE_VERSION.split("."))) >= (1, 17)
ON = 'enabled = true\nkind = "readfake"'
REPLIES = ON + "\nreply = true"
TOOLS = {"supervisor_feed", "supervisor_reply", "supervisor_escalate", "supervisor_project"}


@pytest.fixture
def env(tmp_path, real_tmux_bin, isolated):
    return make_home(isolated, "enabled = false")


def key(ref: str) -> str:
    return ref.partition("/")[2]


def reply_to(mcp: Mcp, change: dict, text: str = "The policy says: use pytest.") -> tuple:
    return mcp.call(
        "supervisor_reply", ref=change["ref"], expect_since=change["state_since"], text=text
    )


def look(mcp: Mcp) -> dict:
    worked, found = mcp.call("supervisor_feed", timeout_s=1)
    assert worked, found
    return {c["ref"]: c for c in found.get("changes", [])}


def test_from_off_to_stopped(env, tmp_path):
    assert "enabled = true" in orberad(env, "supervisor", "start", code=2)
    assert orberad_json(env, "supervisor", "status")["running"] is False
    configure(env, ON)
    set_flags(env, "not json")
    assert "triage" in orberad(env, "supervisor", "start", code=3)
    set_flags(env, "{}")

    configure(env, 'enabled = true\nkind = "fake"')
    assert "reading tools only" in orberad(env, "supervisor", "start", code=2)
    assert not cards(env)

    configure(env, ON)
    started = orberad_json(env, "supervisor", "start")
    assert started["started"] and started["kind"] == "readfake" and started["starter_written"]
    me = started["ref"]
    assert cards(env)[me]["origin"] == "supervisor"
    assert "already runs" in orberad(env, "supervisor", "start")
    assert "supervisor: running" in orberad(env, "supervisor", "status")

    home = Path(env["ORBERAD_HOME"])
    folder = home / "state" / "plugins" / "supervisor" / "home"
    policy = home / "config" / "supervisor" / "policy.md"
    assert stat.S_IMODE(policy.stat().st_mode) == 0o600
    deny = json.loads((folder / ".claude" / "settings.json").read_text())["permissions"]["deny"]
    assert "mcp__orberad__fleet_send" in deny and "mcp__orberad__fleet_spawn" in deny
    record = json.loads((home / "state" / "records" / f"{key(me)}.json").read_text())
    assert record["tools"] == "read"

    inside = {**env, "ORBERAD_AGENT": key(me)}
    assert "only a person" in orberad(inside, "supervisor", "stop", code=3)
    assert cards(env)[me]["state"] != "dead"

    assert "supervisor stopped" in orberad(env, "supervisor", "stop")
    assert cards(env)[me]["state"] == "dead"
    assert "not running" in orberad(env, "supervisor", "stop")


def test_the_tools_as_the_agent_runs_them(env, tmp_path):
    repo = project(tmp_path)
    configure(env, ON)
    me = orberad_json(env, "supervisor", "start")["ref"]
    until(lambda: cards(env)[me]["state"] == "done", what="the supervisor to be ready")
    first = new_agent(env, repo, "which tests do you run?")
    second = new_agent(env, repo, "and the linter?")

    with Mcp(env, key(me)) as mcp:
        assert mcp.tools() >= TOOLS
        found = look(mcp)
        assert set(found) == {first, second}
        assert found[first]["can_reply"] is False
        assert "which tests" in found[first]["agent_text"]["last_output"]

        worked, said = reply_to(mcp, found[first])
        assert not worked and said["error"] == "replies are off"

        # the same process sees the file change
        configure(env, REPLIES + "\nreplies_per_hour = 1\nescalations_per_hour = 1")
        worked, said = reply_to(mcp, found[first])
        assert worked, said
        stamp = f"[orberad-message from={me} hop=1/3]"
        until(lambda: cards(env)[first]["state"] == "done", what="the answer to be taken")
        record = Path(env["ORBERAD_HOME"]) / "state" / "records" / f"{key(first)}.json"
        assert json.loads(record.read_text())["last_prompt"].startswith(stamp)
        worked, said = reply_to(mcp, found[first])
        assert not worked and said["code"] == "busy"
        worked, said = reply_to(mcp, found[second])
        assert not worked and said["code"] == "rate" and said["retry_after"] > 3000

        worked, said = mcp.call("supervisor_project", ref=first, file="README.md")
        assert worked and said["text"] == ["The tests run with pytest.\n"]

        worked, said = mcp.call("supervisor_escalate", ref=second, text="Which linter?")
        assert worked and said["escalated"]
        worked, said = mcp.call("supervisor_escalate", ref=second, text="Which linter?")
        assert worked and said["escalated"] is False
        worked, said = mcp.call("supervisor_escalate", ref=first, text="More?")
        assert not worked and said["code"] == "rate"
        (note,) = journal(env, "notify.request")
        assert note["data"]["text"] == "supervisor: Which linter?"
        assert note["data"]["kind"] == "supervisor.asks"

        configure(env, "enabled = false\nreply = true")
        for name, arguments in (
            ("supervisor_reply", {"ref": second, "expect_since": "x", "text": "y"}),
            ("supervisor_escalate", {"ref": second, "text": "y"}),
            ("supervisor_project", {"ref": second, "file": "README.md"}),
        ):
            worked, said = mcp.call(name, **arguments)
            assert not worked and "switched the supervisor off" in said["error"], name

        configure(env, REPLIES)
        orberad(env, "supervisor", "stop")
        worked, said = mcp.call("supervisor_feed", timeout_s=1)
        assert not worked and said["code"] == "not_yours"


def test_forged_callers_get_nothing(env, tmp_path):
    repo = project(tmp_path)
    configure(env, REPLIES)
    me = orberad_json(env, "supervisor", "start")["ref"]
    made = orberad_json(
        env,
        *("new", "--kind", "fake", "--dir", str(repo), "--name", "supervisor"),
        *("--ref", "supervisor=1", "--origin", "supervisor", "count"),
    )
    forged = made["card"]["ref"]
    assert cards(env)[forged]["origin"] == "supervisor"
    other = new_agent(env, repo, "plain")
    for caller in (key(forged), key(other), "claude-ffffffffffff", ""):
        with Mcp(env, caller) as mcp:
            for name, arguments in (
                ("supervisor_feed", {"timeout_s": 1}),
                ("supervisor_reply", {"ref": other, "expect_since": "x", "text": "y"}),
                ("supervisor_escalate", {"ref": other, "text": "y"}),
                ("supervisor_project", {"ref": other, "file": "README.md"}),
            ):
                worked, said = mcp.call(name, **arguments)
                assert not worked and said["code"] == "not_yours", (caller, name, said)
    assert not journal(env, "notify.request") and not journal(env, "supervisor.replied")
    assert "not_yours" in orberad(env, "supervisor", "feed", "--take", "--json", code=3)
    seen = orberad_json(env, "supervisor", "feed")
    assert {c["ref"] for c in seen["changes"]} >= {other}
    assert me not in {c["ref"] for c in seen["changes"]}


def record_file(env, ref: str) -> Path:
    return Path(env["ORBERAD_HOME"]) / "state" / "records" / f"{key(ref)}.json"


def test_the_agent_itself_asks_its_tools(env, tmp_path):
    """Its harness starts `orberad mcp` below its pane, as a real one does."""
    configure(env, ON)
    me = orberad_json(env, "supervisor", "start")["ref"]
    until(lambda: cards(env)[me]["state"] == "done", what="the supervisor to be ready")
    worker = new_agent(env, project(tmp_path), "is the harbour open?")

    def said(wanted: str) -> str:
        orberad(env, "send", me, f"/tool {wanted}")
        name = wanted.partition(" ")[0]
        return until(
            lambda: (
                (text := json.loads(record_file(env, me).read_text())["last_output"] or "")
                and text.startswith(f"tool {name}:")
                and text
            ),
            what=f"{name} to answer",
        )

    assert worker in said('supervisor_feed {"timeout_s": 1}')
    asked = json.dumps({"ref": worker, "text": "Is the harbour open?"})
    assert '"escalated":true' in said(f"supervisor_escalate {asked}")
    assert len(journal(env, "notify.request")) == 1


@pytest.mark.skipif(not os.path.isdir("/proc/self"), reason="no /proc on this system")
def test_an_agent_with_a_shell_does_not_pass_for_another(env, tmp_path):
    """What this process starts runs below the pane of `worker`, says its record."""
    configure(env, REPLIES)
    me = orberad_json(env, "supervisor", "start")["ref"]
    worker = new_agent(env, project(tmp_path), "plain")
    file = record_file(env, worker)
    file.write_text(json.dumps({**json.loads(file.read_text()), "pid": os.getpid()}))
    with Mcp(env, key(me)) as mcp:  # under the supervisor's name
        worked, said = mcp.call("supervisor_feed", timeout_s=1)
        assert not worked and said["code"] == "not_yours"
        worked, said = mcp.call("supervisor_escalate", ref=worker, text="x")
        assert not worked and said["code"] == "not_yours"
    for command in ("start", "stop"):  # under no name
        assert "only a person" in orberad(env, "supervisor", command, code=3)
    named = {**env, "ORBERAD_AGENT": key(me)}
    assert "not_yours" in orberad(named, "supervisor", "feed", "--take", "--json", code=3)
    assert cards(env)[me]["state"] != "dead"


def test_a_start_that_was_killed_leaves_no_second_one(env):
    configure(env, ON)
    script = PERSON.replace(
        "from orberad.entry",
        "import os\nfrom orberad_supervisor import control\n"
        "control._store_started = lambda *_: os._exit(9)\nfrom orberad.entry",
    )
    done = subprocess.run(
        [sys.executable, "-P", "-c", script, "supervisor", "start"],
        env={**env, "PYTHONPATH": str(TREE / "src")},
        input="",
        capture_output=True,
        text=True,
        timeout=WAIT_S,
        check=False,
    )
    assert done.returncode == 9, done.stderr
    (lost,) = cards(env)
    assert "already runs" in orberad(env, "supervisor", "start")
    assert set(cards(env)) == {lost}
    with Mcp(env, key(lost)) as mcp:
        look(mcp)
    assert orberad_json(env, "supervisor", "stop") == {"stopped": True, "ref": lost}


def test_two_processes_at_once(env, tmp_path):
    """Two starts make one supervisor, and two callers together get no more than the cap."""
    configure(env, REPLIES + "\nreplies_per_hour = 1")
    with ThreadPoolExecutor(2) as pool:
        both = list(pool.map(lambda _: orberad_json(env, "supervisor", "start"), range(2)))
    assert sorted(found["started"] for found in both) == [False, True]
    assert both[0]["ref"] == both[1]["ref"] and len(cards(env)) == 1
    me, repo = both[0]["ref"], project(tmp_path)
    workers = [new_agent(env, repo, f"number {n}") for n in range(2)]
    with Mcp(env, key(me)) as one, Mcp(env, key(me)) as two, ThreadPoolExecutor(2) as pool:
        found = look(one)
        asked = [(one, found[workers[0]]), (two, found[workers[1]])]
        answers = list(pool.map(lambda a: reply_to(*a), asked))
    assert sorted(worked for worked, _ in answers) == [False, True]
    assert [said["code"] for worked, said in answers if not worked] == ["rate"]
    assert len(journal(env, "supervisor.replied")) == 1


def test_a_reply_arrives_as_it_was_checked(env, tmp_path):
    configure(env, REPLIES)
    me = orberad_json(env, "supervisor", "start")["ref"]
    worker = new_agent(env, project(tmp_path), "first or second?")
    with Mcp(env, key(me)) as mcp:
        change = look(mcp)[worker]
        text = "The\x1b[8m \u202esecond\x1b]0;t\x07.\r\nSo says\u200b the policy."
        worked, said = reply_to(mcp, change, text)
        assert worked, said
        told = json.loads(record_file(env, worker).read_text())["last_prompt"]
        assert told.partition("\n")[2] == "The second.\nSo says the policy."


def test_switched_off_the_feed_is_silent(env, tmp_path):
    configure(env, ON)
    me = orberad_json(env, "supervisor", "start")["ref"]
    worker = new_agent(env, project(tmp_path), "zebra crossing")
    with Mcp(env, key(me)) as mcp:
        configure(env, "enabled = false")
        worked, said = mcp.call("supervisor_feed", timeout_s=1)
        assert worked and said["changes"] == [] and "switched the supervisor off" in said["notice"]
        assert "zebra" not in json.dumps(said) and not said["policy"]
        assert worker in {c["ref"] for c in orberad_json(env, "supervisor", "feed")["changes"]}
        configure(env, ON)
        assert worker in look(mcp)


def test_the_node_answers_a_person_only(env, tmp_path):
    configure(env, ON)
    person = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
    agent = {**person, "agent": "box2/claude-00000000000a"}
    assert "human_only" in node_call(env, "supervisor.start", {"actor": agent})
    if BELIEVES_ONLY_SSH:  # nothing here came over ssh; an older core believes whoever says so
        assert "human_only" in node_call(env, "supervisor.start", {"actor": person})
    assert not cards(env)
    accept = "[fleet]\naccept_relayed_people = true\n"  # an older core does not look at it
    (Path(env["ORBERAD_HOME"]) / "config" / "config.d" / "30-people.toml").write_text(accept)
    assert "human_only" in node_call(env, "supervisor.start", {"actor": agent})
    assert '"started": true' in node_call(env, "supervisor.start", {"actor": person})
    assert '"running": true' in node_call(env, "supervisor.status", {})
    assert '"stopped": true' in node_call(env, "supervisor.stop", {"actor": person})


def test_a_value_in_the_file_of_the_web_changes_nothing(env, tmp_path):
    """Written there by hand, before the server and every other process start."""
    values = {"enabled": True, "reply": True, "replies_per_hour": 200, "starts_per_hour": 20}
    stored = {"v": 1, "rev": 1, "items": {"supervisor": values}}
    file = Path(env["ORBERAD_HOME"]) / "state" / "settings.json"
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(stored))
    with web.ServerProcess(env=env) as server:
        web.pair(server.url, server.pair_link)
        assert "enabled = true" in orberad(env, "supervisor", "start", code=2)
        found = orberad_json(env, "supervisor", "status")
        assert not found["enabled"] and not found["reply"] and found["replies_per_hour"] == 20
        configure(env, ON)
        me = orberad_json(env, "supervisor", "start")["ref"]
        worker = new_agent(env, project(tmp_path), "plain")
        with Mcp(env, key(me)) as mcp:
            worked, said = reply_to(mcp, look(mcp)[worker])
            assert not worked and said["error"] == "replies are off"
            configure(env, REPLIES + "\nreplies_per_hour = 0")
            worked, said = reply_to(mcp, look_again(env, worker))
            assert not worked and said["code"] == "rate"


def look_again(env, ref: str) -> dict:
    changes = orberad_json(env, "supervisor", "feed")["changes"]
    found = {c["ref"]: c for c in changes}
    return found.get(ref) or {"ref": ref, "state_since": cards(env)[ref]["state_since"]}


def test_a_viewer_changes_nothing(env):
    with web.ServerProcess(env=env) as server:
        owner = web.pair(server.url, server.pair_link)
        link = owner.post("/api/pair", {"via": "click", "viewer": True}).json()["link"]
        viewer = web.pair(server.url, link)
        for name in ("enabled", "replies_per_hour"):
            body = {"owner": "supervisor", "values": {name: True}}
            assert viewer.post("/api/settings", body).status == 403
        # the plugin has no route of its own, for anybody
        for session in (owner, viewer):
            for path in ("/api/x/supervisor", "/api/x/supervisor/start", "/x/supervisor/"):
                assert session.get(path).status == 404 and session.post(path).status in (404, 405)


def test_the_web_cannot_change_a_setting(env):
    values = {
        "enabled": True,
        "reply": True,
        "kind": "codex",
        "model": "m",
        "host": "box2",
        "policy_file": "/srv/p.md",
        "reply_projects": ["kite"],
        "replies_per_hour": 200,
        "escalations_per_hour": 100,
        "starts_per_hour": 20,
    }
    with web.ServerProcess(env=env) as server:
        session = web.pair(server.url, server.pair_link)
        schemas = session.get("/api/settings/schema").json()["schemas"]
        (schema,) = [s for s in schemas if s["owner"] == "supervisor"]
        properties = schema["schema"]["properties"]
        assert set(properties) == set(values)
        assert all(rule["x-file-only"] for rule in properties.values())
        for name, value in values.items():
            reply = session.post("/api/settings", {"owner": "supervisor", "values": {name: value}})
            assert reply.status == 400 and "config file" in reply.json()["error"], reply.body
        assert "Traceback" not in server.stderr, server.stderr
