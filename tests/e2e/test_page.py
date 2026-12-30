"""What a person sees of the supervisor in a browser: its card in the list, the note of a question
it brings, and its settings, on a real server. Pictures go to test-results/shots/."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.testing import browser, web
from playwright.sync_api import expect

from realserver import SHOTS, Mcp, actl_json, cards, make_home, new_agent, project, until

pytestmark = [pytest.mark.e2e, pytest.mark.timeout(600)]

SIZES = {"desktop": browser.DESKTOP, "phone": browser.PHONE}
SLOW = 60_000


def shot(page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.evaluate("() => document.fonts.ready")
    page.wait_for_timeout(300)  # a sheet or a toast fades in
    page.screenshot(path=SHOTS / f"{name}.png")


@pytest.fixture
def env(real_tmux_bin, isolated):
    return make_home(isolated, 'enabled = true\nkind = "readfake"')


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_card_the_note_and_the_settings(env, tmp_path, size, theme):
    repo = project(tmp_path)
    question = "Which port does the demo take?"
    me = actl_json(env, "supervisor", "start")["ref"]
    until(lambda: cards(env)[me]["state"] == "done", what="the supervisor to be ready")
    worker = new_agent(env, repo, "which port does the demo take?")
    with (
        web.ServerProcess(env=env) as server,
        browser.browser_page("chromium", SIZES[size], theme) as page,
        Mcp(env, me.partition("/")[2]) as mcp,
    ):
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        name = cards(env)[me]["name"]
        expect(page.get_by_text(name).first).to_be_visible(timeout=SLOW)
        shot(page, f"card-{size}-{theme}")

        worked, said = mcp.call("supervisor_escalate", ref=worker, text=question)
        assert worked and said["escalated"], said
        title = f"{cards(env)[worker]['name']} needs you (supervisor)"
        expect(page.get_by_text(title)).to_be_visible(timeout=SLOW)
        # the toast is the plugin's own title: the model's line is not on the page
        expect(page.get_by_text(question, exact=False)).to_have_count(0)
        shot(page, f"note-{size}-{theme}")

        page.goto(server.url.rstrip("/") + "/app/settings#supervisor")
        part = page.locator('[data-owner="supervisor"]')
        expect(part).to_be_visible()
        for label in (
            "Let the supervisor be started and act",
            "Let it answer agents (else it only asks you)",
            "Answers in an hour, at most",
        ):
            expect(part.get_by_label(label)).to_be_disabled()
        part.scroll_into_view_if_needed()
        shot(page, f"settings-{size}-{theme}")
        browser.assert_clean(watch)
        assert "Traceback" not in server.stderr, server.stderr
