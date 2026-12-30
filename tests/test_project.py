"""The project's own instructions, and nothing else of the disk."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from agentctl_core.kernel.errors import NotFound, Refused

from actl_supervisor import project
from conftest import Caller, agent, call, ref


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "harbour"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (repo / "src").mkdir()
    (repo / "README.md").write_text("Run the tests with pytest.\n")
    (tmp_path / "outside.txt").write_text("not of the project")
    return repo


def read(tree, name="README.md", cwd=None):
    rec = agent(cwd=str(cwd or tree / "src"))
    return project.read(rec, name, "box1")


def test_from_the_top_of_the_repository(tree):
    result = read(tree)
    assert result["text"] == ["Run the tests with pytest.\n"]
    assert result["file"] == "README.md" and result["ref"].startswith("box1/")
    assert "data" in result["note"]


def test_an_empty_git_directory_is_no_repository(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "inner").mkdir()
    (tmp_path / "README.md").write_text("above")
    with pytest.raises(NotFound):
        read(tmp_path, cwd=tmp_path / "inner")


def test_without_git_the_directory_itself(tmp_path):
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "CLAUDE.md").write_text("hello")
    assert read(tmp_path, "CLAUDE.md", cwd=tmp_path / "plain")["text"] == ["hello"]


@pytest.mark.parametrize("name", ["notes.txt", "../outside.txt", "/etc/hostname", "readme.md"])
def test_no_other_name(tree, name):
    with pytest.raises(Refused, match="one of"):
        read(tree, name)


def test_a_missing_file(tree):
    with pytest.raises(NotFound):
        read(tree, "AGENTS.md")


def test_a_link_out_is_refused(tree, tmp_path):
    (tree / "AGENTS.md").symlink_to(tmp_path / "outside.txt")
    with pytest.raises(Refused, match="leads out"):
        read(tree, "AGENTS.md")


def test_a_link_to_a_secret_is_refused(tree):
    (tree / ".env").write_text("TOKEN=made-up")
    (tree / "AGENTS.md").symlink_to(tree / ".env")
    with pytest.raises(Refused, match="secret"):
        read(tree, "AGENTS.md")


def test_a_link_inside_is_followed(tree):
    (tree / "CLAUDE.md").symlink_to(tree / "README.md")
    assert read(tree, "CLAUDE.md")["text"] == ["Run the tests with pytest.\n"]


def test_a_circle_a_directory_and_a_pipe(tree):
    (tree / "AGENTS.md").symlink_to(tree / "AGENTS.md")
    with pytest.raises(NotFound):
        read(tree, "AGENTS.md")
    (tree / "CLAUDE.md").mkdir()
    with pytest.raises(Refused, match="not a readable file"):
        read(tree, "CLAUDE.md")
    (tree / "README.md").unlink()
    os.mkfifo(tree / "README.md")
    with pytest.raises(Refused, match="not a readable file"):
        read(tree)


def test_a_huge_file_is_cut_and_cleaned(tree):
    (tree / "README.md").write_text("a\x1b[31mb\u202ec\n" * 30_000)
    text = "".join(read(tree)["text"])
    assert len(text) <= project.TEXT_MAX and text.startswith("abc\n")


def test_not_of_another_machine(tree):
    rec = replace(agent(cwd=str(tree)), host="box2")
    with pytest.raises(Refused, match="escalate"):
        project.read(rec, "README.md", "box1")


def test_the_home_of_the_person_is_no_project(tmp_path):
    home = tmp_path / "alice"
    (home / ".git").mkdir(parents=True)
    (home / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (home / "README.md").write_text("private")
    work = home / "work"
    work.mkdir()
    env = {"HOME": str(home)}
    # the search from below ends before the home, also when the home is a checkout
    with pytest.raises(NotFound):
        project.read(agent(cwd=str(work)), "README.md", "box1", env)
    (work / "AGENTS.md").symlink_to(home / "README.md")
    with pytest.raises(Refused, match="leads out"):
        project.read(agent(cwd=str(work)), "AGENTS.md", "box1", env)
    for cwd in (home, tmp_path, "/"):
        with pytest.raises(Refused, match="home directory"):
            project.read(agent(cwd=str(cwd)), "README.md", "box1", env)
    with pytest.raises(Refused, match="HOME is not set"):
        project.read(agent(cwd=str(work)), "README.md", "box1", {})


def test_a_directory_swapped_after_the_look(tree, tmp_path, monkeypatch):
    (tree / "docs").mkdir()
    (tree / "docs" / "guide.md").write_text("of the project")
    (tree / "AGENTS.md").symlink_to(tree / "docs" / "guide.md")
    assert read(tree, "AGENTS.md")["text"] == ["of the project"]
    away = tmp_path / "away"
    away.mkdir()
    (away / "guide.md").write_text("not of the project")
    real = project.read_exactly

    def swapped(path, limit):
        (tree / "docs").rename(tree / "docs-before")
        (tree / "docs").symlink_to(away)
        return real(path, limit)

    monkeypatch.setattr(project, "read_exactly", swapped)
    with pytest.raises(Refused, match="not a readable file"):
        read(tree, "AGENTS.md")


@pytest.mark.parametrize("more", [{"kind": "tmux"}, {"origin": "discovered"}])
def test_not_of_a_pane_that_is_no_agent(tree, more):
    with pytest.raises(Refused, match="looks after"):
        project.read(agent(cwd=str(tree), **more), "README.md", "box1")


def test_the_tool(world, supervisor, tree):
    target = world.add("claude-000000000009", cwd=str(tree))
    result = call(
        "supervisor_project", {"ref": ref(target), "file": "README.md"}, Caller(supervisor)
    )
    assert result["text"] == ["Run the tests with pytest.\n"]
