"""The host services behind the web console, with narrowly scoped, administrator-approved authorization.

A source deployment has one host task service (update-agent.py, running as
the deployment user). It is infrastructure, not a permission: online update
and the console's Nginx repair are two separate capabilities, each granted
and revoked on its own. Which of them the service may carry out is written
in its root-owned unit (FLAGS), which the web process cannot change; the
repair additionally needs its own sudo rule (proxy_repair/sudo_rule.py).
Both restart the Electerm service, so they share the stop/start rule, which
goes with the last of them. A Docker host administered as root has the root
host agent instead (docker_agent.py and its capabilities.json).
"""

import contextlib
import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from manager import (
    common,
    consent,
    deploy,
    docker_install,
    host_env,
    lang,
    messages,
    persistence,
    preflight,
    systemd,
)
from quick_install import unit_matches_host

MARK = '# Managed by Electerm Web CAPTCHA Plus online updater'
UNIT_ROOT = Path('/etc/systemd/system')


# Options of update-agent.py that switch a capability off. A unit from before
# v0.14.2 has neither: it was installed for updates, and carries out repairs
# when the repair's own sudo rule exists. An earlier release refuses to start
# with an option it does not know, so a rollback never widens a permission.
FLAGS = {'update': '--no-update', 'repair': '--no-repair'}


def unit_name(mode, path, service):
    identity = hashlib.sha256((mode + '\0' + str(path) + '\0' + service).encode()).hexdigest()[:16]
    return 'captcha-plus-update-' + identity + '.service'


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


def unit_arguments(text):
    """The words of a unit's ExecStart line, with quote() undone."""
    line = next((x for x in text.splitlines() if x.startswith('ExecStart=')), '')
    try:
        words = shlex.split(line[len('ExecStart=') :])
    except ValueError:
        return []
    # quote() doubles % and $ for systemd.
    return [w.replace('%%', '%').replace('$$', '$') for w in words]


def with_capabilities(text, update, repair):
    """A worker unit's text allowing exactly these capabilities."""
    flags = [FLAGS[k] for k, on in (('update', update), ('repair', repair)) if not on]
    out = []
    for line in text.split('\n'):
        if line.startswith('ExecStart='):
            for flag in FLAGS.values():
                line = line.replace(' ' + quote(flag), '')
            line += ''.join(' ' + quote(flag) for flag in flags)
        out.append(line)
    return '\n'.join(out)


def worker_unit(path):
    """The text of an installer-owned worker unit, or None when there is none."""
    if not path.exists() and not path.is_symlink():
        return None
    common.require(
        not path.is_symlink()
        and path.stat().st_uid == 0
        and path.read_text().startswith(MARK + '\n'),
        'Existing custom updater unit preserved',
    )
    return path.read_text()


def source_worker(host, unit):
    """An installed source task service, or None: {'name', 'settings',
    'enabled', 'update', 'repair'}.

    Releases before v0.14.2 left the unit file behind when online update was
    turned off, so a unit that is not enabled allows nothing. 'repair' only
    says that the service would carry out a repair; whether it is authorized
    is the sudo rule's business (sudo_rule.existing_rule).
    """
    path = UNIT_ROOT / unit_name('source', host, unit)
    text = worker_unit(path)
    if text is None:
        return None
    words = unit_arguments(text)
    enabled = (
        subprocess.run(['systemctl', 'is-enabled', '--quiet', path.name], check=False).returncode
        == 0
    )
    settings = words[words.index('--settings-dir') + 1] if '--settings-dir' in words[:-1] else None
    return {
        'name': path.name,
        'settings': Path(settings) if settings else None,
        'enabled': enabled,
        **{k: enabled and flag not in words for k, flag in FLAGS.items()},
    }


def authorized(host, unit):
    """What an installed source task service may really do now.

    A unit written before v0.14.2 names no limits, so its text alone would
    count the repair as granted; that also takes the repair's own sudo rule.
    """
    from proxy_repair import root_helper, sudo_rule

    worker = source_worker(host, unit) or {'update': False, 'repair': False}
    repair = worker['repair']
    if repair:
        user = pwd.getpwuid(os.getuid()).pw_name
        try:
            repair = sudo_rule.existing_rule(root_helper.helper_for(host, unit), user)
        except (common.InstallError, OSError, subprocess.SubprocessError):
            # A rule that needs a review is neither used nor taken away here.
            repair = True
    return {'update': worker['update'], 'repair': repair}


def properties(unit):
    result = common.run(
        'systemctl',
        'show',
        unit,
        '-p',
        'LoadState',
        '-p',
        'User',
        '-p',
        'WorkingDirectory',
        '-p',
        'ExecStart',
        '-p',
        'MainPID',
        '-p',
        'FragmentPath',
        '-p',
        'DropInPaths',
        '-p',
        'ExecStartPre',
        '-p',
        'ExecStartPost',
        '-p',
        'ExecStop',
        '-p',
        'ExecStopPost',
        '-p',
        'ExecCondition',
        '-p',
        'PermissionsStartOnly',
        capture=True,
    )
    return dict(line.split('=', 1) for line in result.splitlines() if '=' in line)


