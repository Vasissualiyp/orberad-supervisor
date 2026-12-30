"""A home with the plugin and the two stand-ins, a real tmux, and `orberad` as processes."""

from __future__ import annotations

import json
import os
import select
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from orberad.testing import plugins
from orberad.testing.web import PERSON

TREE = Path(__file__).resolve().parent.parent
STAND_INS = [TREE / "tests" / "plugins" / name for name in ("triage", "readfake")]
SHOTS = TREE / "test-results" / "shots"
WAIT_S = 90.0


def make_home(home: Path, supervisor: str = "", trees: list[Path] | None = None) -> dict[str, str]:
    """The environment of processes whose ORBERAD_HOME has the plugin, without PYTHONPATH."""
    plugins.home_with(trees or [*STAND_INS, TREE], home)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["ORBERAD_HOME"] = str(home)
    configure(env, supervisor or 'enabled = true\nkind = "readfake"')
    return env


def configure(env: dict[str, str], supervisor: str) -> None:
    config = Path(env["ORBERAD_HOME"]) / "config" / "config.d" / "20-test.toml"
    config.write_text(f'[agents]\ndefault_kind = "fake"\n\n[plugins.supervisor]\n{supervisor}\n')


def set_flags(env: dict[str, str], text: str) -> None:
    """What the stand-in triage answers."""
    folder = Path(env["ORBERAD_HOME"]) / "state" / "plugins" / "triage"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "flags.json").write_text(text)


def orberad(env: dict[str, str], *args: str, code: int = 0) -> str:
    """An `orberad` command as a person types it."""
    done = subprocess.run(
        [sys.executable, "-P", "-c", PERSON, *args],
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=WAIT_S,
        check=False,
    )
    assert done.returncode == code, (args, done.returncode, done.stdout, done.stderr)
    return done.stdout if code == 0 else done.stderr


def orberad_json(env: dict[str, str], *args: str) -> dict:
    return json.loads(orberad(env, *args, "--json"))


def node_call(env: dict[str, str], op: str, payload: dict) -> str:
    """What `orberad node call` answers to another machine. The shell that starts it ends at
    once, so neither an sshd nor a coding agent that runs the tests is above it: core looks for
    both."""
    folder = Path(tempfile.mkdtemp(dir=env["ORBERAD_HOME"]))
    body = json.dumps({"v": 1, "op": op, "from": "box2", "payload": payload})
    (folder / "in").write_text(body)
    command = shlex.join([sys.executable, "-P", "-c", PERSON, "node", "call", op])
    script = f'({command} <"$0/in" >"$0/part"; mv "$0/part" "$0/out") &'
    subprocess.run(["sh", "-c", script, str(folder)], env=env, check=True, start_new_session=True)
    until((folder / "out").exists, what=f"the answer to {op}")
    return (folder / "out").read_text()


class Mcp:
    """`orberad mcp` as the agent `key` runs it: one process, asked again and again."""

    def __init__(self, env: dict[str, str], key: str) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-P", "-m", "orberad", "mcp"],
            env={**env, "ORBERAD_AGENT": key},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.asked = 0

    def __enter__(self) -> Mcp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.process.stdin.close()
        try:
            self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def ask(self, method: str, params: dict) -> dict:
        self.asked += 1
        line = {"jsonrpc": "2.0", "id": self.asked, "method": method, "params": params}
        self.process.stdin.write(json.dumps(line) + "\n")
        self.process.stdin.flush()
        ready, _, _ = select.select([self.process.stdout], [], [], WAIT_S)
        assert ready, f"no answer to {method}"
        return json.loads(self.process.stdout.readline())["result"]

    def tools(self) -> set[str]:
        return {tool["name"] for tool in self.ask("tools/list", {})["tools"]}

    def call(self, name: str, **arguments) -> tuple[bool, dict]:
        """(whether it worked, what it answered)."""
        found = self.ask("tools/call", {"name": name, "arguments": arguments})
        return not found["isError"], json.loads(found["content"][0]["text"])


def until(check, *, what: str, timeout: float = WAIT_S):
    deadline = time.monotonic() + timeout
    while True:
        found = check()
        if found:
            return found
        assert time.monotonic() < deadline, f"not within {timeout:.0f} s: {what}"
        time.sleep(0.3)


def journal(env: dict[str, str], name: str) -> list[dict]:
    found = []
    for file in sorted((Path(env["ORBERAD_HOME"]) / "state" / "journal").glob("*.jsonl")):
        found += [json.loads(line) for line in file.read_text().splitlines()]
    return [line for line in found if line["name"] == name]


def cards(env: dict[str, str]) -> dict[str, dict]:
    return {c["ref"]: c for c in orberad_json(env, "ls", "--all")["cards"]}


def project(folder: Path) -> Path:
    repo = folder / "kite"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (repo / "README.md").write_text("The tests run with pytest.\n")
    return repo


def new_agent(env: dict[str, str], cwd: Path, prompt: str) -> str:
    found = orberad_json(env, "new", "--kind", "fake", "--dir", str(cwd), prompt)
    ref = found["card"]["ref"]
    until(lambda: cards(env)[ref]["state"] != "working", what=f"{prompt} to be done")
    return ref
