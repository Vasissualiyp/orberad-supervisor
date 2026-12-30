"""What the plugin adds, how lightly it loads, and what it never calls."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from types import SimpleNamespace

from conftest import TREE
from orberad_supervisor import contributor, runtime

SOURCE = TREE / "src" / "orberad_supervisor"


class Recorder:
    def __init__(self) -> None:
        self.items: list = []
        self.ready: list = []
        self.points = SimpleNamespace(contribute=lambda p, item: self.items.append((p, item)))
        self.paths = self.clock = self.log = self.journal = None

    def on_ready(self, function) -> None:
        self.ready.append(function)


def test_what_it_adds(monkeypatch):
    monkeypatch.setattr(runtime, "_current", [])
    api = Recorder()
    contributor.register(api)
    found: dict = {}
    for point, item in api.items:
        found.setdefault(point, []).append(item)
    assert set(found) == {
        "core.cli",
        "core.mcp_tools",
        "core.node_ops",
        "core.notify_kinds",
        "core.settings",
    }
    assert [c.name for c in found["core.cli"]] == ["supervisor"]
    assert found["core.cli"][0].inside_agent == "allow"
    assert [t.name for t in found["core.mcp_tools"]] == [
        "supervisor_feed",
        "supervisor_reply",
        "supervisor_escalate",
        "supervisor_project",
    ]
    assert [o.op for o in found["core.node_ops"]] == [
        "supervisor.start",
        "supervisor.stop",
        "supervisor.status",
    ]
    assert [(k.id, k.title) for k in found["core.notify_kinds"]] == [
        ("supervisor.asks", "Supervisor asks you")
    ]
    assert contributor.requires == ("triage",) and contributor.owner == "supervisor"
    assert api.ready == [runtime.attach]


def test_it_loads_lightly(tmp_path):
    script = (
        "import sys, orberad_supervisor, orberad_supervisor.tools, orberad_supervisor.control\n"
        "orberad_supervisor.tools.tools()\n"
        "heavy = [m for m in sys.modules if m.startswith(tuple("
        "f'orberad.{p}' for p in ('web', 'cli', 'auth', 'tui', 'mcp')))]\n"
        "print(heavy)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(TREE / "src"), "HOME": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.stdout.strip() == "[]", done.stderr


def calls() -> list[tuple[str, str, ast.Call]]:
    """(file, function, call) of every call in the plugin."""
    found = []
    for file in sorted(SOURCE.rglob("*.py")):
        for function in ast.walk(ast.parse(file.read_text())):
            if isinstance(function, ast.FunctionDef):
                for node in ast.walk(function):
                    if isinstance(node, ast.Call):
                        found.append((file.name, function.name, node))
    return found


def test_what_is_never_called():
    every = calls()
    assert every
    kills = []
    for file, function, node in every:
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        assert name not in ("answer", "set_user_fields", "delete"), (file, function)
        if name == "kill":
            kills.append((file, function))
        for keyword in node.keywords:
            forced = keyword.arg == "force" and getattr(keyword.value, "value", True) is not False
            assert not forced, (file, function)
    assert kills == [("control.py", "stop_here")]


def test_no_home_is_looked_up():
    for file in SOURCE.rglob("*.py"):
        text = file.read_text()
        assert "expanduser" not in text and "Path.home" not in text, file.name


def test_heavy_parts_are_not_imported_at_the_top():
    banned = ("web", "cli", "auth", "tui", "mcp")
    for file in SOURCE.rglob("*.py"):
        if file.name == "cli.py":
            continue
        for node in ast.parse(file.read_text()).body:
            if isinstance(node, ast.ImportFrom) and node.module:
                parts = node.module.split(".")
                assert not (parts[0] == "orberad" and parts[1:2] and parts[1] in banned), file
