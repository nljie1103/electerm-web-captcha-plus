#!/usr/bin/env python3
"""Opt-in host-side updater. Never executes commands or paths supplied by the web UI."""

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

# Sibling modules resolve the same way when run as a script or loaded by path.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import CODES, EXIT_HEALTH_CHECK, EXIT_INSTALLER_BUSY, JobError, failing_as
from manager import git_fetch, signature

REPO = 'https://github.com/nljie1103/electerm-web-captcha-plus.git'
RELEASE = 'https://api.github.com/repos/nljie1103/electerm-web-captcha-plus/releases/latest'
TAG = re.compile(r'v(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\Z')
# A published request has exactly one link; a second link older than this
# means the publisher stopped between link and unlink (never processed).
STALE_REQUEST_SECONDS = 30
# Successful helper probes are cached longer than failed ones; a changed plan
# file always triggers a fresh probe.
PROBE_TTL_OK = 600
PROBE_TTL_FAILED = 120
# The helper answered, so it is authorized, but Nginx could not be verified just
# then, for example because it was being restarted: asked again soon.
PROBE_TTL_HELPER = 15


def version_tuple(tag):
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise ValueError('Invalid stable release tag')
    return tuple(map(int, match.groups()))


def private_dir(path):
    s = path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise ValueError('Private directory owned by agent user required')


# settings/update-queue.js reads no more than this: room for the 16 domains a
# repair can have, whatever the length of their names.
STATUS_BYTES = 16384


def read_private(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(s.st_mode)
            or s.st_uid != os.getuid()
            or s.st_nlink != 1
            or s.st_mode & 0o077
            or s.st_size > STATUS_BYTES
        ):
            raise ValueError('Invalid request file')
        return json.loads(f.read(STATUS_BYTES + 1))


def status_text(status):
    """The status as JSON within STATUS_BYTES: with very many or long domain
    names the state of each site gives way first, then the list of names."""
    for left_out in ((), ('proof',), ('proof', 'repairDomains')):
        text = json.dumps({k: v for k, v in status.items() if k not in left_out})
        if len(text.encode()) <= STATUS_BYTES:
            break
    return text


def write_status(
    queue,
    state,
    tag=None,
    phase=None,
    error=None,
    operation=None,
    repair_domain=None,
    error_code=None,
    notice=None,
    extra=None,
):
    text = status_text(
        {
            'state': state,
            'tag': tag,
            'updatedAt': int(time.time() * 1000),
            'phase': phase,
            'error': error,
            'errorCode': error_code,
            'operation': operation,
            'repairDomain': repair_domain,
            'notice': notice,
            **(extra or {}),
        }
    )
    fd, name = tempfile.mkstemp(prefix='.status-', dir=queue)
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
        os.replace(name, queue / 'status.json')
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)


def not_repaired(result):
    """[[domain, code]] a finished repair left as they were, for the status file,
    which the console reads up to a fixed size."""
    refused = result.get('refused', ()) if isinstance(result, dict) else ()
    return [list(item) for item in refused][:16]


def _asked(request, attempts=3):
    """The answer of GitHub's API; asked again for what may pass by itself."""
    for number in range(1, attempts + 1):
        try:
            return urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as exc:
            if number == attempts or exc.code < 500:
                raise
        except (urllib.error.URLError, OSError):
            if number == attempts:
                raise
        time.sleep(2 * number)


def latest_stable():
    request = urllib.request.Request(
        RELEASE,
        headers={
            'Accept': 'application/vnd.github+json',
            'User-Agent': 'Electerm-Web-CAPTCHA-Plus-agent',
        },
    )
    with _asked(request) as response:
        if response.geturl() != RELEASE:
            raise ValueError('Unexpected release URL')
        payload = response.read(1024 * 1024 + 1)
        if len(payload) > 1024 * 1024:
            raise ValueError('Release response too large')
        data = json.loads(payload)
    if data.get('draft') is not False or data.get('prerelease') is not False:
        raise ValueError('Not a stable release')
    version_tuple(data.get('tag_name'))
    return data['tag_name']