def settings_path(raw, host):
    data = Path(raw.get('DB_PATH') or 'data')
    settings = raw.get('CAPTCHA_SETTINGS_DIR')
    if settings:
        common.require(Path(settings).is_absolute(), 'CAPTCHA_SETTINGS_DIR must be absolute')
        return Path(settings)
    return (host / data / 'captcha-plus').absolute()


def private_settings(path):
    common.require(
        path.is_dir()
        and not path.is_symlink()
        and path.stat().st_uid == os.getuid()
        and path.stat().st_mode & 0o077 == 0,
        'Private settings directory must be accessible to the deployment user',
    )
    for filename in ('settings.key', 'settings.sqlite'):
        p = path / filename
        common.require(
            p.is_file()
            and not p.is_symlink()
            and p.stat().st_uid == os.getuid()
            and p.stat().st_mode & 0o077 == 0,
            'Private security database and key required',
        )
    return path


def permission_rule(user, binary, unit):
    common.require(
        re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user)
        and re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', unit)
        and not unit.startswith('-'),
        'Unsupported authorization target',
    )
    common.require(re.fullmatch(r'/[A-Za-z0-9_/.-]+', binary), 'Unsupported systemctl path')
    return (
        MARK
        + '\n'
        + user
        + ' ALL=(root) NOPASSWD: '
        + binary
        + ' stop '
        + unit
        + ', '
        + binary
        + ' start '
        + unit
        + '\n'
    )


def root_only(path):
    """Root owns the file and every directory above it, and nobody else can write."""
    return all(
        st.st_uid == 0 and not st.st_mode & 0o022
        for st in (p.stat() for p in (path, *path.parents))
    )


def validate_service_for_grant(info):
    """Refuse a unit whose stop or start could run anything of its own as root.

    The extension's own startup guard (manager/persistence.py) is the one
    drop-in accepted: an installation without online updates has it too.
    """
    drop_ins = [Path(p) for p in (info.get('DropInPaths') or '').split()]
    guarded = [
        p
        for p in drop_ins
        if p.name == persistence.NAME and root_only(p) and persistence.OWN.fullmatch(p.read_text())
    ]
    common.require(
        info.get('LoadState') == 'loaded' and drop_ins == guarded,
        'Automatic authorization requires a standard systemd unit without custom drop-ins',
    )
    common.require(
        not any(
            info.get(key)
            for key in (
                *(() if guarded else ('ExecStartPre', 'ExecStartPost')),
                'ExecStop',
                'ExecStopPost',
                'ExecCondition',
            )
        )
        and info.get('PermissionsStartOnly', 'no') != 'yes',
        'Custom service hooks require manual authorization',
    )
    fragment = Path(info.get('FragmentPath') or '/nonexistent').resolve(strict=True)
    common.require(
        root_only(fragment),
        'Service unit and its parent directories must be root-owned and not writable by other users',
    )
    # Privileged systemd executable prefixes must not run as root.
    text = fragment.read_text()
    common.require(
        not re.search(r'^\s*Exec(StartPre|StartPost)\s*=\s*\S', text, re.M),
        'Custom service hooks require manual authorization',
    )
    common.require(
        not re.search(r'^\s*Exec\w+\s*=\s*[-:@|]*[+!]', text, re.M),
        'Privileged service directives require manual authorization',
    )
    common.require(
        not re.search(
            r'^\s*(OnFailure|OnSuccess|FailureAction|SuccessAction|StartLimitAction|RootDirectory|RootImage|BindPaths|BindReadOnlyPaths)\s*=\s*[^\s#]',
            text,
            re.M,
        ),
        'Custom service lifecycle actions require manual authorization',
    )


def verify_service_authorization(ctl):
    # sudo-rs and sudo.ws both support ignoring cached authentication with
    # -k and refusing prompts with -n. Prove only the approved operations.
    def command(action):
        common.run(ctl.sudo, '-k', '-n', '--', ctl.binary, action, ctl.unit)

    # Verify start while the original service is still running before stopping it.
    command('start')
    stopped = True
    try:
        command('stop')
        command('start')
        stopped = False
    finally:
        if stopped:
            # Recover using the original interactive admin authorization.
            common.run(ctl.sudo, '--', ctl.binary, 'start', ctl.unit)


def rule_path(user, unit):
    name = 'zz-captcha-plus-' + hashlib.sha256((user + '\0' + unit).encode()).hexdigest()[:16]
    return Path('/etc/sudoers.d') / name


def grant_state(ctl, user):
    """'present' (stop/start already passwordless), 'unverified' (our rule file
    exists but sudo does not list it) or 'missing'. Read-only."""
    if all(ctl.no_password(action) for action in ('stop', 'start')):
        return 'present'
    target = rule_path(user, ctl.unit)
    entry = common.root_entry(target)
    if entry:
        # A previous grant is already consented; never silently replace a rule.
        common.require(
            entry.kind == 'f' and entry.uid == 0,
            'Existing authorization file must be reviewed manually',
        )
        common.require(
            common.run('sudo', 'cat', target, capture=True)
            == permission_rule(user, ctl.binary, ctl.unit),
            'Existing authorization file differs; preserve it',
        )
        return 'unverified'
    return 'missing'


