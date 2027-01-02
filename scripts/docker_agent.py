"""Host agent for a Docker Compose deployment (root, under systemd).

It always guards the registration (persistence): the Compose file keeps the
CAPTCHA Plus mounts, a container that runs without them is killed at once
and recreated from it, and a container in which CAPTCHA Plus does not answer
is stopped rather than left running with the host password alone. It only
ever recreates a container that was created from its own registered Compose
file (the container's Compose labels say which file): a container created
from another file, such as a copy of the deployment in a new directory, is
reported as a conflict and never replaced from this one. It also writes
host/environment.json, which tells the container where the deployment
really lives and whether the local Tianai provider may run there. Container
start events of the service wake the guard immediately (StartWatcher); the
periodic check remains the fallback.

It is also the Docker backend of the online update service
(update-agent.py). It acts only on the one registered Compose service, only
through fixed operations, and only within the capabilities the administrator
granted in the terminal (agent/capabilities.json): 'update' installs the
newest stable release of this extension; 'repair' applies the Nginx proxy
repair for one domain, once, before the grant expires. Neither implies the
other, and neither is needed for the guard.

The console reaches it through queue/, the container's private request
folder. Everything in queue/ is written by the container and treated as
untrusted: the folder is opened once from its root-owned parent, every file
is opened relative to it without following links, and a request is a small
JSON object naming an operation, never a path, URL, command or service.
"""

import argparse
import contextlib
import fcntl
import importlib.util
import json
import os
import re
import secrets
import select
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import CODES, JobError, failing_as  # noqa: E402
from manager import (  # noqa: E402
    common,
    compose_registration,
    docker_host,
    docker_install,
    signature,
)

_spec = importlib.util.spec_from_file_location(
    'update_agent', Path(__file__).resolve().parent / 'update-agent.py'
)
update_agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update_agent)
version_tuple = update_agent.version_tuple
TAG = update_agent.TAG

STALE_REQUEST_SECONDS = 30
REQUEST_ID = re.compile(r'[a-f0-9-]{36}\Z')
SEEN_LIMIT = 64
# Test-only release source: a root-owned local repository and the tag to treat
# as the newest stable release. Read from the agent's own (root-owned unit)
# environment, never from a request.
TEST_REPO = 'CAPTCHA_PLUS_TEST_RELEASE_REPO'
TEST_LATEST = 'CAPTCHA_PLUS_TEST_RELEASE_LATEST'
# The key that signs the test source's tags; the release key never does.
TEST_KEY = 'CAPTCHA_PLUS_TEST_RELEASE_KEY'

BACKUP_SCRIPT = r"""const fs=require('node:fs'),path=require('node:path');
const {DatabaseSync}=require('node:sqlite');
const dir=process.env.CAPTCHA_SETTINGS_DIR||process.env.DB_PATH+'/captcha-plus';
const root=path.join(dir,'update-backups');
fs.mkdirSync(root,{recursive:true,mode:0o700});
const keep=Number(process.argv[2]);
if(process.argv[1]==='prune'){
 const all=fs.readdirSync(root).filter(n=>/^before-[A-Za-z0-9]+$/.test(n))
  .map(n=>[fs.lstatSync(path.join(root,n)),n]).filter(([s])=>s.isDirectory())
  .sort((a,b)=>b[0].mtimeMs-a[0].mtimeMs);
 for(const [,n] of all.slice(Math.max(1,keep)))fs.rmSync(path.join(root,n),{recursive:true});
 process.exit(0)}
const target=fs.mkdtempSync(path.join(root,'before-'));
fs.copyFileSync(path.join(dir,'settings.key'),path.join(target,'settings.key'),fs.constants.COPYFILE_EXCL);
fs.chmodSync(path.join(target,'settings.key'),0o600);
const db=new DatabaseSync(path.join(dir,'settings.sqlite'),{readOnly:true});
db.prepare('VACUUM INTO ?').run(path.join(target,'settings.sqlite'));db.close();
fs.chmodSync(path.join(target,'settings.sqlite'),0o600);
console.log(path.basename(target))"""

VERSION_PROBE = "console.log(require('/opt/electerm-captcha-plus/package.json').version)"


