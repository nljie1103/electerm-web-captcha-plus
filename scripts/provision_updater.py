"""Register an independent host updater with narrowly scoped, administrator-approved authorization."""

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

from manager import common, consent, deploy, docker_install, host_env, persistence, systemd
from quick_install import unit_matches_host

MARK = '# Managed by Electerm Web CAPTCHA Plus online updater'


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
    if target.exists() or target.is_symlink():
        # A previous grant is already consented; never silently replace a rule.
        common.require(
            not target.is_symlink() and target.stat().st_uid == 0,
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
        f'sudo：仅允许 {user} 无密码执行 systemctl stop/start {unit}（网页在线更新），不授予其他命令 / '
        f'{user} may run only "systemctl stop|start {unit}" without a password, for online updates; nothing else',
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
    subprocess.run(['sudo', 'rm', '-f', '--', str(rule_path(user, unit))], check=False)


def authorize_service(args, info, ctl, user):
    state = grant_state(ctl, user)
    if state == 'present':
        if systemd.proven(ctl.unit):
            print("Online update: service authorization verified by this run's restart")
        return
    validate_service_for_grant(info)
    if state == 'unverified':
        verify_service_authorization(ctl)
        print('Online update: reused and verified existing service authorization')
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
    print('Online update: authorized and verified only stop/start of', ctl.unit)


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


def assess(args, plan):
    """Plan the online update worker and, for a source host, its service permission.

    Read-only. Returns what execution needs ({'state', 'ctl', 'user',
    'settings'}), or None when online update is not available here (the
    reason goes into the plan).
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
        plan.note('unavailable', '在线更新 / Online update: ' + str(exc))
        return None
    exists = (Path('/etc/systemd/system') / name).exists()
    plan.note(
        'upgrade' if exists else 'install',
        f'在线更新服务 {name}（以 {user} 运行） / online update worker {name}, running as {user}',
    )
    found = {'state': None, 'ctl': ctl, 'user': user, 'settings': settings}
    if ctl is None:
        return found
    found['state'] = grant_state(ctl, user)
    if found['state'] == 'present':
        plan.note(
            'reuse', f'{user} 无密码 stop/start {ctl.unit} / passwordless stop/start of {ctl.unit}'
        )
    elif found['state'] == 'unverified':
        plan.note(
            'reuse',
            f'已有的 stop/start 授权文件（将停启一次验证） / the existing stop/start rule for {ctl.unit}, verified by one more stop and start',
        )
        plan.note(
            'restart', f'{ctl.unit}: 再停启一次以验证授权 / once more, to verify that permission'
        )
    else:
        validate_service_for_grant(info)
        describe_grant(plan, ctl.unit, user)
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


def provision(args):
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
    unit = Path('/etc/systemd/system') / name
    content = render_unit(user, destination, command)
    created = False
    if unit.exists() or unit.is_symlink():
        common.require(
            not unit.is_symlink()
            and unit.stat().st_uid == 0
            and unit.read_text().startswith(MARK + '\n'),
            'Existing custom updater unit preserved',
        )
        common.require(
            unit.read_text() == content,
            'Existing updater configuration differs; review it manually',
        )
    else:
        with tempfile.TemporaryDirectory(prefix='captcha-plus-unit-') as work:
            candidate = Path(work) / name
            candidate.write_text(content)
            if shutil.which('systemd-analyze'):
                common.run('systemd-analyze', 'verify', candidate)
            common.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0644', candidate, unit)
        created = True
    heartbeat_after = time.time() * 1000
    try:
        if created:
            common.run('sudo', 'systemctl', 'daemon-reload')
        enabled = subprocess.run(['systemctl', 'is-enabled', '--quiet', name]).returncode == 0
        active = subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
        if not enabled or not active:
            common.run('sudo', 'systemctl', 'enable', '--now', name)
        elif not created:
            # Manual terminal upgrades must load the new worker code too.
            # Do not stop a worker that is processing an existing web job.
            queue = Path(command[command.index('--settings-dir') + 1]) / 'online-update'
            if (queue / 'active.json').exists() or (queue / 'request.json').exists():
                print('Online update: existing job is active; worker refresh deferred.')
            else:
                common.run('sudo', 'systemctl', 'restart', name)
        common.run('systemctl', 'is-active', '--quiet', name)
        status = Path(command[command.index('--settings-dir') + 1]) / 'online-update/status.json'
        for _ in range(15):
            try:
                info = json.loads(status.read_text())
                if (
                    info['updatedAt'] >= heartbeat_after
                    and abs(time.time() * 1000 - info['updatedAt']) < 10000
                    and subprocess.run(['systemctl', 'is-active', '--quiet', name]).returncode == 0
                ):
                    break
            except (OSError, ValueError, KeyError, TypeError):
                pass
            time.sleep(1)
        else:
            raise common.InstallError('Updater started but did not produce a fresh heartbeat')
    except (OSError, subprocess.SubprocessError, common.InstallError):
        if created:
            subprocess.run(['sudo', 'systemctl', 'disable', '--now', name], check=False)
            subprocess.run(['sudo', 'rm', '--', str(unit)], check=False)
            subprocess.run(['sudo', 'systemctl', 'daemon-reload'], check=False)
        raise
    print('Online update: service enabled / 在线更新服务已启用:', name)
    return Path(command[command.index('--settings-dir') + 1])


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
    unit = Path('/etc/systemd/system') / name
    if not unit.exists() and not unit.is_symlink():
        return
    common.require(
        not unit.is_symlink()
        and unit.stat().st_uid == 0
        and unit.read_text().startswith(MARK + '\n'),
        'Existing custom updater unit preserved',
    )
    common.run('sudo', 'systemctl', 'disable', '--now', name)
    print('Online update: service disabled:', name)
    if args.mode == 'source':
        user = pwd.getpwuid(os.getuid()).pw_name
        binary = shutil.which('systemctl')
        policy = Path('/etc/sudoers.d') / (
            'zz-captcha-plus-'
            + hashlib.sha256((user + '\0' + args.systemd).encode()).hexdigest()[:16]
        )
        if (
            binary
            and policy.exists()
            and not policy.is_symlink()
            and policy.stat().st_uid == 0
            and common.run('sudo', 'cat', policy, capture=True)
            == permission_rule(user, binary, args.systemd)
        ):
            common.run('sudo', 'rm', '--', policy)
            print('Online update: removed installer-owned stop/start authorization')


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


UNIT_ROOT = Path('/etc/systemd/system')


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
        line = next((x for x in text.splitlines() if x.startswith('ExecStart=')), '')
        try:
            args = shlex.split(line[len('ExecStart=') :])
        except ValueError:
            continue

        def option(name, args=args):
            if name not in args[:-1]:
                return None
            # quote() doubles % and $ for systemd.
            return args[args.index(name) + 1].replace('%%', '%').replace('$$', '$')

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
        print('Host agent: an inactive agent of the same project remains:', other.name, flush=True)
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
            print('Host agent: a job is running; its refresh is deferred.')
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
            subprocess.run(['systemctl', 'disable', '--now', name], check=False)
            unit.unlink(missing_ok=True)
            subprocess.run(['systemctl', 'daemon-reload'], check=False)
        raise
    print('Host agent: running / 宿主代理运行中:', name)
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
    print('Host agent: removed / 宿主代理已移除:', unit.name)
    return True


def docker_agent_state(dep):
    """'absent', 'active' or 'inactive'."""
    unit = docker_agent_unit(dep)
    if not unit.exists():
        return 'absent'
    ok = subprocess.run(['systemctl', 'is-active', '--quiet', unit.name]).returncode == 0
    return 'active' if ok else 'inactive'