def describe_grant(plan, unit, user):
    plan.need(
        'updater-grant',
        {'unit': unit, 'user': user},
        'grant',
        f'sudo：仅允许 {user} 无密码执行 systemctl stop/start {unit}（供宿主任务服务重启 Electerm），不授予其他命令 / '
        f'{user} may run only "systemctl stop|start {unit}" without a password, so that the host task service '
        'can restart Electerm; nothing else',
    )


def install_rule(ctl, user):
    """Install the consented stop/start rule (visudo-checked); verification is the caller's."""
    target = rule_path(user, ctl.unit)
    visudo = shutil.which('visudo') or '/usr/sbin/visudo'
    common.require(Path(visudo).is_file(), 'visudo is required')
    with tempfile.TemporaryDirectory(prefix='captcha-plus-auth-') as work:
        candidate = Path(work) / target.name
        candidate.write_text(permission_rule(user, ctl.binary, ctl.unit))
        candidate.chmod(0o440)
        common.run('sudo', visudo, '-cf', candidate)
        common.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440', candidate, target)
    try:
        common.run('sudo', visudo, '-c')
    except BaseException:
        remove_rule(user, ctl.unit)
        raise
    return target


def remove_rule(user, unit):
    common.succeeds('sudo', 'rm', '-f', '--', str(rule_path(user, unit)))


def authorize_service(args, info, ctl, user):
    state = grant_state(ctl, user)
    if state == 'present':
        if systemd.proven(ctl.unit):
            messages.say("Online update: service authorization verified by this run's restart")
        return
    validate_service_for_grant(info)
    if state == 'unverified':
        verify_service_authorization(ctl)
        messages.say('Online update: reused and verified existing service authorization')
        return
    common.require(
        getattr(args, 'authorize_online_update', False)
        or consent.approved(
            'updater-grant',
            {'unit': ctl.unit, 'user': user},
            lambda plan: describe_grant(plan, ctl.unit, user),
        ),
        'Host update authorization was not granted',
    )
    install_rule(ctl, user)
    try:
        verify_service_authorization(ctl)
    except BaseException:
        remove_rule(user, ctl.unit)
        raise
    messages.say('Online update: authorized and verified only stop/start of', ctl.unit)


def service_facts(args, settings_required=True):
    """Read-only facts of a source host's service: (host, destination, info, user, ctl, settings).

    settings is the private settings directory; before the first start of a
    new installation it does not exist yet, so settings_required=False
    returns its path unchecked.
    """
    common.require(args.systemd, 'Automatic updater needs a systemd-managed source host')
    host = host_env.detect_host(args.host)
    destination = (
        Path(args.extension_dir).expanduser().absolute()
        if args.extension_dir
        else host.parent / 'electerm-web-captcha-plus-installed'
    )
    info = properties(args.systemd)
    user = pwd.getpwuid(os.getuid()).pw_name
    common.require(
        info.get('User') == user and unit_matches_host(info, host),
        'Host service must run as the installer user and match the source directory',
    )
    # Check noninteractive authorization without making policy changes.
    ctl = systemd.SystemdControl.__new__(systemd.SystemdControl)
    ctl.unit = args.systemd
    ctl.binary = shutil.which('systemctl')
    ctl.sudo = shutil.which('sudo')
    common.require(ctl.binary and ctl.sudo, 'systemctl and sudo are required')
    pid = info.get('MainPID', '')
    common.require(pid.isdecimal() and int(pid) > 0, 'Host service must be running')
    entries = Path('/proc') / pid / 'environ'
    common.require(entries.stat().st_uid == os.getuid(), 'Cannot verify the host process owner')
    env = {}
    for part in entries.read_bytes().split(b'\0'):
        key, sep, value = part.partition(b'=')
        if sep and key in (b'DB_PATH', b'CAPTCHA_SETTINGS_DIR'):
            env[key.decode()] = value.decode()
    # dotenv variables are added after process start and may not appear in /proc.
    code = """const fs=require('node:fs'),u=require('node:util');let e={};if(fs.existsSync(process.argv[1]))e=u.parseEnv(fs.readFileSync(process.argv[1],'utf8'));console.log(JSON.stringify({DB_PATH:e.DB_PATH,CAPTCHA_SETTINGS_DIR:e.CAPTCHA_SETTINGS_DIR}));"""
    dotenv = json.loads(common.run('node', '-e', code, host / '.env', capture=True))
    directory = settings_path({**dotenv, **env}, host)
    if settings_required:
        directory = private_settings(directory)
    return host, destination, info, user, ctl, directory


