"""Text of agents, projects and other machines, made fit for a terminal and for a model."""

from __future__ import annotations

import unicodedata
from typing import Any

from agentctl_core.kernel import redact
from agentctl_core.kernel.text import strip_ansi

_BREAKS = str.maketrans("\n\r\t", "   ")
# control, format (the direction controls and the invisible tag characters), surrogate, and the
# line and paragraph separators
_DROPPED = ("Cc", "Cf", "Cs", "Zl", "Zp")


def _strip(text: str, keep: str = "") -> str:
    return "".join(c for c in text if c in keep or unicodedata.category(c) not in _DROPPED)


def _cut(text: str, n: int | None) -> str:
    return text if n is None or len(text) <= n else text[: max(n - 1, 0)] + "…"


def clean(value: Any, n: int | None = None) -> str:
    """One line without escape sequences, control or direction characters, at most `n` long."""
    text = _strip(strip_ansi(str(value or "")).translate(_BREAKS))
    text = " ".join(part for part in text.split(" ") if part)
    return _cut(text, n)


def one_line(value: Any, n: int) -> str:
    """`clean` of the value without secrets."""
    return _cut(redact.text(clean(value)), n)


def block(value: str, n: int) -> str:
    """Text of several lines, cleaned and without secrets, at most `n` long."""
    text = strip_ansi(value.replace("\r\n", "\n").replace("\r", "\n"))
    return _cut(redact.text(_strip(text, "\n\t")), n)


def pieces(text: str, size: int = 1900) -> list[str]:
    """`text` in parts of at most `size` characters, cut after a line where one ends. A tool result
    caps every single string (core keeps 2000 characters of each)."""
    found: list[str] = []
    while len(text) > size:
        at = text.rfind("\n", 0, size) + 1 or size
        found.append(text[:at])
        text = text[at:]
    return [*found, text] if text else found
