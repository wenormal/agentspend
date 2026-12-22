"""Keep a record that is being written and a look at the same file apart.

On Linux a write becomes visible page by page, so another process can see half
a line. Writers and readers here first take the lock of the operating system
on the open file, for one short step.

The lock is a help, never a gate. Whoever does not get it within WAIT seconds
goes on without it, and so does everybody on a disk or a system that has no
such lock. docs/record-format.md says what can happen then.
"""

from __future__ import annotations

import contextlib
import os
import time
from typing import Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

WAIT = 1.0


@contextlib.contextmanager
def held(fd: int, alone: bool) -> Iterator[None]:
    """Hold this open file for a short step, alone or together with readers."""
    taken = fcntl is not None and _take(fd, fcntl.LOCK_EX if alone else fcntl.LOCK_SH)
    try:
        yield
    finally:
        if taken:
            # Closing is not enough: a process forked in between has a copy of
            # the handle and would keep the lock for as long as it lives.
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)


def end_of_file(fd: int) -> int | None:
    """Where a file just opened ends, at a moment when no record is half written.

    None: this disk gives every file the size 0, so it does not say.
    """
    with held(fd, alone=False):
        size = os.fstat(fd).st_size
        if size == 0 and os.read(fd, 1):
            os.lseek(fd, 0, os.SEEK_SET)
            return None
        return size


def _take(fd: int, kind: int) -> bool:
    """Try until somebody else gives the lock back, at most WAIT seconds."""
    give_up = time.monotonic() + WAIT
    pause = 0.0005
    while True:
        try:
            fcntl.flock(fd, kind | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= give_up:
                return False
            time.sleep(pause)
            pause = min(2 * pause, 0.02)
        except OSError:  # this disk has no such lock
            return False