def describe_worker(plan, name, user, exists, update, repair, held=None):
    """The host task service and exactly what it may be asked to do.

    held: whether it may already update (as far as an existing unit tells)."""
    held = exists if held is None else held
    allowed = [
        text
        for text, on in (
            (('在线更新', 'online update'), update),
            (('网页 Nginx 修复', 'console Nginx repair'), repair),
        )
        if on
    ]
    plan.note(
        'upgrade' if exists else 'install',
        f'宿主任务服务 {name}（以 {user} 运行），仅执行：{"、".join(a[0] for a in allowed)} / '
        f'host task service {name}, running as {user}, for {" and ".join(a[1] for a in allowed)} only',
    )
    if update:
        plan.note(
            'reuse' if held else 'grant',
            '在线更新：只能把 CAPTCHA Plus 更新到签名校验通过的最新正式版本；不包含 Nginx 修复权限 / '
            'online update: it can only install the newest signature-verified release of CAPTCHA Plus; '
            'it does not include Nginx repair',
        )


def assess(args, plan, update=True, repair=False):
    """Plan the host task service and, for a source host, its restart permission.

    update and repair are the capabilities it will have. Read-only. Returns
    what execution needs ({'state', 'ctl', 'user', 'settings', 'unseen'}), or
    None when the service is not available here (the reason goes into the
    plan). unseen: the restart rule could not be looked at yet.
    """
    try:
        if args.mode == 'source':
            host, _, info, user, ctl, settings = service_facts(args, settings_required=False)
            name = unit_name('source', host, args.systemd)
        else:
            path, _, service, _ = docker_install.compose_base(args)
            name = unit_name('docker', path, service)
            user, ctl, info, settings = pwd.getpwuid(os.getuid()).pw_name, None, None, None
    except (common.InstallError, OSError, ValueError, subprocess.SubprocessError) as exc:
        plan.note('unavailable', '宿主任务服务 / Host task service: ' + messages.text(exc))
        args.worker_unavailable = str(exc)
        return None
    state = held = None
    unseen = False
    if ctl is not None:
        held = bool((source_worker(host, args.systemd) or {}).get('update'))
        try:
            state = grant_state(ctl, user)
        except subprocess.CalledProcessError:
            # sudo cannot ask for a password here, so the plan cannot be
            # confirmed either; whoever carries one out looks again.
            state, unseen = 'missing', True
        if state == 'missing':
            try:
                validate_service_for_grant(info)
            except (common.InstallError, OSError) as exc:
                plan.note('unavailable', '宿主任务服务 / Host task service: ' + messages.text(exc))
                args.worker_unavailable = str(exc)
                return None
    describe_worker(plan, name, user, (UNIT_ROOT / name).exists(), update, repair, held)
    found = {'state': state, 'ctl': ctl, 'user': user, 'settings': settings, 'unseen': unseen}
    if ctl is None:
        return found
    if found['state'] == 'present':
        plan.note(
            'reuse',
            f'{user} 无密码 stop/start {ctl.unit} / passwordless stop/start of {ctl.unit} for {user}',
        )
    elif found['state'] == 'unverified':
        plan.note(
            'reuse',
            f'已有的 {ctl.unit} stop/start 授权文件（将停启一次验证） / the existing stop/start rule for {ctl.unit}, verified by one more stop and start',
        )
        plan.note(
            'restart',
            f'{ctl.unit}: '
            + lang.t('再停启一次以验证授权', 'once more, to verify that permission'),
        )
    else:
        describe_grant(plan, ctl.unit, user)
        if getattr(args, 'action', None) not in ('install', 'upgrade'):
            plan.note(
                'restart',
                f'{ctl.unit}: '
                + lang.t(
                    '停启一次以验证授权', 'stopped and started once, to verify that permission'
                ),
            )
        plan.note(
            'safety',
            '新 sudo 规则先经 visudo 校验，再由上面的服务重启实际验证；验证失败即删除 / '
            'the new sudo rule is checked by visudo and proven by the restart above; it is removed if that fails',
        )
    return found


def source_plan(args):
    host, destination, info, user, ctl, directory = service_facts(args)
    authorize_service(args, info, ctl, user)
    command = [
        '--settings-dir',
        str(directory),
        '--host',
        str(host),
        '--systemd',
        args.systemd,
        '--extension-dir',
        str(destination),
    ]
    return unit_name('source', host, args.systemd), destination, command


