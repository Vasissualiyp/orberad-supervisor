"""Stands in for the triage plugin in the tests: the flags are what `flags.json` in its state
says, so that a test sets them for any process. Written for this repository."""

from __future__ import annotations

import json


class Flags:
    def __init__(self, paths) -> None:
        self.file = paths.plugin_state_dir / "triage" / "flags.json"

    def flags(self) -> dict:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}


class _Contributor:
    id = owner = "triage"

    def register(self, api) -> None:
        api.services.provide("triage.flags", Flags(api.paths), version="1.0")


contributor = _Contributor()
