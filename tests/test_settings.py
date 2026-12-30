"""What the settings are, and that only the config files decide them."""

from __future__ import annotations

from pathlib import Path

import pytest

from orberad_supervisor import settings
from orberad_supervisor.settings import Settings


def test_everything_is_off_without_a_file(rt):
    s = settings.in_force()
    assert (s.enabled, s.reply, s.kind, s.host, s.model) == (False, False, "", "", "")
    assert (s.replies_per_hour, s.escalations_per_hour, s.starts_per_hour) == (20, 10, 3)
    assert s.reply_projects == []


@pytest.mark.parametrize(
    ("name", "value", "kept"),
    [
        ("kind", "-x", ""),
        ("kind", "codex", "codex"),
        ("host", "two words", ""),
        ("host", "box2.lan", "box2.lan"),
        ("model", "--foo", ""),
        ("model", "small-model", "small-model"),
        ("enabled", "yes", False),
        ("reply", 1, False),
        ("replies_per_hour", 900, 200),
        ("escalations_per_hour", -3, 0),
        ("starts_per_hour", "3", 0),
        ("replies_per_hour", True, 0),
        ("reply_projects", "kite", None),
        ("reply_projects", [1], None),
        ("reply_projects", ["ki*"], ["ki*"]),
    ],
)
def test_a_wrong_value_never_allows_more(name, value, kept):
    assert settings.clean_value(name, value) == kept


def test_the_files_are_read_again_every_time(rt, configure):
    configure(reply=True, replies_per_hour=4)
    assert settings.in_force().replies_per_hour == 4
    configure(enabled=False)
    assert settings.in_force() == Settings()


def test_a_config_that_cannot_be_read_turns_everything_off(rt, configure):
    configure(reply=True)
    (rt.paths.config_dir / "config.toml").write_text("[plugins.supervisor\n")
    s = settings.in_force()
    assert not s.enabled and not s.reply
    assert (s.replies_per_hour, s.escalations_per_hour, s.starts_per_hour) == (0, 0, 0)


def test_the_web_page_is_given_no_way(rt):
    (rt.paths.state_dir / "settings.json").write_text(
        '{"v": 1, "rev": 1, "items": {"supervisor": {"enabled": true, "reply": true}}}'
    )
    assert settings.in_force() == Settings()
    assert all(rule["x-file-only"] for rule in settings.SCHEMA["properties"].values())
    assert set(settings.SCHEMA["properties"]) == set(Settings.__dataclass_fields__)


def test_where_the_policy_is(rt, tmp_path):
    default = rt.paths.config_dir / "supervisor" / "policy.md"
    assert settings.policy_path(Settings()) == default
    home = {"HOME": str(tmp_path)}
    assert settings.policy_path(Settings(policy_file="~/p.md"), home) == tmp_path / "p.md"
    assert settings.policy_path(Settings(policy_file="~/p.md"), {}) is None
    assert (
        settings.policy_path(Settings(policy_file="rules.md")) == rt.paths.config_dir / "rules.md"
    )
    assert settings.policy_path(Settings(policy_file="/srv/p.md")) == Path("/srv/p.md")
    assert settings.home_dir() == rt.paths.plugin_state_dir / "supervisor" / "home"


def test_the_default_kind_is_cores(rt):
    assert settings.default_kind() == "claude"
    rt.paths.config_d.mkdir(parents=True, exist_ok=True)
    (rt.paths.config_d / "a.toml").write_text('[agents]\ndefault_kind = "fake"\n')
    assert settings.default_kind() == "fake"