def docker_plan(args):
    path, cmd, name, service = docker_install.compose_base(args)
    destination = path.parent / ('.captcha-plus-' + name) / 'extension'
    combined = cmd
    ids = common.run(*combined, 'ps', '-q', name, capture=True).split()
    common.require(len(ids) == 1, 'Expected one running Compose service')
    mounts = json.loads(
        common.run('docker', 'inspect', '--format', '{{json .Mounts}}', ids[0], capture=True)
    )
    selected = [
        v
        for v in mounts
        if v.get('Destination') == docker_install.DATA
        and v.get('RW')
        and v.get('Type') in ('bind', 'volume')
        and v.get('Source')
    ]
    common.require(len(selected) == 1, 'Could not identify the live persistent data mount')
    directory = private_settings(Path(selected[0]['Source']).absolute() / 'captcha-plus')
    probe = "console.log(JSON.stringify({uid:process.getuid(),dir:process.env.CAPTCHA_SETTINGS_DIR||process.env.DB_PATH+'/captcha-plus'}))"
    info = json.loads(common.run(*combined, 'exec', '-T', name, 'node', '-e', probe, capture=True))
    common.require(
        info == {'uid': os.getuid(), 'dir': docker_install.DATA + '/captcha-plus'},
        'Container settings directory and owner must match host deployment user',
    )
    project = args.project_name
    if not project:
        project = json.loads(common.run(*cmd, 'config', '--format', 'json', capture=True)).get(
            'name'
        )
    common.require(
        isinstance(project, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]*', project),
        'Cannot identify the Compose project name',
    )
    command = [
        '--settings-dir',
        str(directory),
        '--compose-file',
        str(path),
        '--service',
        name,
        '--project-name',
        project,
    ]
    return unit_name('docker', path, name), destination, command


