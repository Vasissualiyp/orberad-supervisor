"""Core's fake agent under a second kind that has the cap "read_only": the supervisor is only
started on such a harness. No model and no tool is behind it."""

from __future__ import annotations

from agentctl_core.harness.fake import Fake


class ReadFake(Fake):
    id = "readfake"
    label = "Fake agent with reading tools"
    caps = Fake.caps | {"read_only"}


class _Contributor:
    id = owner = "readfake"

    def register(self, api) -> None:
        api.points.contribute("core.harnesses", ReadFake())


contributor = _Contributor()