def backup_settings(settings):
    # SQLite online backup includes committed changes without copying live WAL files.
    # The host administrator is still responsible for backing up all Electerm data.
    backup_root = settings / 'update-backups'
    backup_root.mkdir(mode=0o700, exist_ok=True)
    private_dir(backup_root)
    target = Path(tempfile.mkdtemp(prefix='before-', dir=backup_root))
    key = settings / 'settings.key'
    db = settings / 'settings.sqlite'
    for path in (key, db):
        s = path.lstat()
        if (
            not stat.S_ISREG(s.st_mode)
            or s.st_uid != os.getuid()
            or s.st_nlink != 1
            or s.st_mode & 0o077
        ):
            raise ValueError('Private settings files required')
    shutil.copyfile(key, target / 'settings.key')
    (target / 'settings.key').chmod(0o600)
    with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as source:
        with contextlib.closing(sqlite3.connect(target / 'settings.sqlite')) as destination:
            source.backup(destination)
    (target / 'settings.sqlite').chmod(0o600)
    return target


def plan(args):
    if args.host:
        if (
            not args.systemd
            or not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', args.systemd)
            or args.systemd.startswith('-')
        ):
            raise ValueError('Source online updates require an explicit systemd service')
        if args.compose_file or args.service or args.project_name:
            raise ValueError('Choose source or Compose, not both')
        host = Path(args.host).resolve(strict=True)
        destination = (
            Path(args.extension_dir).expanduser().absolute()
            if args.extension_dir
            else host.parent / 'electerm-web-captcha-plus-installed'
        )
        command = [
            'source',
            'upgrade',
            '--host',
            str(host),
            '--systemd',
            args.systemd,
            '--extension-dir',
            str(destination),
        ]
    else:
        if (
            not args.compose_file
            or not args.service
            or not re.fullmatch(r'[A-Za-z0-9_-]+', args.service)
            or args.systemd
            or args.extension_dir
        ):
            raise ValueError('Compose online updates require a file and explicit service')
        compose = Path(args.compose_file).resolve(strict=True)
        destination = compose.parent / ('.captcha-plus-' + args.service) / 'extension'
        command = ['docker', 'upgrade', '--compose-file', str(compose), '--service', args.service]
        if args.project_name:
            if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', args.project_name):
                raise ValueError('Invalid project name')
            command += ['--project-name', args.project_name]
    if not (destination / '.captcha-plus-managed').is_file() or destination.is_symlink():
        raise ValueError('Installer-managed extension required')
    if args.tianai:
        command += ['--tianai']
    return destination, command


def installed_tag(destination):
    return 'v' + json.loads((destination / 'package.json').read_text())['version']


def run_installer(repo, command, env):
    result = subprocess.run(
        ['bash', str(repo / 'install.sh'), *command], env=env, stdin=subprocess.DEVNULL
    )
    if result.returncode == EXIT_INSTALLER_BUSY:
        raise JobError('installer-busy')
    if result.returncode == EXIT_HEALTH_CHECK:
        raise JobError('health-check-failed')
    if result.returncode:
        raise JobError('install-failed')


def upgrade(tag, settings, destination, command, progress=lambda phase: None, keep=None):
    progress('checking')
    with failing_as('release-unavailable'):
        latest = latest_stable()
    if tag != latest or version_tuple(tag) <= version_tuple(installed_tag(destination)):
        raise JobError('not-newest-stable')
    progress('backup')
    with failing_as('backup-failed'):
        backup_settings(settings)
    progress('download')
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'CAPTCHA_PLUS_NONINTERACTIVE': '1'}
    with tempfile.TemporaryDirectory(prefix='captcha-plus-update-') as work:
        repo = Path(work) / 'repo'
        with failing_as('download-failed'):
            subprocess.run(['git', 'init', '--quiet', str(repo)], check=True, env=env)
            git_fetch.fetch_tag(repo, REPO, tag, env=env)
        # Before anything of the release runs: signed with the key this
        # installed release trusts, for exactly this version.
        with failing_as('release-signature'):
            commit = signature.verify_release(repo, tag, env=env)
        with failing_as('download-failed'):
            subprocess.run(
                [
                    'git',
                    '-C',
                    str(repo),
                    '-c',
                    'advice.detachedHead=false',
                    'checkout',
                    '--quiet',
                    '--detach',
                    commit,
                ],
                check=True,
                env=env,
                stdin=subprocess.DEVNULL,
            )
        if installed_tag(repo) != tag:
            raise JobError('version-mismatch')
        progress('install')
        run_installer(repo, command, env)
        progress('health')
        if installed_tag(destination) != tag:
            raise JobError('version-mismatch')
        if command[0] == 'source':
            with failing_as('service-inactive'):
                subprocess.run(
                    ['systemctl', 'is-active', '--quiet', command[command.index('--systemd') + 1]],
                    check=True,
                )
    # Only a verified upgrade may retire older settings backups.
    prune_settings_backups(settings, keep_count() if keep is None else keep)