def render_unit(user, destination, command):
    # The service runs with the ordinary deployment user's existing rights.
    # Never source an environment file or pass credentials into a unit.
    dirs = [str(Path(sys.executable).resolve().parent)]
    node = shutil.which('node')
    if node:
        dirs.append(str(Path(node).resolve().parent))
    npm = shutil.which('npm')
    if npm and not (node and (Path(node).resolve().parent / 'npm').exists()):
        dirs.append(str(Path(npm).absolute().parent))
    for name in ('git', 'docker', 'sudo'):
        binary = shutil.which(name)
        if binary:
            dirs.append(str(Path(binary).resolve().parent))
    dirs += ['/usr/local/bin', '/usr/bin', '/bin']
    path = ':'.join(dict.fromkeys(dirs))
    executable = [
        str(Path(sys.executable).resolve()),
        str(destination / 'scripts/update-agent.py'),
        *command,
    ]
    return (
        MARK
        + '\n[Unit]\nDescription=Electerm Web CAPTCHA Plus online updater\nAfter=network-online.target\nWants=network-online.target\n'
        '[Service]\nType=simple\nUser='
        + user
        + '\nWorkingDirectory=/\nEnvironment='
        + quote('PATH=' + path)
        + '\n'
        'ExecStart='
        + ' '.join(quote(v) for v in executable)
        + '\nRestart=on-failure\nRestartSec=5\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )


def busy(settings):
    """Whether the service is carrying out a console job right now."""
    queue = Path(settings) / 'online-update'
    return (queue / 'active.json').exists() or (queue / 'request.json').exists()


def same_worker(a, b):
    """Two unit texts for the same service: same user and arguments. The
    program paths and the capability options may differ."""

    def identity(text):
        words = unit_arguments(text)
        user = [line for line in text.splitlines() if line.startswith('User=')]
        return user, [w for w in words[1:] if w not in FLAGS.values()]

    return identity(a) == identity(b)


def install_unit(unit, content):
    with tempfile.TemporaryDirectory(prefix='captcha-plus-unit-') as work:
        candidate = Path(work) / unit.name
        candidate.write_text(content)
        if shutil.which('systemd-analyze'):
            common.run('systemd-analyze', 'verify', candidate)
        common.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0644', candidate, unit)


def wait_heartbeat(name, settings, after):
    status = Path(settings) / 'online-update/status.json'
    for _ in range(15):
        try:
            info = json.loads(status.read_text())
            if (
                info['updatedAt'] >= after
                and abs(time.time() * 1000 - info['updatedAt']) < 10000
                and subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
            ):
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(1)
    raise common.InstallError('Updater started but did not produce a fresh heartbeat')


# The service looks again every three seconds, and the root helper it asks
# checks the Nginx files first.
REPAIR_SEEN_SECONDS = 30


def repair_seen(settings):
    """Whether the running service itself reports the console repair, once the
    permission for it is complete.

    The service was started before that and looks again only a little later. Until
    then it says, and with it the menu and the console, that nothing is authorized:
    nobody is told "authorized" before that. Nothing is assumed: only a report
    written from now on counts, and the service writes one that names the site
    only after the helper answered it. False when it does not, in time or because
    it is busy with a job."""
    status = Path(settings) / 'online-update/status.json'
    after, end = time.time() * 1000, time.monotonic() + REPAIR_SEEN_SECONDS
    while not busy(settings):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            info = json.loads(status.read_text())
            if info['updatedAt'] >= after and info.get('repairDomain'):
                return True
        if time.monotonic() >= end:
            break
        time.sleep(0.25)
    return False


def refresh_worker(args):
    """After an upgrade: the existing service loads the new release's code.

    Its permissions stay exactly as they are; nothing is granted here.
    Returns 'refreshed', 'deferred' (a job is running) or 'absent'.
    """
    host = host_env.detect_host(args.host)
    worker = source_worker(host, args.systemd) if args.systemd else None
    if worker is None or not worker['enabled'] or not worker['settings']:
        return 'absent'
    settings = worker['settings']
    if busy(settings):
        messages.say('Online update: existing job is active; worker refresh deferred.')
        return 'deferred'
    after = time.time() * 1000
    common.run('sudo', 'systemctl', 'restart', worker['name'])
    wait_heartbeat(worker['name'], settings, after)
    return 'refreshed'


def adapt_worker(args, version):
    """After the extension became another release: the service runs its code
    with the same permissions.

    A release before v0.14.2 has no capability options. Updates alone need
    none there (without the repair's sudo rule it repairs nothing); a service
    that may not update cannot be expressed, so it is switched off instead
    of gaining that permission ('suspended').
    """
    host = host_env.detect_host(args.host)
    worker = source_worker(host, args.systemd) if args.systemd else None
    if worker is None or not worker['enabled']:
        return 'absent'
    if preflight.predates_capabilities(version) and not (worker['update'] and worker['repair']):
        common.require(
            not busy(worker['settings']),
            'A console update or repair is running; try again when it has finished',
        )
        if not worker['update']:
            common.run('sudo', 'systemctl', 'disable', '--now', worker['name'])
            return 'suspended'
        unit = UNIT_ROOT / worker['name']
        install_unit(unit, with_capabilities(worker_unit(unit), True, True))
        common.run('sudo', 'systemctl', 'daemon-reload')
    return refresh_worker(args)


def set_capabilities(args, update, repair):
    """Change what an installed source service may do; with neither left, remove it.

    Returns 'absent', 'kept' (the service stays for the other capability) or
    'removed' (with the restart permission it needed).
    """
    host = host_env.detect_host(args.host)
    worker = source_worker(host, args.systemd)
    if worker is None or not worker['settings']:
        return 'absent'
    name, settings = worker['name'], worker['settings']
    unit = UNIT_ROOT / name
    text = worker_unit(unit)
    common.require(
        not worker['enabled'] or not busy(settings),
        'A console update or repair is running; try again when it has finished',
    )
    if not (update or repair):
        disable(args)
        return 'removed'
    content = with_capabilities(text, update, repair)
    if content != text:
        after = time.time() * 1000
        install_unit(unit, content)
        common.run('sudo', 'systemctl', 'daemon-reload')
        common.run('sudo', 'systemctl', 'restart', name)
        wait_heartbeat(name, settings, after)
    return 'kept'


def provision(args, update=True, repair=None):
    """Install, change or refresh the host task service with these capabilities.

    None keeps what an installed service has (nothing, for a new one).
    """
    common.require(
        sys.platform.startswith('linux') and os.getuid() != 0,
        'Automatic updater requires a non-root Linux deployment user',
    )
    common.require(
        shutil.which('systemctl') and shutil.which('sudo'),
        'systemd and sudo are required for boot-time updater registration',
    )
    name, destination, command = source_plan(args) if args.mode == 'source' else docker_plan(args)
    common.require(deploy.managed(destination), 'Installer-managed extension required')
    user = pwd.getpwuid(os.getuid()).pw_name
    common.require(
        re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user), 'Unsupported deployment account name'
    )
    unit = UNIT_ROOT / name
    settings = Path(command[command.index('--settings-dir') + 1])
    previous = worker_unit(unit)
    content = render_unit(user, destination, command)
    if args.mode == 'source':
        now = source_worker(host_env.detect_host(args.host), args.systemd) or {
            'update': False,
            'repair': False,
        }
        update = now['update'] if update is None else update
        repair = now['repair'] if repair is None else repair
        common.require(update or repair, 'The host task service needs a capability')
        if preflight.predates_capabilities(deploy.version(destination)):
            common.require(
                update, 'The installed release cannot offer the repair without online update'
            )
        else:
            content = with_capabilities(content, update, repair)
    common.require(
        previous is None or previous == content or same_worker(previous, content),
        'Existing updater configuration differs; review it manually',
    )
    created = previous is None
    changed = not created and previous != content
    if changed:
        common.require(
            not busy(settings),
            'A console update or repair is running; try again when it has finished',
        )
    if created or changed:
        install_unit(unit, content)
    heartbeat_after = time.time() * 1000
    try:
        if created or changed:
            common.run('sudo', 'systemctl', 'daemon-reload')
        enabled = subprocess.run(['systemctl', 'is-enabled', '--quiet', name]).returncode == 0
        active = subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
        if not enabled or not active:
            common.run('sudo', 'systemctl', 'enable', '--now', name)
        elif not created:
            # Manual terminal upgrades must load the new worker code too.
            # Do not stop a worker that is processing an existing web job.
            if busy(settings):
                messages.say('Online update: existing job is active; worker refresh deferred.')
            else:
                common.run('sudo', 'systemctl', 'restart', name)
        common.run('systemctl', 'is-active', '--quiet', name)
        wait_heartbeat(name, settings, heartbeat_after)
    except (OSError, subprocess.SubprocessError, common.InstallError):
        if created:
            common.succeeds('sudo', 'systemctl', 'disable', '--now', name)
            common.succeeds('sudo', 'rm', '--', str(unit))
            common.succeeds('sudo', 'systemctl', 'daemon-reload')
        elif changed:
            # The permissions it had before, never the ones that failed.
            install_unit(unit, previous)
            common.succeeds('sudo', 'systemctl', 'daemon-reload')
            common.succeeds('sudo', 'systemctl', 'restart', name)
        raise
    print(lang.t('宿主任务服务已启用：', 'Host task service: enabled: ') + name)
    return settings