class Queue:
    """The container's request folder, opened without following links.

    The container may be root (the official image is), so anything in the
    folder can be a link, a FIFO or a device node it created: entries are
    examined through O_PATH descriptors and only a small regular file is
    ever opened for reading. The folder itself is opened once from its
    root-owned parent, which the container cannot see.
    """

    def __init__(self, home):
        docker_host.root_dir(home)
        fd = os.open(docker_host.queue_dir(home), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        s = os.fstat(fd)
        if not stat.S_ISDIR(s.st_mode) or s.st_mode & 0o077:
            os.close(fd)
            raise ValueError('Invalid request folder')
        self.fd, self.uid, self.gid = fd, s.st_uid, s.st_gid

    def close(self):
        os.close(self.fd)

    def lstat(self, name):
        try:
            return os.stat(name, dir_fd=self.fd, follow_symlinks=False)
        except FileNotFoundError:
            return None

    def read(self, name):
        path = os.open(name, os.O_PATH | os.O_NOFOLLOW, dir_fd=self.fd)
        try:
            s = os.fstat(path)
            if (
                not stat.S_ISREG(s.st_mode)
                or s.st_uid != self.uid
                or s.st_nlink != 1
                or s.st_mode & 0o077
                or s.st_size > update_agent.STATUS_BYTES
            ):
                raise ValueError('Invalid request file')
            # Reopen exactly the inode just checked.
            fd = os.open(f'/proc/self/fd/{path}', os.O_RDONLY | os.O_NOCTTY)
        finally:
            os.close(path)
        with os.fdopen(fd, 'rb') as f:
            return json.loads(f.read(update_agent.STATUS_BYTES + 1))

    def write(self, name, data):
        temp = '.agent-' + secrets.token_hex(8)
        fd = os.open(
            temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=self.fd
        )
        try:
            with os.fdopen(fd, 'w') as f:
                os.fchown(f.fileno(), self.uid, self.gid)
                f.write(update_agent.status_text(data))
            os.replace(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp, dir_fd=self.fd)

    def unlink(self, name):
        s = self.lstat(name)
        if s is not None and not stat.S_ISDIR(s.st_mode):
            os.unlink(name, dir_fd=self.fd)

    def discard_stale(self):
        for name in os.listdir(self.fd):
            if name == 'request.json' or name.startswith('.request-'):
                self.unlink(name)


class Release:
    """Where releases come from: the project's GitHub repository, or a test source."""

    def __init__(self):
        self.test_repo = os.environ.get(TEST_REPO)
        self.test_latest = os.environ.get(TEST_LATEST)
        self.keys = signature.RELEASE_KEYS
        if self.test_repo or self.test_latest:
            path = Path(self.test_repo or '')
            if not (path.is_absolute() and self.test_latest and TAG.fullmatch(self.test_latest)):
                raise ValueError('Invalid test release source')
            docker_host.root_dir(path)
            self.keys = ((os.environ.get(TEST_KEY, ''), 'v0.0.0', None),)
            print(
                'WARNING: test release source in use; never configure this in production',
                flush=True,
            )

    @property
    def repo(self):
        return self.test_repo or update_agent.REPO

    def latest(self):
        return self.test_latest or update_agent.latest_stable()


def load_state(home):
    raw = docker_host.read_private(docker_host.agent_dir(home) / 'state.json')
    state = json.loads(raw) if raw else {}
    if not isinstance(state, dict):
        state = {}
    state.setdefault('seen', [])
    state.setdefault('releases', {})
    state.setdefault('history', [])
    return state


def save_state(home, state):
    state['seen'] = state['seen'][-SEEN_LIMIT:]
    state['history'] = state['history'][-20:]
    docker_host.atomic_private(docker_host.agent_dir(home) / 'state.json', json.dumps(state))


def git(*args, env):
    return subprocess.run(
        ['git', *args],
        check=True,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    ).stdout


def fetch_release(release, tag, work, state):
    """Check out an exact annotated release tag; return (repo, commit).

    Authenticity rests on the tag's signature (manager/signature.py) with a
    key the installed release trusts. A pin of every tag this host has seen
    additionally refuses a tag that later points elsewhere, even if signed.
    """
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_CONFIG_NOSYSTEM': '1', 'HOME': str(work)}
    repo = Path(work) / 'repo'
    with failing_as('download-failed'):
        git('init', '--quiet', str(repo), env=env)
        git(
            '-C',
            str(repo),
            'fetch',
            '--quiet',
            '--depth',
            '1',
            '--no-tags',
            release.repo,
            'refs/tags/' + tag + ':refs/tags/' + tag,
            env=env,
        )
    with failing_as('release-signature'):
        commit = signature.verify_release(repo, tag, release.keys, env=env)
    with failing_as('release-integrity'):
        pinned = state['releases'].get(tag)
        common.require(pinned in (None, commit), 'Release tag moved since this host last saw it')
    with failing_as('download-failed'):
        git(
            '-C',
            str(repo),
            '-c',
            'advice.detachedHead=false',
            'checkout',
            '--quiet',
            '--detach',
            commit,
            env=env,
        )
    if 'v' + json.loads((repo / 'package.json').read_text())['version'] != tag:
        raise JobError('version-mismatch')
    return repo, commit


def run_installer(repo, command):
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'CAPTCHA_PLUS_NONINTERACTIVE': '1'}
    update_agent.run_installer(repo, command, env)