def keep_count():
    raw = os.environ.get('CAPTCHA_PLUS_KEEP_BACKUPS', '2')
    return int(raw) if raw.isdecimal() and 1 <= int(raw) <= 20 else 2


def prune_settings_backups(settings, keep):
    """Keep the newest `keep` settings backups; never touch anything else."""
    root = settings / 'update-backups'
    try:
        private_dir(root)
    except (OSError, ValueError):
        return
    backups = []
    for entry in root.iterdir():
        s = entry.lstat()
        if entry.name.startswith('before-') and stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid():
            backups.append((s.st_mtime_ns, entry))
    for _, entry in sorted(backups, reverse=True)[max(1, keep) :]:
        shutil.rmtree(entry)


_repair_probe_cache = {}


def probe_helper(helper, pattern):
    """(whether the helper's check passed, its fixed failure code or None).

    No code means that sudo refused: there is no permission. The helper waits
    for another operation (up to its LOCK_WAIT); one that still reports busy
    says nothing about the repair.
    """
    result = subprocess.run(
        ['/usr/bin/sudo', '-k', '-n', '--', str(helper), 'check'],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
    )
    found = pattern.search(result.stderr or '') if result.returncode else None
    return result.returncode == 0, found.group(1) if found else None


def repair_capability(settings, command):
    if command[:2] != ['source', 'upgrade']:
        return None
    try:
        import proxy_config
        from proxy_repair import repair_plan, root_helper

        plan = repair_plan.read_plan(settings)
        helper = root_helper.helper_for(
            Path(command[command.index('--host') + 1]).resolve(),
            command[command.index('--systemd') + 1],
        )
        proxy_config.root_owned(helper)
        if helper.resolve() != helper or root_helper.helper_state(helper) not in (
            'current',
            'compatible',
        ):
            return None
        key = (str(helper), plan['domain'], (settings / 'proxy-repair.json').stat().st_mtime_ns)
        previous = _repair_probe_cache.get(key)
        now = time.monotonic()
        if previous and now - previous[0] < previous[2]:
            return previous[1]
        ok, code = probe_helper(helper, root_helper.HELPER_CODE)
        if code == 'helper-busy':
            return previous[1] if previous else None
        if not ok and (previous is None or previous[1]):
            print('[probe] repair not offered:', code or 'repair-not-authorized', flush=True)
        domain = plan['domain'] if ok else None
        _repair_probe_cache.clear()
        ttl = PROBE_TTL_OK if ok else PROBE_TTL_HELPER if code else PROBE_TTL_FAILED
        _repair_probe_cache[key] = (now, domain, ttl)
        return domain
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError):
        return None
    except Exception:
        # No privileged helper or invalid private plan means no web repair.
        return None


def capabilities(update, repair_domain):
    """What the console may ask this service for, each on its own."""
    return {
        'capabilities': {'update': bool(update), 'repair': 'usable' if repair_domain else 'none'}
    }


def repair_details(settings, command):
    """{'repairDomains', 'helper'}: every domain of the plan and the condition
    of the installed helper (root_helper.helper_condition), for the console."""
    if command[:2] != ['source', 'upgrade'] or not (settings / 'proxy-repair.json').is_file():
        return {}
    try:
        from proxy_repair import repair_plan, root_helper

        helper = root_helper.helper_for(
            Path(command[command.index('--host') + 1]).resolve(),
            command[command.index('--systemd') + 1],
        )
        return {
            'repairDomains': repair_plan.domains(repair_plan.read_plan(settings)),
            'helper': root_helper.helper_condition(helper),
        }
    except Exception:
        return {}


