"""Keep a record that is being written and a look at the same file apart.

On Linux a write becomes visible page by page, so another process can see half
a line. Writers and readers here take the lock of the operating system on the
open file first. The lock ends with the file handle, also when the process
dies, so none is ever left behind. Where there is no such lock (Windows, some
network disks) nothing is held, and docs/record-format.md says what can happen.
"""

from __future__ import annotations

import os

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]


def hold_alone(fd: int) -> None:
    """Wait until nobody else holds this file, then hold it until it is closed."""
    _lock(fd, "LOCK_EX")


def end_of_file(fd: int) -> int:
    """The size of the file at a moment when no record is half written."""
    _lock(fd, "LOCK_SH")
    try:
        return os.fstat(fd).st_size
    finally:
        _lock(fd, "LOCK_UN")


def _lock(fd: int, kind: str) -> None:
    if fcntl is None:
        return
    try:
        fcntl.flock(fd, getattr(fcntl, kind))
    except OSError:
        pass  # this disk has no such lock