def verify_update(dep, tag):
    with failing_as('version-mismatch'):
        common.require(dep.installed_tag() == tag, 'Installed version differs')
        common.require(
            'v' + dep.exec('node', '-e', VERSION_PROBE).strip() == tag, 'Running version differs'
        )
    with failing_as('extension-missing'):
        common.require(dep.registration() == 'extension', 'Container runs without the extension')
    with failing_as('health-check-failed'):
        docker_install.check_http(dep.cmd, dep.service, True)


def update_job(dep, release, state, caps, tag, progress):
    progress('checking')
    with failing_as('release-unavailable'):
        latest = release.latest()
    installed = dep.installed_tag()
    if tag != latest or version_tuple(tag) <= version_tuple(installed):
        raise JobError('not-newest-stable')
    if dep.registration() != 'extension':
        raise JobError('extension-missing')
    progress('backup')
    with failing_as('backup-failed'):
        dep.exec('node', '-e', BACKUP_SCRIPT, 'backup')
    progress('download')
    with tempfile.TemporaryDirectory(prefix='update-', dir=docker_host.agent_dir(dep.home)) as work:
        repo, commit = fetch_release(release, tag, work, state)
        state['releases'][tag] = commit
        command = dep.installer_args() + (['--tianai'] if caps['update']['tianai'] else [])
        progress('install')
        run_installer(repo, command)
        progress('health')
        try:
            verify_update(dep, tag)
        except JobError:
            # The installer succeeded but the result is not what was asked
            # for: put the previous release back with the same installer.
            with contextlib.suppress(JobError, OSError, subprocess.SubprocessError):
                run_installer(repo, command + ['--version', installed])
            raise
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        dep.exec('node', '-e', BACKUP_SCRIPT, 'prune', str(update_agent.keep_count()))
    state['history'].append(
        {
            'at': int(time.time()),
            'operation': 'update',
            'from': installed,
            'to': tag,
            'commit': commit,
        }
    )


def repair_details(grant):
    """{'repairDomains', 'helper'}: every domain the helper's plan covers and the
    condition of the installed helper, for the console."""
    if not grant:
        return {}
    from proxy_repair import docker_job, root_helper

    helper = Path(grant['helper'])
    out = {'helper': root_helper.helper_condition(helper)}
    with contextlib.suppress(Exception):
        out['repairDomains'] = docker_job.plan_domains(docker_job.helper_plan(helper))
    return out


def proof_details(home, front=None):
    """What holds now of every site in front of the deployment (update-agent.py)."""
    try:
        text = docker_host.read_host_file(docker_host.trust_file(home))
        trust = docker_host.parse_trust(text) if text else {}
        return update_agent.proof_details(docker_host.agent_dir(home), trust, front)
    except Exception:
        return {}


def status_payload(
    state,
    tag,
    phase,
    error,
    operation,
    code,
    grant,
    caps,
    notice,
    failed_domain=None,
    refused=(),
    finished=None,
    proof=None,
):
    return {
        'state': state,
        'tag': tag if isinstance(tag, str) and TAG.fullmatch(tag) else None,
        'updatedAt': int(time.time() * 1000),
        'phase': phase,
        'error': error,
        'errorCode': code,
        'operation': operation,
        'repairDomain': grant['domain'] if docker_host.grant_state(grant) == 'usable' else None,
        'notice': notice,
        'deployment': 'docker',
        'capabilities': {
            'update': bool(caps.get('update')),
            'repair': docker_host.grant_state(grant),
            'guard': True,
        },
        'failedDomain': failed_domain,
        'notRepaired': list(refused),
        'finishedAt': finished,
        **(proof or {}),
        **repair_details(grant),
    }


