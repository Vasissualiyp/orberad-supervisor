"""Reading a file somebody else may have made: a regular file only, and only so much of it."""

from __future__ import annotations

import os
import stat
from pathlib import Path

_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC
_FOLDER = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def read_bounded(path: Path, limit: int) -> str | None:
    """Up to `limit` characters of a regular file; None when there is no such readable file. A
    pipe does not block and a device is not read."""
    try:
        fd = os.open(path, _FILE)
    except (OSError, ValueError):
        return None
    return _take(fd, limit)


def read_exactly(path: Path, limit: int) -> str | None:
    """`read_bounded` of a path that was resolved: no part of it may be a link now, so that a
    directory swapped for one since then leads nowhere."""
    folder = None
    try:
        folder = os.open(path.anchor, _FOLDER)
        for part in path.parts[1:-1]:
            below = os.open(part, _FOLDER, dir_fd=folder)
            os.close(folder)
            folder = below
        fd = os.open(path.name, _FILE | os.O_NOFOLLOW, dir_fd=folder)
    except (OSError, ValueError):
        return None
    finally:
        if folder is not None:
            os.close(folder)
    return _take(fd, limit)


def _take(fd: int, limit: int) -> str | None:
    """The text of the open file, which is closed."""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = bytearray()
        while len(data) < limit * 4:  # the longest a character is in UTF-8
            part = os.read(fd, limit * 4 - len(data))
            if not part:
                break
            data += part
    except OSError:
        return None
    finally:
        os.close(fd)
    return data.decode("utf-8", "replace")[:limit]
