"""The plugin passes core's check, and is skipped without triage."""

from __future__ import annotations

from agentctl_core.plugins import loader
from agentctl_core.testing import plugins

from conftest import STAND_INS, TREE

TRIAGE = STAND_INS / "triage"


def test_cores_check_of_the_manifest_and_the_boot():
    booted = plugins.boot_with([TRIAGE, TREE])
    for name in ("triage", "supervisor"):
        assert plugins.report_of(booted, name).status == "ok"


def test_without_triage_it_is_left_out():
    booted = plugins.boot_with([TREE])
    assert "supervisor" not in {entry.owner for entry in booted.report}
    (found,) = [p for p in loader.last().found if p.id == "supervisor"]
    assert found.state == "blocked" and "requires triage" in found.reason