def process(queue, dep, release, progress_status, caps):
    """Run one queued request; return (state, tag, operation, phase, error, code, domain,
    refused) or None. domain is the one whose end-to-end check failed, if one did;
    refused are [domain, code] a finished repair left as they were."""
    s = queue.lstat('request.json')
    if s is None:
        return None
    if s.st_nlink != 1:
        if time.time() - s.st_mtime < STALE_REQUEST_SECONDS:
            return None
        queue.discard_stale()
        return 'failed', None, None, 'checking', 'failed-checking', 'invalid-request', None, []
    queue.unlink('active.json')
    marker = os.open(
        'active.json', os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=queue.fd
    )
    with os.fdopen(marker, 'w') as f:
        os.fchown(f.fileno(), queue.uid, queue.gid)
        f.write('running\n')
    state = load_state(dep.home)
    tag = operation = None
    phase, error, code, failed_domain, refused = 'checking', None, None, None, []
    stop = threading.Event()
    thread = None
    try:
        with failing_as('invalid-request'):
            job = queue.read('request.json')
        if (
            not isinstance(job, dict)
            or not isinstance(job.get('id'), str)
            or not REQUEST_ID.fullmatch(job['id'])
        ):
            raise JobError('invalid-request')
        if job['id'] in state['seen']:
            raise JobError('invalid-request')
        state['seen'].append(job['id'])
        save_state(dep.home, state)
        if set(job) == {'id', 'tag'}:
            tag = job['tag']
            with failing_as('invalid-request'):
                version_tuple(tag)
            operation = 'update'
            update_agent.job_log(operation, 'start', tag)
            if not caps.get('update'):
                raise JobError('update-not-authorized')
        elif set(job) == {'id', 'action'} and job['action'] == 'repair-ip':
            operation = 'repair-ip'
            update_agent.job_log(operation, 'start')
            grant = caps.get('repair')
            current = docker_host.grant_state(grant)
            if current != 'usable':
                raise JobError(
                    {'expired': 'repair-expired', 'consumed': 'repair-consumed'}.get(
                        current, 'repair-not-authorized'
                    )
                )
        else:
            raise JobError('invalid-request')

        def progress(next_phase):
            nonlocal phase
            phase = next_phase
            progress_status('running', tag, phase, operation)

        progress('checking')

        def heartbeat():
            while not stop.wait(5):
                progress_status('running', tag, phase, operation)

        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        if operation == 'update':
            update_job(dep, release, state, caps, tag, progress)
        else:
            from proxy_repair import docker_job

            refused = update_agent.not_repaired(
                docker_job.repair(dep, caps['repair'], progress, web=True)
            )
            caps['repair']['consumedAt'] = int(time.time())
            docker_host.save_capabilities(dep.home, caps)
            state['history'].append(
                {
                    'at': int(time.time()),
                    'operation': 'repair-ip',
                    'domain': caps['repair']['domain'],
                }
            )
        save_state(dep.home, state)
        result = 'succeeded'
    except Exception as exc:
        code = exc.code if isinstance(exc, JobError) else 'unexpected'
        cause = exc.__cause__ or exc
        first = getattr(cause, 'code', None)
        also = [first] if first in CODES and first != code else []
        print('Host job failed:', code, type(cause).__name__, *also, flush=True)
        failed_domain = getattr(cause, 'domain', None)
        result = 'failed'
        error = 'failed-' + phase
        with contextlib.suppress(Exception):
            save_state(dep.home, state)
    finally:
        stop.set()
        if thread:
            thread.join()
        queue.unlink('request.json')
    if operation:
        update_agent.job_log(operation, 'end', result)
    return result, tag, operation, phase, error, code, failed_domain, refused


GUARD_SECONDS = 5
# How often the environment record is refreshed when nothing else changed
# (a new container, other mounts or Compose labels refresh it at once).
ENVIRONMENT_SECONDS = 60
# While an installer holds install.lock the guard cannot restore anything, but
# it still ends a container that runs without any CAPTCHA Plus mount, and
# looks again this often until the lock is free.
BUSY_SECONDS = 0.25
# Inside the container: the host must answer and CAPTCHA Plus must refuse its
# management route without a session. exit 0 = serving CAPTCHA Plus, 2 = the
# host answers without it, 1 = no answer in time.
GUARD_PROBE = r"""const port=process.env.PORT||5577;
const base=(process.env.BASE_PATH||'').replace(/\/$/,'');
const url=own+':'+port+base;let without=0;
(async()=>{for(let i=0;i<Number(process.argv[1]);i++){try{
 const root=await fetch(url+'/',{signal:AbortSignal.timeout(1500)});
 if(root.ok){const s=await fetch(url+'/captcha-settings/',{signal:AbortSignal.timeout(1500),redirect:'manual'});
 if(s.status===401||s.status===403)process.exit(0);if(++without>=5)process.exit(2);}
 }catch{}await new Promise(r=>setTimeout(r,1000));}process.exit(1)})()"""


# How many runs in a row may end while they are asked before the guard takes
# it for a container that cannot run CAPTCHA Plus.
UNANSWERED_RUNS = 5


