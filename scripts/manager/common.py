"""Errors, preconditions, locking and the subprocess runner."""

import fcntl
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

# The extension checkout this code runs from (scripts/manager/ -> root).
ROOT = Path(__file__).resolve().parents[2]


class InstallError(Exception):
    """Installer failure with an optional fixed code (see job_errors.py)."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def require(condition, message):
    if not condition:
        raise InstallError(message)


@contextmanager
def operation_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise InstallError('Another installer operation is active.', 'installer-busy') from None
        yield
    finally:
        os.close(fd)


def run(*args, cwd=None, capture=False, env=None):
    return subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout
