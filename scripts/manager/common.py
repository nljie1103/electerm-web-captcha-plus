"""Errors, preconditions, locking and the subprocess runner."""

import fcntl
import os
import re
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

from . import progress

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


# A Docker host's persistence guard holds the deployment's lock while it
# checks a container (up to a probe and a recreation); installer operations
# there wait this long for it instead of failing at once.
GUARD_WAIT_SECONDS = 180


@contextmanager
def operation_lock(path, wait=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + wait
        told = False
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise InstallError(
                        'Another installer operation is active.', 'installer-busy'
                    ) from None
                if not told:
                    from . import messages

                    messages.say(
                        'Waiting for another operation on this deployment (installer or '
                        'persistence guard) to finish...',
                        file=sys.stderr,
                        flush=True,
                    )
                    told = True
                time.sleep(1)
        yield
    finally:
        os.close(fd)


def root_command(args):
    """args without a leading sudo when already root (a Docker host administered as
    root, or the host agent), so hosts without sudo work too."""
    args = [str(a) for a in args]
    if args and args[0] in ('sudo', '/usr/bin/sudo') and os.geteuid() == 0:
        args = args[1:]
        while args and args[0] in ('-k', '-n'):
            args = args[1:]
        if args and args[0] == '--':
            args = args[1:]
    return args


def run(*args, cwd=None, capture=False, env=None):
    """Runs a program; raises CalledProcessError when it fails. What it prints
    goes to the operation log of a quiet run (progress.py)."""
    args = root_command(args)
    if os.environ.get('CAPTCHA_PLUS_VERBOSE') == '1':
        # The menu's --verbose: commands without secret-looking values.
        shown = ' '.join(
            re.sub(r'(?i)((?:pass|token|secret|key)[a-z_]*=)\S+', r'\1[redacted]', a) for a in args
        )
        print('+ ' + shown, file=sys.stderr, flush=True)
    if progress.quiet():
        result = progress.run(args, cwd=cwd, capture=capture, env=env)
        if result.returncode:
            raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout)
        return result.stdout
    return subprocess.run(
        [str(a) for a in args],
        cwd=cwd,
        env=env,
        check=True,
        text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def succeeds(*args, cwd=None):
    """run(), for a program that may fail: whether it did not."""
    try:
        run(*args, cwd=cwd)
        return True
    except (subprocess.CalledProcessError, OSError):
        progress.forget()
        return False


class RootEntry(NamedTuple):
    kind: str  # 'f' a file, 'l' a link, anything else
    uid: int
    mode: int
    hidden: bool  # only root may look into its directory


def root_entry(path):
    """What is at path in a directory of root such as /etc/sudoers.d, or None.

    RHEL and some Ubuntu images close that directory to everyone but root;
    there the administrator's own sudo looks.
    """
    try:
        st = path.lstat()
    except FileNotFoundError:
        return None
    except PermissionError:
        found = run(
            'sudo', 'find', path.parent, '-mindepth', '1', '-maxdepth', '1',
            '-name', path.name, '-printf', '%y %U %m\\n', capture=True,
        ).split()  # fmt: skip
        return RootEntry(found[0], int(found[1]), int(found[2], 8), True) if found else None
    kind = 'l' if stat.S_ISLNK(st.st_mode) else 'f' if stat.S_ISREG(st.st_mode) else '?'
    return RootEntry(kind, st.st_uid, stat.S_IMODE(st.st_mode), False)