class Guard:
    """Keeps CAPTCHA Plus registered and never leaves the service running without it."""

    def __init__(self, dep):
        self.dep = dep
        self.verified = None
        self.due = 0.0
        self.quiet = set()
        # Killed while an installer held the lock: recreate from the
        # registered Compose file once the lock is free.
        self.pending = False
        self.unanswered = 0
        self.environment_key = None
        self.environment_due = 0.0

    def say(self, key, text):
        """Log a condition once until it changes."""
        if key not in self.quiet:
            print('Persistence guard:', text, flush=True)
            self.quiet.add(key)

    def record(self, action, reason):
        print('Persistence guard:', action, '-', reason, flush=True)
        with contextlib.suppress(Exception):
            state = load_state(self.dep.home)
            state['guard'] = {'at': int(time.time()), 'action': action, 'reason': reason}
            save_state(self.dep.home, state)

    def run(self):
        if time.monotonic() < self.due:
            return
        self.due = time.monotonic() + GUARD_SECONDS
        try:
            with common.operation_lock(self.dep.home / 'install.lock'):
                self.check()
        except common.InstallError as exc:
            if getattr(exc, 'code', None) != 'installer-busy':
                self.say('error:' + str(exc), 'check failed: ' + str(exc))
            else:
                self.due = time.monotonic() + BUSY_SECONDS
                self.end_unprotected()
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.say('error:' + type(exc).__name__, 'check failed: ' + type(exc).__name__)

    def check(self):
        dep = self.dep
        try:
            compose, _ = compose_registration.status(dep.compose, dep.home)
        except FileNotFoundError:
            compose = 'missing'
            self.say('compose-missing', str(dep.compose) + ' is missing')
        else:
            self.quiet.discard('compose-missing')
        if compose == 'absent':
            try:
                compose_registration.register(dep.compose, dep.service, dep.home, dep.project, True)
                compose = 'registered'
                self.record(
                    'restored', 'the CAPTCHA Plus mounts were missing from ' + str(dep.compose)
                )
            except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                self.record('restore-failed', str(exc))
        elif compose == 'edited':
            self.say(
                'compose-edited', 'the CAPTCHA Plus lines in ' + str(dep.compose) + ' were edited'
            )
        info = dep.container()
        if info and docker_host.ownership(info, dep.compose) == 'foreign':
            self.pending = False
            self.foreign(info)
            return
        # Report a later container from another Compose file again.
        self.quiet = {k for k in self.quiet if not k.startswith('foreign:')}
        self.publish_environment(info)
        if not info or not (info.get('State') or {}).get('Running'):
            if self.pending and compose == 'registered':
                self.pending = False
                try:
                    docker_install.recreate(dep.cmd, dep.service)
                    self.probe(dep.container())
                    self.record('recreated', 'the container killed while an installer ran')
                except (
                    common.InstallError,
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    TypeError,
                ):
                    info = dep.container()
                    if info and (info.get('State') or {}).get('Running'):
                        self.stop(info, 'CAPTCHA Plus does not answer in the container')
            return
        self.pending = False
        key = (info.get('Id'), info['State'].get('StartedAt'))
        if key == self.verified:
            return
        current = docker_host.registration(info, dep.home)
        if current != 'extension':
            # It serves sign-in with the host password alone: end that now,
            # before the (slower) recreation stops it gracefully.
            self.kill(info)
            if compose == 'registered':
                try:
                    docker_install.recreate(dep.cmd, dep.service)
                    info = dep.container()
                    self.probe(info)
                    self.record(
                        'recreated', 'the container ran without CAPTCHA Plus (' + current + ')'
                    )
                    return
                except (
                    common.InstallError,
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    TypeError,
                ):
                    info = dep.container() or info
            self.stop(info, 'the container runs without CAPTCHA Plus (' + current + ')')
            return
        try:
            self.probe(info)
        except (
            common.InstallError,
            OSError,
            subprocess.SubprocessError,
            ValueError,
            TypeError,
        ) as exc:
            if getattr(exc, 'code', None) != 'unprotected' and self.ended_meanwhile(key):
                return
            self.stop(info, 'CAPTCHA Plus does not answer in the container')

    def ended_meanwhile(self, key):
        """Whether the run that was asked is over: somebody restarted or stopped
        the container. That says nothing about CAPTCHA Plus, and the next start
        is looked at by itself. Not again and again: see UNANSWERED_RUNS."""
        now = self.dep.container() or {}
        state = now.get('State') or {}
        if state.get('Running') and (now.get('Id'), state.get('StartedAt')) == key:
            return False
        self.unanswered += 1
        return self.unanswered < UNANSWERED_RUNS

    def conflicts(self):
        """Other host agent units for this Compose project and service."""
        try:
            import provision_updater
        except ImportError:  # pragma: no cover - shipped together
            return []
        with contextlib.suppress(OSError):
            return [
                {'unit': unit.name, 'compose': agent.get('compose')}
                for unit, agent in provision_updater.conflicting_agents(self.dep)
            ]
        return []

    def publish_environment(self, info, conflict=None):
        """Refresh host/environment.json for this container (bounded: at once
        when the container, its mounts or labels changed, else once a minute)."""
        key = (
            (info or {}).get('Id'),
            ((info or {}).get('State') or {}).get('StartedAt'),
            json.dumps(docker_host.bind_mounts(info) if info else []),
            json.dumps(docker_host.compose_identity(info) if info else None),
            json.dumps(conflict),
        )
        if key == self.environment_key and time.monotonic() < self.environment_due:
            return
        self.environment_key = key
        self.environment_due = time.monotonic() + ENVIRONMENT_SECONDS
        others = self.conflicts()
        if others:
            conflict = dict(conflict or {}, agents=others)
            self.say(
                'agents:' + json.dumps(others),
                'another host agent manages the same Compose project and service: '
                + ', '.join(o['unit'] + ' (' + str(o['compose']) + ')' for o in others),
            )
        try:
            record, written = docker_host.write_environment(
                self.dep.compose, self.dep.home, info, conflict=conflict
            )
        except (common.InstallError, OSError, ValueError) as exc:
            self.say(
                'environment:' + type(exc).__name__, 'environment record not written: ' + str(exc)
            )
            return
        if written:
            print(
                'Persistence guard: environment',
                record.get('state'),
                record.get('canonical') or record.get('path'),
                flush=True,
            )

    def foreign(self, info):
        """The project's container was created from another Compose file.

        Never recreate it from this one (that is how a relocated deployment
        was pulled back to its old directory). A container that has no
        CAPTCHA Plus mount at all still ends: it would serve sign-in with the
        host password alone."""
        identity = docker_host.compose_identity(info)
        files = ', '.join(identity['configFiles']) or 'an unknown file'
        conflict = {'kind': 'foreign-container', 'configFiles': identity['configFiles']}
        self.publish_environment(info, conflict)
        new = 'foreign:' + files not in self.quiet
        self.say(
            'foreign:' + files,
            'the container of '
            + str(self.dep.project)
            + '/'
            + str(self.dep.service)
            + ' was created from '
            + files
            + ', not from '
            + str(self.dep.compose)
            + '; it is left alone. Remove the host agent of the deployment that is no longer used.',
        )
        running = (info.get('State') or {}).get('Running')
        targets = {m.get('Destination') for m in info.get('Mounts') or []}
        protected = targets & {t for _, t, _ in compose_registration.mounts(self.dep.home, False)}
        if running and not protected:
            self.verified = None
            self.kill(info)
            self.record(
                'killed',
                'a container created from '
                + files
                + ' ran without CAPTCHA Plus; it was not recreated from '
                + str(self.dep.compose),
            )
        elif new:
            # Already stopped (the start-event watcher ends such a container
            # first): say once, in the status, why it stays stopped.
            self.record(
                'foreign',
                'the container was created from '
                + files
                + '; it was not recreated from '
                + str(self.dep.compose),
            )

    def end_unprotected(self):
        """While an installer runs: end a container that has no CAPTCHA Plus
        mount at all. It serves sign-in with the host password alone, and no
        installer step runs the service that way while the agent runs (the
        installer recreates it with the registration; uninstall stops the
        agent first). Restoring the registration waits for the lock."""
        self.end_base(
            self.dep.container(),
            'the container ran without CAPTCHA Plus while an installer was running',
        )

    def started(self, ids):
        """Called with the IDs of the service's containers that just started,
        before anything else: one inspect, then kill a container with no
        CAPTCHA Plus mount at once. The service answers sign-in within about
        a second of starting, so the lock, the Compose file and the
        recreation all wait until after the kill (check() recreates it)."""
        for cid in ids:
            try:
                info = docker_host.inspect(cid)
            except (common.InstallError, OSError, subprocess.SubprocessError, ValueError):
                continue
            self.end_base(info, 'the container started without CAPTCHA Plus')

    def end_base(self, info, reason):
        if not info or not (info.get('State') or {}).get('Running'):
            return
        if docker_host.registration(info, self.dep.home) != 'base':
            return
        self.verified = None
        self.kill(info)
        self.pending = True
        self.record('killed', reason)

    def probe(self, info):
        result = subprocess.run(
            ['docker', 'exec', info['Id'], 'node', '-e', docker_install.OWN + GUARD_PROBE, '90'],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=150,
        )
        if result.returncode == 2:
            raise common.InstallError('The host answers without CAPTCHA Plus', 'unprotected')
        common.require(result.returncode == 0, 'CAPTCHA Plus probe failed')
        self.verified = (info.get('Id'), info['State'].get('StartedAt'))
        self.unanswered = 0
        self.follow_gateway(info)

    def follow_gateway(self, info):
        """Keep the proxy trust on the container network's current gateway.

        Every visitor's connection reaches the container from that address.
        Recreating the network (compose down and up) can change it, and the
        repaired proxy would no longer be trusted. Only the address in the
        trust file changes, to the one Docker reports for this container; the
        private proof stays, and stays required.
        """
        trust = docker_host.trust_file(self.dep.home)
        text = docker_host.read_host_file(trust)
        values = docker_host.parse_trust(text) if text else {}
        source, address, token = docker_host.TRUST_KEYS
        if values.get(source) != 'trusted-proxy' or not values.get(token):
            return
        try:
            _, current = docker_host.gateway(info, lambda: self.dep.exec('cat', '/proc/net/route'))
        except (common.InstallError, OSError, subprocess.SubprocessError) as exc:
            self.say('gateway:' + str(exc), 'proxy trust not checked: ' + str(exc))
            return
        if values.get(address) == current:
            return
        from proxy_repair import docker_job

        docker_job.set_trust(self.dep, docker_host.trust_env(current, values[token]))
        docker_job.restart(self.dep)
        self.verified = None
        self.record('updated', 'the container network has a new gateway; proxy trust follows it')

    def kill(self, info):
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ['docker', 'kill', info['Id']],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
            )

    def stop(self, info, reason):
        """Fail closed: no sign-in at all rather than with the host password alone."""
        self.verified = None
        self.unanswered = 0
        result = subprocess.run(
            ['docker', 'stop', '-t', '10', info['Id']],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        self.record(
            'stopped' if result.returncode == 0 else 'stop-failed',
            reason + '; fix it, then start it again (install.sh docker status shows the state)',
        )


class StartWatcher:
    """Wakes the guard when a container of the registered service starts.

    Reads `docker events` for this deployment's container (fixed arguments);
    when the stream ends it is restarted at most every RESTART_SECONDS, and
    the periodic check covers the gap.
    """

    RESTART_SECONDS = 2

    def __init__(self, filters):
        self.cmd = [
            'docker',
            'events',
            '--filter',
            'type=container',
            '--filter',
            'event=start',
            *filters,
            '--format',
            # .Actor.ID: Docker 29 removed the old top-level .ID field and
            # rejects the whole format, which silently left only the
            # periodic check.
            '{{.Actor.ID}}',
        ]
        self.process = None
        self.started = -1e9
        self.buffer = b''
        self.reported = 0

    def wait(self, timeout):
        """The IDs of the containers that started within timeout seconds
        (empty when none did)."""
        now = time.monotonic()
        if (
            self.process is None or self.process.poll() is not None
        ) and now - self.started > self.RESTART_SECONDS:
            self.started = now
            self.buffer = b''
            with contextlib.suppress(OSError):
                self.process = subprocess.Popen(
                    self.cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
        if self.process is None or self.process.poll() is not None:
            code = None if self.process is None else self.process.returncode
            if code != self.reported:
                self.reported = code
                print(
                    'Persistence guard: docker events is not running (exit '
                    + str(code)
                    + '); only the periodic check is active',
                    flush=True,
                )
            time.sleep(timeout)
            return []
        fd = self.process.stdout.fileno()
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            return []
        # Read the pipe itself: a buffered readline would hold events that
        # select() can no longer see until the next one arrives.
        while True:
            data = os.read(fd, 65536)
            if not data:
                break
            self.buffer += data
            if not select.select([fd], [], [], 0)[0]:
                break
        *lines, self.buffer = self.buffer.split(b'\n')
        ids = [line.strip().decode('ascii', 'replace') for line in lines]
        return [cid for cid in dict.fromkeys(ids) if cid]


def after_interruption(queue, dep):
    """(error code, operation, notice) of a job the previous agent did not finish,
    or None; see update_agent.after_interruption."""
    from proxy_repair import docker_job

    claimed = queue.lstat('active.json') is not None
    repair = docker_job.journal_exists(dep.home)
    if not claimed and not repair:
        return None
    code, notice = 'interrupted', None
    if repair:
        try:
            docker_job.recover(dep)
            notice = 'repair-recovered'
            code = update_agent.first_reason(docker_host.agent_dir(dep.home))
        except Exception as exc:
            code = exc.code if isinstance(exc, JobError) else 'rollback-incomplete'
            if code == 'installer-busy':
                if not claimed:
                    return None
                code = 'rollback-incomplete'
    queue.unlink('request.json')
    queue.unlink('active.json')
    return code, 'repair-ip' if repair else 'update', notice


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docker-home', required=True)
    parser.add_argument('--compose-file', required=True)
    parser.add_argument('--service', required=True)
    parser.add_argument('--project-name', required=True)
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        parser.error('The Docker host agent runs as root under systemd')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', args.service) or not re.fullmatch(
        r'[a-z0-9][a-z0-9_-]*', args.project_name
    ):
        parser.error('Invalid service or project name')
    os.umask(0o077)
    os.environ['CAPTCHA_PLUS_NONINTERACTIVE'] = '1'
    dep = docker_host.Deployment(Path(args.compose_file).resolve(), args.service, args.project_name)
    common.require(
        Path(args.docker_home).resolve() == dep.home, 'Agent home does not match the deployment'
    )
    docker_host.ensure_agent_dir(dep.home)
    release = Release()
    lock = os.open(
        docker_host.agent_dir(dep.home) / 'agent.lock',
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600,
    )
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    queue = Queue(dep.home)
    last = {
        'state': 'idle',
        'tag': None,
        'phase': None,
        'error': None,
        'operation': None,
        'code': None,
        'notice': None,
        'domain': None,
        'refused': [],
        'finished': None,
    }
    with contextlib.suppress(OSError, ValueError, TypeError):
        previous = queue.read('status.json')
        if previous.get('state') in ('succeeded', 'failed'):
            last.update(
                state=previous['state'],
                tag=previous.get('tag'),
                phase=previous.get('phase'),
                error=previous.get('error'),
                operation=previous.get('operation'),
                code=previous.get('errorCode'),
                domain=previous.get('failedDomain'),
                refused=previous.get('notRepaired') or [],
                finished=previous.get('finishedAt'),
            )
    ended = after_interruption(queue, dep)
    if ended:
        code, operation, notice = ended
        last.update(
            state='failed',
            tag=None,
            phase=None,
            error='interrupted',
            operation=operation,
            code=code,
            notice=notice,
            domain=None,
            refused=[],
            finished=update_agent.finished_now(),
        )
    guard = Guard(dep)
    watcher = StartWatcher(dep.filters())

    def front():
        from manager import nginx_sites, overview, target

        own = target.Target('docker', dep.compose, service=dep.service, project=dep.project)
        return overview.names_in_front(own, nginx_sites.plain_files)

    def publish(
        state,
        tag,
        phase,
        operation,
        error=None,
        code=None,
        notice=None,
        domain=None,
        refused=(),
        finished=None,
    ):
        caps = docker_host.capabilities(dep.home)
        queue.write(
            'status.json',
            status_payload(
                state,
                tag,
                phase,
                error,
                operation,
                code,
                caps.get('repair'),
                caps,
                notice,
                domain,
                refused,
                finished,
                None if state == 'running' else proof_details(dep.home, front),
            ),
        )

    while True:
        guard.run()
        caps = docker_host.capabilities(dep.home)
        publish(
            last['state'],
            last['tag'],
            last['phase'],
            last['operation'],
            last['error'],
            last['code'],
            last['notice'],
            last['domain'],
            last['refused'],
            last['finished'],
        )
        result = process(queue, dep, release, publish, caps)
        if result:
            state, tag, operation, phase, error, code, domain, refused = result
            last.update(
                state=state,
                tag=tag,
                phase=phase,
                error=error,
                operation=operation,
                code=code,
                notice=None,
                domain=domain,
                refused=refused,
                finished=update_agent.finished_now(),
            )
            publish(
                state, tag, phase, operation, error, code, None, domain, refused, last['finished']
            )
            queue.unlink('active.json')
            if state == 'succeeded' and operation == 'update':
                # Load the agent shipped with the newly installed release.
                os.execv(
                    sys.executable,
                    [
                        sys.executable,
                        str(dep.destination / 'scripts/update-agent.py'),
                        *sys.argv[1:],
                    ],
                )
        ids = watcher.wait(3)
        if ids:
            guard.started(ids)
            guard.due = 0.0


if __name__ == '__main__':
    main()