def disable(args):
    # Only touch the installer-owned unit corresponding to this exact host.
    if not sys.platform.startswith('linux'):
        return
    if args.mode == 'source':
        if not args.systemd:
            return
        name = unit_name('source', host_env.detect_host(args.host), args.systemd)
    else:
        path, _cmd, service, _config = docker_install.compose_base(args)
        name = unit_name('docker', path, service)
    unit = UNIT_ROOT / name
    text = worker_unit(unit)
    if text is None:
        return
    common.run('sudo', 'systemctl', 'disable', '--now', name)
    common.run('sudo', 'rm', '--', unit)
    common.run('sudo', 'systemctl', 'daemon-reload')
    forget_queue(unit_arguments(text))
    print(lang.t('宿主任务服务已移除：', 'Host task service: removed: ') + name)
    if args.mode == 'source':
        user = pwd.getpwuid(os.getuid()).pw_name
        binary = shutil.which('systemctl')
        policy = rule_path(user, args.systemd)
        entry = common.root_entry(policy) if binary else None
        if (
            entry
            and entry.kind == 'f'
            and entry.uid == 0
            and common.run('sudo', 'cat', policy, capture=True)
            == permission_rule(user, binary, args.systemd)
        ):
            common.run('sudo', 'rm', '--', policy)
            print(
                lang.t(
                    '已移除安装器写入的 stop/start 授权',
                    'Removed the installer-owned stop/start permission',
                )
            )


def forget_queue(words):
    """The console must not go on offering, or queue for a service authorized
    later, what nobody may carry out any more."""
    if '--settings-dir' not in words[:-1]:
        return
    queue = Path(words[words.index('--settings-dir') + 1]) / 'online-update'
    if queue.is_symlink():
        return
    for file in ('request.json', 'status.json'):
        with contextlib.suppress(OSError):
            (queue / file).unlink(missing_ok=True)


# The root host agent of a Docker deployment (docker_agent.py): one per
# registered Compose service, acting only within agent/capabilities.json.
AGENT_MARK = '# Managed by Electerm Web CAPTCHA Plus: Docker host agent'


def docker_agent_name(path, service):
    identity = hashlib.sha256(('docker-agent\0' + str(path) + '\0' + service).encode()).hexdigest()[
        :16
    ]
    return 'captcha-plus-agent-' + identity + '.service'


def render_docker_agent(dep):
    python = Path('/usr/bin/python3')
    python = python if python.is_file() else Path(sys.executable).resolve()
    dirs = []
    for name in ('docker', 'git', 'nginx', 'curl'):
        binary = shutil.which(name)
        if binary:
            dirs.append(str(Path(binary).resolve().parent))
    dirs += ['/usr/local/sbin', '/usr/local/bin', '/usr/sbin', '/usr/bin', '/sbin', '/bin']
    executable = [
        str(python),
        str(dep.destination / 'scripts/update-agent.py'),
        '--docker-home',
        str(dep.home),
        '--compose-file',
        str(dep.compose),
        '--service',
        dep.service,
        '--project-name',
        dep.project,
    ]
    return (
        AGENT_MARK
        + '\n[Unit]\nDescription=Electerm Web CAPTCHA Plus host agent ('
        + dep.service
        + ')\nAfter=network-online.target docker.service\nWants=network-online.target\n'
        '[Service]\nType=simple\nUser=root\nWorkingDirectory=/\nUMask=0077\nEnvironment='
        + quote('PATH=' + ':'.join(dict.fromkeys(dirs)))
        + '\nExecStart='
        + ' '.join(quote(v) for v in executable)
        + '\nRestart=on-failure\nRestartSec=5\n'
        # Root is needed for Docker and the Nginx helper; nothing else.
        # No PrivateTmp: the Compose file and its directory may be anywhere.
        'NoNewPrivileges=yes\nProtectKernelTunables=yes\nProtectKernelModules=yes\n'
        'ProtectKernelLogs=yes\nProtectControlGroups=yes\nProtectClock=yes\nProtectHostname=yes\n'
        'RestrictRealtime=yes\nRestrictSUIDSGID=yes\nLockPersonality=yes\nRestrictNamespaces=yes\n'
        'RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK\n'
        '[Install]\nWantedBy=multi-user.target\n'
    )


def docker_agent_unit(dep):
    return Path('/etc/systemd/system') / docker_agent_name(dep.compose, dep.service)


