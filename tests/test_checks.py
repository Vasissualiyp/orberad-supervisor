"""Whether a reply is allowed, and which texts are not sent."""

from __future__ import annotations

import pytest
from orberad.model.types import Question, QuestionPart

from conftest import agent
from orberad_supervisor import checks

SUPERVISOR = "box1/claude-00000000000f"


def asks(kind: str) -> Question:
    return Question(kind, (QuestionPart("q0", "Which one?"),))


def why(rec, **more):
    options = {"supervisor_ref": SUPERVISOR, "reply_on": True, "projects": [], **more}
    return checks.why_not(rec, **options)[0]


@pytest.mark.parametrize("state", ["done", "idle", "waiting_input"])
def test_who_may_be_answered(state):
    assert why(agent(state=state)) == ""


@pytest.mark.parametrize(
    ("more", "code"),
    [
        ({"key": "claude-00000000000f"}, "bad_request"),  # itself
        ({"parent": "claude-000000000009"}, "subagent"),
        ({"state": "dead"}, "dead"),
        ({"origin": "discovered"}, "unsupported"),
        ({"kind": "tmux"}, "unsupported"),
        ({"state": "needs_permission"}, "permission_pending"),
        ({"state": "waiting_input", "question": asks("claude")}, "permission_pending"),
        ({"state": "waiting_input", "question": asks("screen")}, "permission_pending"),
        ({"state": "waiting_input", "question": asks("form")}, "permission_pending"),
        ({"state": "working"}, "busy"),
        ({"state": "limited"}, "bad_request"),
        ({"state": "error"}, "bad_request"),
    ],
)
def test_who_may_not(more, code):
    assert why(agent(**more)) == code


def test_a_plain_question_may_be_answered():
    assert why(agent(state="waiting_input", question=asks("codex"))) == ""


def test_off_and_the_projects():
    rec = agent(project="kite")
    assert why(rec, reply_on=False) == "bad_request"
    assert why(rec, projects=["ki*"]) == ""
    assert why(rec, projects=["harbour", "k?te"]) == ""
    assert why(rec, projects=["harbour"]) == "bad_request"
    assert why(rec, projects=None) == "bad_request"


@pytest.mark.parametrize(
    "text",
    [
        "run git push when ready",
        "GIT   PUSH mirror",
        "Please push all of it to master",
        "then push it to the upstream",
        "use --force here",
        "force-push the branch",
        "call orberad kill magpie",
        "orberad answer magpie 1",
        "rm -rf build",
        "commit with --no-verify",
        "start it with --dangerously-skip-permissions",
        "git\npush",
        "git pu\u200bsh mirror",
    ],
)
def test_texts_that_are_not_sent(text):
    assert checks.message(text)[1]


@pytest.mark.parametrize(
    "text",
    [
        "Use the second option, as the policy says.",
        "Yes, the push notice belongs in the second tab.",
        "The tests live in tests/; run them with pytest.",
        "Remove the file yourself only after asking.",
    ],
)
def test_texts_that_are(text):
    assert checks.message(text) == (text, "")


def test_the_length():
    assert checks.message("")[1]
    assert checks.message(" \n\x00 ")[1]
    assert checks.message("a" * 2000) == ("a" * 2000, "")
    assert checks.message("a" * 2001)[1]