# How long one look at the repaired sites counts (proof_details): shorter
# while something is wrong, so that its end is seen soon.
PROOF_TTL_OK = 180
PROOF_TTL_OTHER = 60
_proof_cache = {}


def proof_details(directory, trust, front=None):
    """{'proof'}: verification.report(), what holds now of every site in front of
    the deployment; for the console, which shows a finished repair as something
    of the past. front(): the hostnames there are now, or None where Nginx
    cannot be read. {} when this cannot be told."""
    try:
        from proxy_repair import verification

        record = verification.load(directory)
        key = json.dumps([verification.digest(trust), record], sort_keys=True)
        at = time.monotonic()
        previous = _proof_cache.get('last')
        if previous and previous[0] == key and at < previous[1]:
            return {'proof': previous[2]}
        asked = verification.standing(trust, record) == 'in-force'
        proof = verification.report(trust, record, present=front() if front and asked else None)
        good = not proof['refused'] and all(item[1] == 'holds' for item in proof['domains'])
        _proof_cache['last'] = (key, at + (PROOF_TTL_OK if good else PROOF_TTL_OTHER), proof)
        return {'proof': proof}
    except Exception:
        return {}


def source_proof(settings, command):
    if command[:2] != ['source', 'upgrade']:
        return {}
    try:
        from manager import nginx_sites, overview, target
        from proxy_repair import env_file

        host = Path(command[command.index('--host') + 1])
        own = target.Target('source', host, command[command.index('--systemd') + 1])
        return proof_details(
            settings,
            env_file.parse_env((host / '.env').read_text()),
            lambda: overview.names_in_front(own, nginx_sites.plain_files),
        )
    except Exception:
        return {}


def finished_now():
    return int(time.time() * 1000)


def job_log(operation, step, detail=''):
    """One journal line per job boundary; the log viewer (manager/logs.py)
    separates online updates from repairs by them. No paths or values."""
    print(f'[job] {operation} {step}' + (' ' + detail if detail else ''), flush=True)


def repair_notice(settings, command):
    """'helper-upgrade-required' while an earlier release's helper is installed."""
    if command[:2] != ['source', 'upgrade'] or not (settings / 'proxy-repair.json').is_file():
        return None
    try:
        from proxy_repair import root_helper

        helper = root_helper.helper_for(
            Path(command[command.index('--host') + 1]).resolve(),
            command[command.index('--systemd') + 1],
        )
        return (
            'helper-upgrade-required'
            if helper.parent.is_dir()
            and root_helper.helper_state(helper) not in ('current', 'compatible')
            else None
        )
    except Exception:
        return None


def recover_interrupted_repair(settings, command):
    """(state, error code) after undoing a repair the previous worker left running,
    or whose undo it could not complete. 'interrupted': it is undone now."""
    try:
        from proxy_repair import web_job

        outcome = web_job.recover_repair(settings, command)
    except JobError as exc:
        return 'failed', exc.code
    except Exception:
        return 'failed', 'rollback-incomplete'
    return ('succeeded', None) if outcome == 'completed' else ('failed', 'interrupted')


def first_reason(directory):
    """Why the repair that is undone now failed, from its record (verification.undone)."""
    from proxy_repair import verification

    found = verification.last_repair(verification.load(directory)) or {}
    return found.get('code') if found.get('code') in CODES else 'interrupted'


def after_interruption(queue, settings, command):
    """(state, error code, operation, notice) of a job the previous worker did not
    finish, or None.

    Never replays one that was interrupted by a crash; an interrupted repair is
    undone before new jobs are accepted. A repair journal without active.json is a
    crash between the two, a repair of the terminal that was interrupted, or one
    whose undo is not complete. When one is running there right now, the journal is
    its own: None.
    """
    active, request = queue / 'active.json', queue / 'request.json'
    claimed = active.exists()
    if not claimed and not (settings / 'proxy-repair-journal.json').exists():
        return None
    repair = not claimed
    with contextlib.suppress(OSError, ValueError, TypeError, AttributeError):
        repair = repair or read_private(request).get('action') == 'repair-ip'
    state, code, notice = 'failed', 'interrupted', None
    if repair:
        state, code = recover_interrupted_repair(settings, command)
        if code == 'interrupted':
            notice, code = 'repair-recovered', first_reason(settings)
        elif code == 'installer-busy':
            if not claimed:
                return None
            # Not looked at, so not known to be undone.
            code = 'rollback-incomplete'
    request.unlink(missing_ok=True)
    active.unlink(missing_ok=True)
    return state, code, 'repair-ip' if repair else 'update', notice