def agent_units(root=None):
    """(unit path, {compose, service, project, home}) of every installer-owned
    host agent unit on this host."""
    root = Path(root or UNIT_ROOT)
    for unit in sorted(root.glob('captcha-plus-agent-*.service')):
        try:
            text = unit.read_text()
        except OSError:
            continue
        if unit.is_symlink() or not text.startswith(AGENT_MARK + '\n'):
            continue
        args = unit_arguments(text)

        def option(name, args=args):
            return args[args.index(name) + 1] if name in args[:-1] else None

        yield (
            unit,
            {
                'compose': option('--compose-file'),
                'service': option('--service'),
                'project': option('--project-name'),
                'home': option('--docker-home'),
            },
        )


def conflicting_agents(dep, root=None):
    """Other host agents for the same Compose project and service: Docker
    has one container for them, so two agents would act on the same one from
    different Compose files."""
    mine = docker_agent_name(dep.compose, dep.service)
    return [
        (unit, agent)
        for unit, agent in agent_units(root)
        if unit.name != mine and agent['project'] == dep.project and agent['service'] == dep.service
    ]


def unit_active(name):
    return subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0


def owned_agent_unit(unit):
    common.require(
        not unit.is_symlink()
        and unit.stat().st_uid == 0
        and unit.read_text().startswith(AGENT_MARK + '\n'),
        'Existing custom host agent unit preserved',
    )


def provision_docker_agent(dep):
    """Install, refresh or keep the host agent; wait for its first heartbeat."""
    common.require(os.geteuid() == 0, 'The Docker host agent is installed as root')
    common.require(shutil.which('systemctl'), 'systemd is required for the host agent')
    unit = docker_agent_unit(dep)
    name = unit.name
    for other, agent in conflicting_agents(dep):
        common.require(
            not unit_active(other.name),
            'Another host agent already manages Compose project '
            + dep.project
            + ' service '
            + dep.service
            + ' from '
            + str(agent['compose'])
            + ' ('
            + other.name
            + '). Docker keeps one container for them, so only one deployment may manage it: '
            'uninstall the one that is no longer used (install.sh docker uninstall --compose-file '
            + str(agent['compose'])
            + '), or stop its agent (systemctl disable --now '
            + other.name
            + '), then run this again.',
        )
        messages.say(
            'Host agent: an inactive agent of the same project remains:', other.name, flush=True
        )
    content = render_docker_agent(dep)
    created = changed = False
    if unit.exists() or unit.is_symlink():
        owned_agent_unit(unit)
        changed = unit.read_text() != content
    else:
        created = True
    if created or changed:
        with tempfile.TemporaryDirectory(prefix='captcha-plus-unit-') as work:
            candidate = Path(work) / name
            candidate.write_text(content)
            if shutil.which('systemd-analyze'):
                common.run('systemd-analyze', 'verify', candidate)
            common.run('install', '-o', 'root', '-g', 'root', '-m', '0644', candidate, unit)
        common.run('systemctl', 'daemon-reload')
    status = dep.home / 'queue' / 'status.json'
    started = time.time() * 1000
    try:
        enabled = subprocess.run(['systemctl', 'is-enabled', '--quiet', name]).returncode == 0
        active = subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
        if not enabled or not active:
            common.run('systemctl', 'enable', '--now', name)
        elif (dep.home / 'queue' / 'active.json').exists():
            messages.say('Host agent: a job is running; its refresh is deferred.')
            started = 0
        else:
            # Load this release's agent code and capabilities.
            common.run('systemctl', 'restart', name)
        for _ in range(20):
            try:
                info = json.loads(status.read_text())
                if (
                    info['updatedAt'] >= started
                    and abs(time.time() * 1000 - info['updatedAt']) < 10000
                ):
                    break
            except (OSError, ValueError, KeyError, TypeError):
                pass
            time.sleep(1)
        else:
            raise common.InstallError('Host agent started but did not produce a fresh heartbeat')
    except (OSError, subprocess.SubprocessError, common.InstallError):
        if created:
            common.succeeds('systemctl', 'disable', '--now', name)
            unit.unlink(missing_ok=True)
            common.succeeds('systemctl', 'daemon-reload')
        raise
    print(lang.t('宿主代理运行中：', 'Host agent: running: ') + name)
    return name


def disable_docker_agent(dep):
    """Stop and remove the installer-owned host agent unit, if any."""
    unit = docker_agent_unit(dep)
    if not unit.exists() and not unit.is_symlink():
        return False
    owned_agent_unit(unit)
    common.run('systemctl', 'disable', '--now', unit.name)
    unit.unlink()
    common.run('systemctl', 'daemon-reload')
    print(lang.t('宿主代理已移除：', 'Host agent: removed: ') + unit.name)
    return True


def docker_agent_state(dep):
    """'absent', 'active' or 'inactive'."""
    unit = docker_agent_unit(dep)
    if not unit.exists():
        return 'absent'
    ok = subprocess.run(['systemctl', 'is-active', '--quiet', unit.name]).returncode == 0
    return 'active' if ok else 'inactive'
