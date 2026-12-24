"""Keeps a source deployment's CAPTCHA Plus registration across restarts and rebuilds.

The host loads CAPTCHA Plus from its config.js, which upstream git does not
track, so updates and rebuilds keep it. A systemd drop-in for the host's
service adds two checks to every start (as the service user):

  ExecStartPre   manage-host.js ensure: restores a missing config.js (for
                 example after a fresh clone into the same directory) and
                 refuses to start a host that would not enforce CAPTCHA Plus
                 or whose config.js no longer loads it
  ExecStartPost  manage-host.js verify: CAPTCHA Plus must answer on its
                 management route, otherwise the start fails

So the service runs with CAPTCHA Plus or not at all. Uninstall removes the
drop-in before the service starts again.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import common

NAME = '50-captcha-plus.conf'
MARK = '# Managed by Electerm Web CAPTCHA Plus: the service starts only with CAPTCHA Plus'


def path(unit):
    return Path('/etc/systemd/system') / (unit + '.d') / NAME


def quote(value):
    value = str(value)
    common.require(
        not any(ord(c) < 32 or ord(c) == 127 for c in value), 'Unsupported systemd argument'
    )
    return (
        '"'
        + value.replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$')
        + '"'
    )


def node():
    found = shutil.which('node')
    common.require(found, 'node not found')
    return Path(found).resolve()


def render(host, destination, binary=None):
    script = Path(destination) / 'scripts/manage-host.js'
    binary = binary or node()
    return (
        MARK
        + '\n[Service]\n'
        + f'ExecStartPre={quote(binary)} {quote(script)} ensure {quote(host)}\n'
        + f'ExecStartPost={quote(binary)} {quote(script)} verify {quote(host)}\n'
    )


# Runs manage-host.js as the service user and nothing else (no '+' or '!').
OWN = re.compile(
    re.escape(MARK)
    + r'\n\[Service\]\n'
    + ''.join(
        rf'{key}="[^"\n]+" "[^"\n]+/scripts/manage-host\.js" {action} "[^"\n]+"\n'
        for key, action in (('ExecStartPre', 'ensure'), ('ExecStartPost', 'verify'))
    )
)


def current(unit):
    """The installed drop-in text, None when absent; refuses one the installer did not write."""
    target = path(unit)
    if not target.exists() and not target.is_symlink():
        return None
    common.require(
        target.is_file() and not target.is_symlink() and target.stat().st_uid == 0,
        'Unexpected file at ' + str(target),
    )
    text = target.read_text()
    common.require(
        text.startswith(MARK + '\n'), 'Existing custom drop-in preserved: ' + str(target)
    )
    return text


def state(unit, host, destination):
    """'absent', 'current' or 'stale' (written for another path or node)."""
    text = current(unit)
    if text is None:
        return 'absent'
    return 'current' if text == render(host, destination) else 'stale'


def sudo(*args):
    return common.run(*common.root_command(['sudo', *args]))


def install(unit, content):
    target = path(unit)
    with tempfile.TemporaryDirectory(prefix='captcha-plus-dropin-') as work:
        candidate = Path(work) / NAME
        candidate.write_text(content)
        candidate.chmod(0o644)
        sudo('install', '-d', '-o', 'root', '-g', 'root', '-m', '0755', target.parent)
        sudo('install', '-o', 'root', '-g', 'root', '-m', '0644', candidate, target)
    sudo('systemctl', 'daemon-reload')


def remove(unit):
    target = path(unit)
    if current(unit) is None:
        return False
    sudo('rm', '-f', '--', target)
    subprocess.run(
        common.root_command(['sudo', 'rmdir', '--ignore-fail-on-non-empty', str(target.parent)]),
        check=False,
    )
    sudo('systemctl', 'daemon-reload')
    return True


def ensure(unit, host, destination):
    """Install or refresh the drop-in. Returns what to restore on rollback:
    ('keep', None), ('remove', None) or ('restore', previous text)."""
    previous = current(unit)
    content = render(host, destination)
    if previous == content:
        return 'keep', None
    common.require(
        os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1',
        'The startup guard ('
        + str(path(unit))
        + ') needs root; run the installer once in a terminal',
    )
    install(unit, content)
    return ('remove', None) if previous is None else ('restore', previous)


def undo(unit, step):
    action, previous = step
    if action == 'remove':
        remove(unit)
    elif action == 'restore':
        install(unit, previous)