def discard_stale_request(queue):
    # Remove the request and any temporary publication names it was linked
    # from. Only this queue's own private regular files are touched.
    for entry in queue.iterdir():
        if entry.name == 'request.json' or entry.name.startswith('.request-'):
            s = entry.lstat()
            if stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid():
                entry.unlink(missing_ok=True)


def process_request(
    queue,
    settings,
    destination,
    command,
    perform=upgrade,
    repair=None,
    repair_domain=None,
    allow_update=True,
):
    request = queue / 'request.json'
    active = queue / 'active.json'
    if not request.exists():
        return None
    # The publisher atomically links its private file, then removes the temporary name.
    if request.lstat().st_nlink != 1:
        if time.time() - request.lstat().st_mtime < STALE_REQUEST_SECONDS:
            return None
        discard_stale_request(queue)
        write_status(
            queue,
            'failed',
            None,
            'checking',
            'failed-checking',
            None,
            repair_domain,
            'invalid-request',
        )
        return 'failed', None
    # Retain the request until completion so its exclusive publication name
    # also prevents another submission while the worker is running.
    with os.fdopen(
        os.open(active, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'w'
    ) as marker:
        marker.write('running\n')
    tag = None
    operation = None
    stop = threading.Event()
    thread = None
    phase = 'checking'
    error = None
    code = None
    failed_domain = None
    refused = []
    details = {**repair_details(settings, command), **capabilities(allow_update, repair_domain)}
    try:
        with failing_as('invalid-request'):
            job = read_private(request)
        if (
            not isinstance(job, dict)
            or not isinstance(job.get('id'), str)
            or not re.fullmatch(r'[a-f0-9-]{36}', job['id'])
        ):
            raise JobError('invalid-request')
        if set(job) == {'id', 'tag'}:
            tag = job['tag']
            with failing_as('invalid-request'):
                version_tuple(tag)
            operation = 'update'
            job_log(operation, 'start', tag)
            if not allow_update:
                raise JobError('update-not-authorized')
        elif set(job) == {'id', 'action'} and job['action'] == 'repair-ip':
            operation = 'repair-ip'
            job_log(operation, 'start')
            if not repair_domain or command[:2] != ['source', 'upgrade']:
                raise JobError('repair-not-authorized')
        else:
            raise JobError('invalid-request')

        def progress(next_phase):
            nonlocal phase
            phase = next_phase
            write_status(
                queue,
                'running',
                tag,
                phase,
                operation=operation,
                repair_domain=repair_domain,
                extra=details,
            )

        progress('checking')

        def heartbeat():
            while not stop.wait(5):
                write_status(
                    queue,
                    'running',
                    tag,
                    phase,
                    operation=operation,
                    repair_domain=repair_domain,
                    extra=details,
                )

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        if operation == 'repair-ip':
            if repair is None:
                from proxy_repair import web_job

                repair = web_job.repair_job
            refused = not_repaired(repair(settings, destination, command, progress))
        elif perform is upgrade:
            perform(tag, settings, destination, command, progress)
        else:
            perform(tag, settings, destination, command)
        state = 'succeeded'
    except Exception as exc:
        code = exc.code if isinstance(exc, JobError) else 'unexpected'
        cause = exc.__cause__ or exc
        # Journal gets the codes and exception class only; no paths or values.
        first = getattr(cause, 'code', None)
        print(
            'Proxy repair failed:' if operation == 'repair-ip' else 'Online update failed:',
            code,
            type(cause).__name__,
            *([first] if first in CODES and first != code else []),
            flush=True,
        )
        failed_domain = getattr(cause, 'domain', None)
        state = 'failed'
        error = 'failed-' + phase
    finally:
        stop.set()
        if thread:
            thread.join()
        request.unlink(missing_ok=True)
    write_status(
        queue,
        state,
        tag if isinstance(tag, str) and TAG.fullmatch(tag) else None,
        phase,
        error,
        operation,
        repair_domain,
        code,
        extra={
            **details,
            **(source_proof(settings, command) if operation == 'repair-ip' else {}),
            'failedDomain': failed_domain,
            'notRepaired': refused,
            'finishedAt': finished_now(),
        },
    )
    if operation:
        job_log(operation, 'end', state)
    active.unlink(missing_ok=True)
    return state, tag if isinstance(tag, str) and TAG.fullmatch(tag) else None


def main():
    if '--docker-home' in sys.argv[1:]:
        # Root host agent of a Docker deployment (see docker_agent.py).
        import docker_agent

        return docker_agent.main(sys.argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--settings-dir', required=True)
    parser.add_argument('--host')
    parser.add_argument('--systemd')
    parser.add_argument('--extension-dir')
    parser.add_argument('--compose-file')
    parser.add_argument('--service')
    parser.add_argument('--project-name')
    parser.add_argument('--tianai', action='store_true')
    # Written by the installer into the root-owned unit (provision_updater.FLAGS).
    parser.add_argument('--no-update', action='store_true')
    parser.add_argument('--no-repair', action='store_true')
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error('Run the updater as the unprivileged deployment administrator, not root')
    os.umask(0o077)
    os.environ['CAPTCHA_PLUS_NONINTERACTIVE'] = '1'
    settings = Path(args.settings_dir).absolute()
    private_dir(settings)
    destination, command = plan(args)
    queue = settings / 'online-update'
    queue.mkdir(mode=0o700, exist_ok=True)
    private_dir(queue)
    fd = os.open(queue / 'agent.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state, tag = 'idle', None
        phase, error, operation, code = None, None, None, None
        failed_domain, refused, finished = None, [], None
        try:
            last = read_private(queue / 'status.json')
            if last.get('state') in ('succeeded', 'failed'):
                state, tag = last['state'], last.get('tag')
                failed_domain, refused = last.get('failedDomain'), last.get('notRepaired') or []
                finished = last.get('finishedAt')
                phase, error, operation, code = (
                    last.get('phase'),
                    last.get('error'),
                    last.get('operation'),
                    last.get('errorCode'),
                )
        except (OSError, ValueError, TypeError):
            pass
        notice = None
        ended = after_interruption(queue, settings, command)
        if ended:
            state, code, operation, notice = ended
            error = None if state == 'succeeded' else 'interrupted'
            failed_domain, refused, finished = None, [], finished_now()
            tag = None
            phase = None
        while True:
            domain = None if args.no_repair else repair_capability(settings, command)
            write_status(
                queue,
                state,
                tag,
                phase,
                error,
                operation,
                domain,
                code,
                notice or (None if args.no_repair else repair_notice(settings, command)),
                {
                    **repair_details(settings, command),
                    **capabilities(not args.no_update, domain),
                    **source_proof(settings, command),
                    'failedDomain': failed_domain,
                    'notRepaired': refused,
                    'finishedAt': finished,
                },
            )
            result = process_request(
                queue,
                settings,
                destination,
                command,
                repair_domain=domain,
                allow_update=not args.no_update,
            )
            if result:
                state, tag = result
                last = read_private(queue / 'status.json')
                phase, error, operation, code = (
                    last.get('phase'),
                    last.get('error'),
                    last.get('operation'),
                    last.get('errorCode'),
                )
                failed_domain = last.get('failedDomain')
                refused = last.get('notRepaired') or []
                finished = last.get('finishedAt')
                notice = None
                _repair_probe_cache.clear()
                if state == 'succeeded' and operation == 'update':
                    # Load the updater shipped with the newly installed release.
                    os.execv(
                        sys.executable,
                        [
                            sys.executable,
                            str(destination / 'scripts/update-agent.py'),
                            *sys.argv[1:],
                        ],
                    )
            time.sleep(3)


if __name__ == '__main__':
    main()
