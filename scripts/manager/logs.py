"""The log viewer: six sources, bounded or followed, always redacted.

Every line passes redaction.redact() before it is shown, also while a log is
followed. Online updates and Nginx repairs run in the same host service;
their logs are the lines between the job boundaries the service writes
([job] update start … end), so one never shows the other's output.
"""

import contextlib
import re
import subprocess
from pathlib import Path

from . import command, common
from .redaction import redact
from .target import UNITS

SOURCES = ('installer', 'service', 'agent', 'update', 'repair', 'tianai')
MAX_LINES = 10000
# How much of a shared journal is searched for the lines of one source.
SEARCH_LINES = 20000
JOB = re.compile(r'\[job\] (update|repair-ip) (start|end)')
# Releases before v0.14.2 wrote no job markers, only the failure and its code.
REPAIR_CODES = (
    r'(?:repair-|host-config-|helper-|env-update-|service-restart-|proxy-proof-|proof-|rollback-'
    r'|nginx-|site-)'
)
OLD_FAILURE = {
    'update': re.compile(rf'Online update failed: |Host job failed: (?!{REPAIR_CODES})'),
    'repair': re.compile(rf'Proxy repair|Repair check failed|Host job failed: {REPAIR_CODES}'),
}
TIANAI = re.compile(r'tianai|天爱|\bjava\b', re.I)
REPAIR_ACTIONS = (
    'authorize-repair',
    'repair-ip',
    'revoke-web-repair',
    'revoke-repair',
    'verify-proxy',
)


class JobLines:
    """Keeps the lines of one kind of job; stateful, so it also works on a stream."""

    def __init__(self, kind):
        self.kind = {'update': 'update', 'repair': 'repair-ip'}[kind]
        self.old = OLD_FAILURE[kind]
        self.inside = False

    def __call__(self, line):
        match = JOB.search(line)
        if match:
            mine = match.group(1) == self.kind
            self.inside = mine and match.group(2) == 'start'
            return mine
        return self.inside or bool(self.old.search(line))


def host_unit(target):
    """The host service of a deployment (agent or task service), or None."""
    import provision_updater

    if target.kind == 'docker' and target.service:
        names = [
            provision_updater.docker_agent_name(target.path.resolve(), target.service),
            provision_updater.unit_name('docker', target.path.resolve(), target.service),
        ]
    elif target.kind == 'source' and target.unit:
        names = [provision_updater.unit_name('source', target.path, target.unit)]
    else:
        names = []
    return next((n for n in names if (UNITS / n).exists()), None)


def files(actions=None):
    """The menu's operation logs, oldest first; only those of the given actions."""
    folder = command.STATE / 'logs'
    if not folder.is_dir():
        return []
    found = sorted(folder.glob('*.log'))
    if actions is None:
        return found
    return [p for p in found if any(p.stem.endswith('-' + a) for a in actions)]


def service_command(target, lines, follow):
    if target.kind == 'docker':
        return target.compose_cmd() + ['logs', '--tail', str(lines)] + (['-f'] if follow else [])
    if not target.unit:
        return None
    return journal(target.unit, lines, follow)


def journal(unit, lines, follow):
    return ['journalctl', '-u', unit, '-n', str(lines), '--no-pager'] + (['-f'] if follow else [])


def source(target, name, lines, follow):
    """(command, filter or None) that shows a log, or None when there is none.

    lines counts what is shown: with a filter the command reads more, and
    view() keeps the last ones.
    """
    if name == 'installer':
        found = files()
        return (tail(found[-1], lines, follow), None) if found else None
    if name == 'service':
        cmd = service_command(target, lines, follow)
        return (cmd, None) if cmd else None
    if name == 'tianai':
        cmd = service_command(target, SEARCH_LINES, follow)
        return (cmd, TIANAI.search) if cmd else None
    unit = host_unit(target)
    if name == 'agent':
        return (journal(unit, lines, follow), None) if unit else None
    if name == 'repair':
        # Repairs started in this terminal are in the operation logs.
        found = files(REPAIR_ACTIONS)
        if unit is None or (
            found and not follow and newest_repair(unit) < found[-1].stat().st_mtime
        ):
            return (tail(found[-1], lines, follow), None) if found else None
    if unit is None:
        return None
    return journal(unit, SEARCH_LINES, follow), JobLines(name)


def newest_repair(unit):
    """When the host service last wrote a repair boundary (0 when never)."""
    try:
        out = subprocess.run(
            common.root_command(
                [
                    'journalctl',
                    '-u',
                    unit,
                    '-n',
                    str(SEARCH_LINES),
                    '--no-pager',
                    '-o',
                    'short-unix',
                ]
            ),
            capture_output=True,
            text=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    times = [line.split(' ', 1)[0] for line in out.splitlines() if '[job] repair-ip' in line]
    with contextlib.suppress(ValueError, IndexError):
        return float(times[-1])
    return 0


def tail(path, lines, follow):
    return ['tail', '-n', str(lines)] + (['-f'] if follow else []) + [str(Path(path))]


def view(write, cmd, keep=None, lines=None, follow=False):
    """Run a log command and write its lines, redacted one by one.

    Returns (lines shown, exit code). Ctrl+C ends a followed log and returns
    normally; the reading process never outlives the call.
    """
    try:
        process = subprocess.Popen(
            common.root_command(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors='replace',
            start_new_session=True,
        )
    except OSError as exc:
        raise common.InstallError(f'{cmd[0]}: {exc.strerror or type(exc).__name__}') from None
    shown, held = 0, []
    try:
        for line in process.stdout:
            if keep is not None and not keep(line):
                continue
            if keep is not None and not follow:
                held.append(line)
                del held[: -(lines or MAX_LINES)]
                continue
            write(redact(line))
            shown += 1
        for line in held:
            write(redact(line))
        return shown + len(held), process.wait()
    except KeyboardInterrupt:
        return shown, 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        process.stdout.close()
