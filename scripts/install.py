#!/usr/bin/env python3
"""Install without modifying Electerm Web source or replacing its official image."""

import argparse
import fcntl
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

# Sibling modules resolve the same way when run as a script or loaded by path.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import EXIT_HEALTH_CHECK, EXIT_INSTALLER_BUSY

ROOT = Path(__file__).resolve().parent.parent
REPO = 'https://github.com/nljie1103/electerm-web-captcha-plus.git'
MARKER = '.captcha-plus-managed'
# Written into an installation after it passed the HTTP health check; a
# retired copy that carries it is a known-good backup.
HEALTHY = '.captcha-plus-healthy'
# Written into a candidate that failed and was moved aside; never pruned.
FAILED = '.captcha-plus-failed-candidate'
DEFAULT_KEEP_BACKUPS = 2
MOUNT = '/opt/electerm-captcha-plus'
DOCKER_HOST = '/app/electerm-web'
DATA = '/home/electerm/data'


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


def host_ok(path):
    try:
        return (
            json.loads((path / 'package.json').read_text())['name'] == 'electerm-web'
            and (path / 'src/app/lib/browser-auth.js').is_file()
            and 'getLoginExtension' in (path / 'src/app/lib/extensions.js').read_text()
        )
    except (OSError, KeyError, ValueError):
        return False


def detect_host(explicit):
    if explicit:
        host = Path(explicit).expanduser().resolve()
        require(host_ok(host), 'Not a compatible Electerm Web source directory: ' + str(host))
        return host
    candidates = {
        p.resolve()
        for p in (
            Path.cwd(),
            Path.cwd() / 'electerm-web',
            Path.home() / 'electerm-web',
            ROOT.parent / 'electerm-web',
            Path('/opt/electerm-web'),
            Path('/app/electerm-web'),
        )
        if host_ok(p)
    }
    require(
        len(candidates) == 1,
        'Cannot uniquely detect Electerm Web. Specify --host /path/to/electerm-web.',
    )
    return candidates.pop()


def check_node():
    major = int(run('node', '-p', 'process.versions.node.split(".")[0]', capture=True).strip())
    require(major >= 24, 'Node.js 24 or newer is required for source installation.')
    require(shutil.which('npm'), 'npm is required.')


def check_source_auth(host, external):
    if external:
        return
    # Parse dotenv without executing it or printing credentials.
    code = """const fs=require('node:fs'),u=require('node:util');
const f=process.argv[1], e={...(fs.existsSync(f)?u.parseEnv(fs.readFileSync(f,'utf8')):{}),...process.env};
if(e.PUBLIC_ORIGIN){try{const url=new URL(e.PUBLIC_ORIGIN);if(url.protocol!=='https:'||url.origin!==e.PUBLIC_ORIGIN)process.exit(2);}catch{process.exit(2);}}
process.exit(['1','true'].includes(e.ENABLE_AUTH)&&!!e.SERVER_PASS?.trim()?0:1);"""
    result = subprocess.run(['node', '-e', code, str(host / '.env')])
    require(
        result.returncode != 2,
        'PUBLIC_ORIGIN must be empty or a canonical HTTPS origin without a path or trailing slash.',
    )
    require(
        result.returncode == 0,
        'Set ENABLE_AUTH=1 and SERVER_PASS in host .env, or use --auth-configured for externally supplied settings.',
    )


def ref_for(version):
    if version:
        require(
            re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', version),
            'Use an exact release tag, e.g. v0.5.6.',
        )
        run(
            'git',
            '-C',
            ROOT,
            'fetch',
            '--no-tags',
            REPO,
            f'refs/tags/{version}:refs/tags/{version}',
        )
        return version
    return 'HEAD'


def stage_release(destination, ref, docker_image=None, tianai=False, previous=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.captcha-plus-stage-', dir=destination.parent))
    try:
        with tempfile.TemporaryFile() as archive:
            subprocess.run(['git', '-C', str(ROOT), 'archive', ref], stdout=archive, check=True)
            archive.seek(0)
            subprocess.run(['tar', '-xf', '-', '-C', str(stage)], stdin=archive, check=True)
        stage.chmod(0o755)
        for marker in (HEALTHY, FAILED):
            (stage / marker).unlink(missing_ok=True)
        old_runtime = previous / '.runtime' if previous else None
        if old_runtime and old_runtime.is_dir():
            shutil.copytree(old_runtime, stage / '.runtime', symlinks=True)
        # Older releases did not record the optional setup choice. A private
        # JRE proves it was enabled; a usable system Java needs no installation.
        wanted = tianai or bool(
            old_runtime
            and ((old_runtime / 'tianai-enabled').is_file() or (old_runtime / 'jre').exists())
        )
        check = 'node scripts/check-runtime.js'
        setup = check + " && echo 'Tianai: existing Java ready; skip setup' || npm run setup"
        if docker_image:
            args = [
                'docker',
                'run',
                '--rm',
                '--user',
                f'{os.getuid()}:{os.getgid()}',
                '--mount',
                f'type=bind,src={stage},dst=/work',
                '-w',
                '/work',
                '-e',
                'HOME=/tmp',
                '-e',
                'npm_config_cache=/tmp/npm-cache',
                '--entrypoint',
                'sh',
                docker_image,
                '-c',
                'npm ci --include=dev'
                + (' && (' + setup + ')' if wanted else '')
                + ' && npm prune --omit=dev',
            ]
            run(*args)
            runtime = stage / '.runtime'
            if runtime.is_dir():
                for item in [runtime, *runtime.rglob('*')]:
                    if not item.is_symlink():
                        item.chmod(item.stat().st_mode | (0o055 if item.is_dir() else 0o044))
        else:
            run('npm', 'ci', '--include=dev', cwd=stage)
            if wanted:
                if subprocess.run(['node', 'scripts/check-runtime.js'], cwd=stage).returncode == 0:
                    print('Tianai: existing Java ready; skip setup')
                else:
                    run('npm', 'run', 'setup', cwd=stage)
            # Build tools and test frameworks are not needed at runtime.
            run('npm', 'prune', '--omit=dev', cwd=stage)
        if wanted:
            (stage / '.runtime').mkdir(exist_ok=True)
            (stage / '.runtime/tianai-enabled').touch()
        require(
            all(
                (stage / name).is_file()
                for name in ('form.js', 'settings/native.js', 'settings/isolated-test.js')
            ),
            'Extension build missing.',
        )
        (stage / MARKER).write_text('Electerm Web CAPTCHA Plus installer\n')
        return stage
    except BaseException:
        shutil.rmtree(stage)
        raise


def managed(path):
    return path.is_dir() and not path.is_symlink() and (path / MARKER).is_file()


def reserve_backup(path):
    # Keep previous code and runtime for recovery; never remove host data.
    backup = Path(tempfile.mkdtemp(prefix=path.name + '-backup-', dir=path.parent))
    backup.rmdir()
    return backup


def activate(stage, destination):
    backup = None
    if destination.exists():
        require(
            managed(destination),
            'Refusing to overwrite an unmanaged installation: ' + str(destination),
        )
        backup = reserve_backup(destination)
        destination.rename(backup)
    try:
        stage.rename(destination)
    except BaseException:
        if backup:
            backup.rename(destination)
        raise
    return backup


def restore(destination, backup):
    if destination.exists():
        failed = reserve_backup(destination)
        destination.rename(failed)
        (failed / HEALTHY).unlink(missing_ok=True)
        (failed / FAILED).write_text('Failed installation candidate; kept for diagnosis.\n')
        print('Failed candidate retained at:', failed)
    if backup:
        backup.rename(destination)


def keep_backups(value=None):
    raw = str(
        value
        if value is not None
        else os.environ.get('CAPTCHA_PLUS_KEEP_BACKUPS', DEFAULT_KEEP_BACKUPS)
    )
    require(raw.isdecimal() and 1 <= int(raw) <= 20, 'Backup retention must be between 1 and 20.')
    return int(raw)


def mark_healthy(destination):
    (destination / HEALTHY).write_text('Passed the HTTP health check after installation.\n')


def prune_extension_backups(destination, keep):
    """After a verified installation, keep the newest `keep` retired copies.

    Only installer-managed siblings named <destination>-backup-* are
    considered. Failed candidates are never removed. The newest copy is
    always kept, so at least one recoverable backup remains.
    """
    keep = max(1, keep)
    candidates = []
    for entry in destination.parent.iterdir():
        if (
            not entry.name.startswith(destination.name + '-backup-')
            or entry.is_symlink()
            or not entry.is_dir()
        ):
            continue
        if not managed(entry) or (entry / FAILED).exists():
            continue
        # rename() updates ctime, so it orders copies by retirement time.
        candidates.append((entry.lstat().st_ctime_ns, entry))
    removed = []
    for _, entry in sorted(candidates, reverse=True)[keep:]:
        shutil.rmtree(entry)
        removed.append(entry.name)
    if removed:
        print('Removed', len(removed), 'older extension backup(s); kept the newest', keep)
    return removed


def version(path):
    return json.loads((path / 'package.json').read_text())['version']


def sudo_listing_allows(listing, command):
    """Whether a `sudo -ll` listing lets `command` run as root without a password."""
    decision = False
    for entry in re.split(r'^Sudoers entry:', listing, flags=re.M)[1:]:
        fields = {}
        commands = []
        in_commands = False
        for line in entry.splitlines():
            if in_commands and line.startswith(('\t', '        ')) and line.strip():
                commands.append(line.strip())
                continue
            in_commands = False
            key, sep, value = line.strip().partition(':')
            if not sep:
                continue
            if key == 'Commands':
                in_commands = True
            else:
                fields[key] = value.strip()
        runas = [v.strip() for v in fields.get('RunAsUsers', 'root').split(',')]
        if not ({'root', 'ALL'} & set(runas)):
            continue
        for item in commands:
            negated = item.startswith('!')
            if item.lstrip('!') in ('ALL', command):
                options = fields.get('Options', '').replace(',', ' ').split()
                decision = not negated and '!authenticate' in options
    return decision


class SystemdControl:
    """Authorize only service management, not npm or the installer itself."""

    def __init__(self, unit):
        require(
            re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', unit) and not unit.startswith('-'),
            'Specify a systemd .service unit name.',
        )
        self.unit = unit
        self.binary = shutil.which('systemctl')
        require(self.binary, 'systemctl not found; stop manually and use --stopped.')
        self.sudo = None
        self.passwordless = False
        if os.geteuid() != 0:
            self.sudo = shutil.which('sudo')
            require(self.sudo, 'sudo not found; stop manually and use --stopped.')
            # Some NOPASSWD policies authorize specific commands but reject
            # sudo -v (e.g. verifypw=all). Inspect exact command permissions.
            # Workers run the exact commands with fresh, noninteractive sudo.
            # A human-readable listing is not an execution authorization test.
            self.passwordless = os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1' or all(
                self.no_password(action) for action in ('stop', 'start')
            )
            if not self.passwordless:
                require(
                    os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1',
                    'Noninteractive service authorization unavailable; run the installer on the host to authorize updates.',
                )
                run(self.sudo, '-v')
            if os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1':
                for action in ('stop', 'start'):
                    run(self.sudo, '-n', '-l', '--', self.binary, action, self.unit, capture=True)

    def no_password(self, action):
        """True if sudoers lets this user run exactly `systemctl <action> <unit>` without a password.

        Reads the full `sudo -n -ll` listing, which sudo.ws and sudo-rs both
        print in the same entry format, without a password whenever any entry
        is NOPASSWD (sudo-rs prints no entries for a listing of one command).
        As in sudoers, the last entry matching the command decides. Only
        exact commands and ALL match; anything else counts as not granted,
        so the installer asks rather than guesses.
        """
        result = subprocess.run(
            [self.sudo, '-n', '-ll'],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={**os.environ, 'LC_ALL': 'C'},
        )
        return result.returncode == 0 and sudo_listing_allows(
            result.stdout, f'{self.binary} {action} {self.unit}'
        )

    def command(self, action):
        if self.sudo:
            # Refresh the existing timestamp; ask again only if it expired.
            if (
                not self.passwordless
                and subprocess.run(
                    [self.sudo, '-n', '-v'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                ).returncode
            ):
                require(
                    os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1',
                    'Service authorization expired',
                )
                run(self.sudo, '-v')
            if os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1':
                run(self.sudo, '-k', '-n', '--', self.binary, action, self.unit)
            else:
                run(self.sudo, '-n', '--', self.binary, action, self.unit)
        else:
            run(self.binary, action, self.unit)


def source_probe_config(host, unit):
    # Read only public listener coordinates. Do not expose credentials or use
    # externally supplied URLs for the local startup probe.
    code = """const fs=require('node:fs'),u=require('node:util');const p=process.argv[1];const e=fs.existsSync(p)?u.parseEnv(fs.readFileSync(p,'utf8')):{};console.log(JSON.stringify({PORT:e.PORT,BASE_PATH:e.BASE_PATH,HOST:e.HOST}));"""
    env = json.loads(run('node', '-e', code, host / '.env', capture=True))
    pid = run('systemctl', 'show', unit, '-p', 'MainPID', '--value', capture=True).strip()
    if pid.isdecimal() and int(pid) > 0:
        try:
            for item in (Path('/proc') / pid / 'environ').read_bytes().split(b'\0'):
                key, sep, value = item.partition(b'=')
                if sep and key in (b'PORT', b'BASE_PATH', b'HOST'):
                    env[key.decode()] = value.decode()
        except OSError:
            pass
    port = int(env.get('PORT') or 5577)
    require(1 <= port <= 65535, 'Invalid host listener port')
    base = (env.get('BASE_PATH') or '').strip('/')
    require(
        not base or re.fullmatch(r'[A-Za-z0-9._~/-]+', base),
        'Unsupported BASE_PATH for local health probe',
    )
    address = '::1' if env.get('HOST') in ('::', '::1') else '127.0.0.1'
    return address, port, '/' + base if base else ''


def check_source_http(unit, config):
    address, port, base = config
    for _ in range(30):
        conn = None
        try:
            conn = http.client.HTTPConnection(address, port, timeout=1.5)
            conn.request('GET', base + '/')
            response = conn.getresponse()
            status = response.status
            conn.close()
            if status == 200:
                conn = http.client.HTTPConnection(address, port, timeout=1.5)
                conn.request('GET', base + '/captcha-settings/')
                if (
                    conn.getresponse().status in (401, 403)
                    and subprocess.run(['systemctl', 'is-active', '--quiet', unit]).returncode == 0
                ):
                    print('HTTP startup probe passed.')
                    return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            if conn:
                conn.close()
        time.sleep(1)
    raise InstallError(
        'Updated service did not pass the local HTTP health check', 'health-check-failed'
    )


def source(args):
    check_node()
    host = detect_host(args.host)
    destination = (
        Path(os.path.abspath(Path(args.extension_dir).expanduser()))
        if args.extension_dir
        else host.parent / 'electerm-web-captcha-plus-installed'
    )
    if args.action == 'status':
        return source_locked(args, host, destination)
    with operation_lock(host / '.captcha-plus-install.lock'):
        return source_locked(args, host, destination)


def source_locked(args, host, destination):
    require(
        destination != host and host not in destination.parents and destination not in host.parents,
        'Extension must be in a separate directory outside the host.',
    )
    require(not destination.is_symlink(), 'Refusing a symlink installation path.')

    def register(action):
        return run('node', destination / 'scripts/manage-host.js', action, host)

    if args.action == 'status':
        print('Host:', host)
        if managed(destination):
            print('Extension version:', version(destination))
            register('status')
        else:
            print('No installer-managed extension.')
        return
    require(
        args.systemd or args.stopped,
        'Stop the host first and pass --stopped, or specify --systemd UNIT.',
    )
    if args.systemd:
        require(
            re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', args.systemd)
            and not args.systemd.startswith('-'),
            'Specify a systemd .service unit name.',
        )
    if args.action == 'uninstall':
        require(managed(destination), 'No installer-managed extension to unregister.')
        control = SystemdControl(args.systemd) if args.systemd else None
        if control:
            control.command('stop')
        try:
            register('uninstall')
        finally:
            if control:
                control.command('start')
        print('Code and security database retained.')
        return
    check_source_auth(host, args.auth_configured)
    require(args.action != 'upgrade' or managed(destination), 'Install first.')
    require(
        not destination.exists() or managed(destination),
        'Installation directory exists and is not managed.',
    )
    if (host / 'config.js').exists() or (host / 'config.js').is_symlink():
        require(
            managed(destination) and not (host / 'config.js').is_symlink(),
            'Existing custom config.js preserved; merge the extension manually.',
        )
        state = run('node', destination / 'scripts/manage-host.js', 'status', host, capture=True)
        require(
            'registration: managed' in state,
            'Existing custom config.js preserved; merge the extension manually.',
        )
    keep = keep_backups(getattr(args, 'keep_backups', None))
    noninteractive = os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1'
    probe = None
    if args.systemd:
        try:
            probe = source_probe_config(host, args.systemd)
        except InstallError:
            # Unattended upgrades need the probe; interactive installs proceed
            # without one and simply keep every backup.
            if noninteractive:
                raise
    stage = stage_release(
        destination,
        ref_for(args.version),
        tianai=args.tianai,
        previous=destination if managed(destination) else None,
    )
    backup = None
    swapped = False
    stopped = False
    control = None
    try:
        if args.systemd:
            control = SystemdControl(args.systemd)
            control.command('stop')
            stopped = True
        backup = activate(stage, destination)
        swapped = True
        register('install')
        healthy = False
        if control:
            control.command('start')
            if noninteractive:
                check_source_http(args.systemd, probe)
                healthy = True
    except BaseException:
        if swapped:
            if control and stopped:
                try:
                    control.command('stop')
                except subprocess.CalledProcessError:
                    print(
                        'Rollback could not stop the candidate service; inspect host before retrying.',
                        file=sys.stderr,
                    )
                    raise
            if not backup:
                with suppress(Exception):
                    register('uninstall')
            restore(destination, backup)
        if stopped:
            control.command('start')
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    if control and probe and not healthy:
        # Interactive installs keep their previous behaviour on a failed probe
        # (no automatic rollback) but never prune backups without one.
        try:
            check_source_http(args.systemd, probe)
            healthy = True
        except InstallError:
            print(
                'Warning: the service did not pass the HTTP health check; all backups are kept.',
                file=sys.stderr,
            )
    print('Installed:', version(destination), 'at', destination)
    if backup:
        print('Previous extension retained at:', backup)
    if healthy:
        mark_healthy(destination)
        prune_extension_backups(destination, keep)
    if not args.systemd:
        print('Restart the existing Electerm Web service to activate the extension.')


def compose_base(args):
    if args.compose_file:
        path = Path(args.compose_file).expanduser().resolve()
    else:
        candidates = [
            p
            for p in (
                Path.cwd() / name
                for name in (
                    'compose.yaml',
                    'compose.yml',
                    'docker-compose.yaml',
                    'docker-compose.yml',
                )
            )
            if p.is_file()
        ]
        require(
            len(candidates) == 1, 'Cannot uniquely detect a Compose file. Specify --compose-file.'
        )
        path = candidates[0].resolve()
    require(path.is_file(), 'Compose file not found.')
    cmd = ['docker', 'compose', '-f', str(path)]
    if args.project_name:
        cmd += ['-p', args.project_name]
    config = json.loads(run(*cmd, 'config', '--format', 'json', capture=True))
    services = config.get('services', {})
    eligible = [
        name
        for name, s in services.items()
        if re.fullmatch(
            r'(?:docker\.io/)?zxdong262/electerm-web(?::[^@ ]+|@sha256:[a-f0-9]+)?',
            s.get('image', ''),
        )
    ]
    name = args.service
    if not name:
        require(
            len(eligible) == 1,
            'Cannot uniquely detect the official Electerm Web service. Specify --service.',
        )
        name = eligible[0]
    require(
        name in eligible, 'Selected service must use the official zxdong262/electerm-web image.'
    )
    require(re.fullmatch(r'[A-Za-z0-9_-]+', name), 'Unsupported service name.')
    return path, cmd, name, services[name]


def docker_preflight(cmd, name, service, path, override):
    require(
        not service.get('build') and not service.get('entrypoint') and not service.get('command'),
        'Custom image build/command/entrypoint requires manual integration.',
    )
    require(
        not service.get('working_dir') or service['working_dir'] == DOCKER_HOST,
        'Custom working directory requires manual integration.',
    )
    environment = service.get('environment', {})
    require(
        str(environment.get('ENABLE_AUTH', '')) in ('1', 'true')
        and bool(environment.get('SERVER_PASS')),
        'Official Compose service must set ENABLE_AUTH=1 and SERVER_PASS.',
    )
    origin = environment.get('PUBLIC_ORIGIN') or ''
    if origin:
        parsed = urlsplit(origin)
        require(
            parsed.scheme == 'https'
            and parsed.hostname
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and not parsed.username
            and not parsed.password
            and origin == 'https://' + parsed.netloc
            and not any(c.isspace() for c in origin)
            and parsed.port != 443,
            'PUBLIC_ORIGIN must be empty or a canonical HTTPS origin without a path or trailing slash.',
        )
    db = environment.get('DB_PATH')
    require(db == DATA, 'For automatic installation, DB_PATH must be /home/electerm/data.')
    require(
        not environment.get('CAPTCHA_SETTINGS_DIR')
        or environment['CAPTCHA_SETTINGS_DIR'] == DATA + '/captcha-plus',
        'Existing custom CAPTCHA_SETTINGS_DIR requires manual integration.',
    )
    volumes = service.get('volumes', [])
    require(
        any(
            isinstance(v, dict)
            and v.get('target') == DATA
            and v.get('source')
            and not v.get('read_only')
            for v in volumes
        ),
        'A persistent writable data volume at /home/electerm/data is required.',
    )
    for v in volumes:
        target = v.get('target', '') if isinstance(v, dict) else ''
        for reserved in (DOCKER_HOST + '/config.js', MOUNT, DATA + '/captcha-plus'):
            require(
                not (
                    target
                    and (
                        target == reserved
                        or target.startswith(reserved + '/')
                        or (reserved.startswith(target.rstrip('/') + '/') and target != DATA)
                    )
                ),
                'Existing mount conflicts with extension registration; use manual integration.',
            )
    require(
        not service.get('configs') and not service.get('secrets'),
        'Custom Compose config/secret mounts require manual integration.',
    )
    ids = run(*cmd, 'ps', '-a', '-q', name, capture=True).split()
    require(len(ids) <= 1, 'Multiple replicas are not supported.')
    image = service['image']
    prior_mode = None
    if ids:
        # Refuse adoption when the existing container was launched with other
        # Compose files; we cannot reconstruct their environment or mounts.
        files = (
            run(
                'docker',
                'inspect',
                '--format',
                '{{index .Config.Labels "com.docker.compose.project.config_files"}}',
                ids[0],
                capture=True,
            )
            .strip()
            .split(',')
        )
        require(
            files == [str(path)] or (override.is_file() and files == [str(path), str(override)]),
            'Container uses other Compose files; preserve them and integrate manually.',
        )
        prior_mode = 'extension' if len(files) == 2 else 'base'
        prior_cmd = cmd + (['-f', str(override)] if prior_mode == 'extension' else [])
        config_hash = run(*prior_cmd, 'config', '--hash', name, capture=True).strip().split()
        live_hash = run(
            'docker',
            'inspect',
            '--format',
            '{{index .Config.Labels "com.docker.compose.config-hash"}}',
            ids[0],
            capture=True,
        ).strip()
        require(
            len(config_hash) == 2 and config_hash[0] == name and config_hash[1] == live_hash,
            'Compose configuration differs from the existing container; reconcile before proceeding.',
        )
        # Pin the image already used by the running service. No implicit host update.
        running_image = run(
            'docker', 'inspect', '--format', '{{.Image}}', ids[0], capture=True
        ).strip()
        tagged_image = run(
            'docker', 'image', 'inspect', '--format', '{{.Id}}', image, capture=True
        ).strip()
        require(
            running_image == tagged_image,
            'The image tag has changed since deployment; reconcile it before installing.',
        )
    else:
        if subprocess.run(
            ['docker', 'image', 'inspect', image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode:
            run('docker', 'pull', image)
    probe = """test "$(pwd)" = /app/electerm-web && test -f src/app/lib/browser-auth.js && grep -q getLoginExtension src/app/lib/extensions.js && test ! -e config.js && test ! -L config.js && node -e 'process.exit(+process.versions.node.split(".")[0]>=24?0:1)'"""
    run('docker', 'run', '--rm', '--entrypoint', 'sh', image, '-c', probe)
    return image, prior_mode


def compose_override(destination, name):
    return {
        'services': {
            name: {
                'volumes': [
                    {
                        'type': 'bind',
                        'source': str(destination),
                        'target': MOUNT,
                        'read_only': True,
                        'bind': {'create_host_path': False},
                    },
                    {
                        'type': 'bind',
                        'source': str(destination / 'docker-config.js'),
                        'target': DOCKER_HOST + '/config.js',
                        'read_only': True,
                        'bind': {'create_host_path': False},
                    },
                ]
            }
        }
    }


def check_http(cmd, name, extension):
    # Probe the service from inside its container without credentials.
    # A loaded management route must refuse unauthenticated access.
    probe = r"""const port=process.env.PORT||5577;
const base=(process.env.BASE_PATH||'').replace(/\/$/,'');
const url='http://127.0.0.1:'+port+base;
const expected=process.argv[1]==='1';
(async()=>{for(let i=0;i<30;i++){try{
 const root=await fetch(url+'/',{signal:AbortSignal.timeout(1500)});
 if(root.ok){if(!expected)process.exit(0);
 const settings=await fetch(url+'/captcha-settings/',{signal:AbortSignal.timeout(1500),redirect:'manual'});
 if(settings.status===401||settings.status===403)process.exit(0);}
 }catch{}await new Promise(r=>setTimeout(r,1000));}process.exit(1)})()"""
    run(*cmd, 'exec', '-T', name, 'node', '-e', probe, '1' if extension else '0')
    print('HTTP startup probe passed.')


def docker(args):
    path, cmd, name, service = compose_base(args)
    home = path.parent / ('.captcha-plus-' + name)
    require(not home.is_symlink(), 'Refusing symlink installer paths.')
    if args.action == 'status':
        return docker_locked(args, path, cmd, name, service, home)
    with operation_lock(home / 'install.lock'):
        return docker_locked(args, path, cmd, name, service, home)


def docker_locked(args, path, cmd, name, service, home):
    destination = home / 'extension'
    override = home / 'compose.override.json'
    require(
        not home.is_symlink() and not destination.is_symlink() and not override.is_symlink(),
        'Refusing symlink installer paths.',
    )
    combined = cmd + ['-f', str(override)]
    if args.action == 'status':
        if managed(destination) and override.is_file():
            print('Extension version:', version(destination))
            print('Compose override:', override)
            run(*combined, 'ps', name)
        else:
            print('No installer-managed Docker extension.')
        return
    if args.action == 'uninstall':
        require(
            managed(destination) and override.is_file(), 'No installer-managed Docker extension.'
        )
        require(
            json.loads(override.read_text()) == compose_override(destination, name),
            'Modified Compose override; preserve it for manual integration.',
        )
        # Recreate only the selected service from its original Compose configuration.
        docker_preflight(cmd, name, service, path, override)
        disabled = reserve_backup(home / 'compose.disabled.json')
        try:
            run(
                *cmd,
                'up',
                '-d',
                '--no-deps',
                '--pull',
                'never',
                '--force-recreate',
                '--wait',
                '--wait-timeout',
                '45',
                name,
            )
            check_http(cmd, name, False)
        except BaseException:
            run(*combined, 'up', '-d', '--no-deps', '--pull', 'never', '--force-recreate', name)
            raise
        override.rename(disabled)
        print('Extension unregistered; code, official data volume and security database retained.')
        return
    require(
        args.action != 'upgrade' or (managed(destination) and override.is_file()), 'Install first.'
    )
    require(
        not destination.exists() or managed(destination), 'Unmanaged extension directory exists.'
    )
    require(
        not override.exists()
        or (
            managed(destination)
            and json.loads(override.read_text()) == compose_override(destination, name)
        ),
        'Unmanaged or modified Compose override exists; preserve it for manual integration.',
    )
    keep = keep_backups(getattr(args, 'keep_backups', None))
    image, prior_mode = docker_preflight(cmd, name, service, path, override)
    require(
        not override.with_suffix('.tmp').exists(),
        'Stale override temporary file; inspect it before retrying.',
    )
    stage = stage_release(
        destination,
        ref_for(args.version),
        docker_image=image,
        tianai=args.tianai,
        previous=destination if managed(destination) else None,
    )
    (stage / 'docker-config.js').write_text(
        '// Managed by Electerm Web CAPTCHA Plus installer.\nimport { createExtension } from "file://'
        + MOUNT
        + '/index.js"\nexport const extensions = [createExtension()]\n'
    )
    home.mkdir(parents=True, exist_ok=True)
    old_override = override.read_bytes() if override.exists() else None
    backup = None
    swapped = False
    try:
        backup = activate(stage, destination)
        swapped = True
        temporary = override.with_suffix('.tmp')
        require(
            not temporary.exists(), 'Stale override temporary file; inspect it before retrying.'
        )
        with temporary.open('x') as handle:
            json.dump(compose_override(destination, name), handle, indent=2)
        temporary.replace(override)
        run(*combined, 'config', '--quiet')
        run(
            *combined,
            'up',
            '-d',
            '--no-deps',
            '--pull',
            'never',
            '--force-recreate',
            '--wait',
            '--wait-timeout',
            '45',
            name,
        )
        check_http(combined, name, True)
        run(
            *combined,
            'exec',
            '-T',
            name,
            'node',
            '-e',
            "const p=require('/opt/electerm-captcha-plus/package.json'); console.log('Extension version:',p.version)",
        )
        mark_healthy(destination)
    except BaseException:
        if swapped:
            restore(destination, backup)
            override.with_suffix('.tmp').unlink(missing_ok=True)
            if old_override is None:
                override.unlink(missing_ok=True)
            else:
                override.write_bytes(old_override)
            rollback = combined if prior_mode == 'extension' else cmd
            if prior_mode:
                run(*rollback, 'up', '-d', '--no-deps', '--pull', 'never', '--force-recreate', name)
            else:
                run(*cmd, 'rm', '-s', '-f', name)
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    if backup:
        print('Previous extension retained at:', backup)
    prune_extension_backups(destination, keep)
    print('Keep the generated Compose override for future docker compose commands:', override)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['source', 'docker'])
    parser.add_argument(
        'action',
        choices=[
            'install',
            'upgrade',
            'status',
            'uninstall',
            'repair-ip',
            'authorize-repair',
            'revoke-repair',
        ],
    )
    parser.add_argument(
        '--domain',
        help='Exact public hostname for local Nginx IP repair or one-time web authorization',
    )
    parser.add_argument('--version', help='Exact release tag; default: current checkout HEAD')
    parser.add_argument(
        '--tianai',
        action='store_true',
        help='Prepare optional Java runtime; existing private runtime is inherited',
    )
    parser.add_argument(
        '--online-update', action='store_true', help='Configure the persistent host updater'
    )
    parser.add_argument(
        '--authorize-online-update',
        action='store_true',
        help='Explicitly authorize exact target service stop/start without a password',
    )
    parser.add_argument('--host')
    parser.add_argument('--extension-dir')
    parser.add_argument('--systemd')
    parser.add_argument('--stopped', action='store_true')
    parser.add_argument(
        '--keep-backups',
        help='Known-good extension backups kept after a verified install (1-20, default 2)',
    )
    parser.add_argument(
        '--auth-configured',
        action='store_true',
        help='Acknowledge host auth configured outside .env',
    )
    parser.add_argument('--compose-file')
    parser.add_argument('--service')
    parser.add_argument('--project-name')
    args = parser.parse_args()
    try:
        if args.action == 'revoke-repair':
            require(args.mode == 'source', 'Web repair exists only for source deployments')
            from proxy_web import revoke
            from quick_install import systemd_candidates

            args.host = str(detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            if revoke(args):
                control = SystemdControl(args.systemd)
                control.command('stop')
                control.command('start')
                check_source_http(args.systemd, source_probe_config(Path(args.host), args.systemd))
            print('Web proxy repair: revoked / 网页修复授权已撤销')
            return 0
        if args.action == 'authorize-repair':
            require(args.mode == 'source', 'Web repair exists only for source deployments')
            from provision_updater import provision
            from proxy_web import configure
            from quick_install import systemd_candidates

            args.host = str(detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            destination = (
                Path(args.extension_dir).expanduser().absolute()
                if args.extension_dir
                else Path(args.host).parent / 'electerm-web-captcha-plus-installed'
            )
            require(
                managed(destination)
                and tuple(map(int, version(destination).split('.'))) >= (0, 6, 6),
                'Upgrade the installed extension to v0.6.6 or later first',
            )
            settings = provision(args)
            require(configure(args, settings, args.domain), 'Web repair not authorized')
            return 0
        if args.action == 'repair-ip':
            require(
                args.mode == 'source',
                'Automatic proxy repair currently supports source deployment only',
            )
            from proxy_web import terminal_repair
            from quick_install import systemd_candidates

            args.host = str(detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            terminal_repair(args)
            return 0
        (source if args.mode == 'source' else docker)(args)
        if args.action == 'uninstall':
            try:
                from provision_updater import disable

                disable(args)
            except (InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                print(
                    'Online update: could not disable updater; check host service: ' + str(exc),
                    file=sys.stderr,
                )
            if args.mode == 'source':
                try:
                    from proxy_web import revoke

                    revoke(args)
                except (InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                    print(
                        'Web proxy repair: not fully revoked; rerun "install.sh source revoke-repair": '
                        + str(exc),
                        file=sys.stderr,
                    )
        if args.online_update and args.action in ('install', 'upgrade'):
            try:
                from provision_updater import provision

                settings = provision(args)
            except (InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                print('Online update: not enabled; ' + str(exc), file=sys.stderr)
                print(
                    'Extension installation succeeded. Terminal upgrades remain available.',
                    file=sys.stderr,
                )
            else:
                if args.mode == 'source':
                    try:
                        from proxy_web import configure

                        configure(args, settings, args.domain)
                    except (InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                        print('Web proxy repair: not authorized; ' + str(exc), file=sys.stderr)
    except (InstallError, OSError, subprocess.CalledProcessError, ValueError) as exc:
        print('Installation manager:', str(exc), file=sys.stderr)
        code = getattr(exc, 'code', None)
        return (
            EXIT_INSTALLER_BUSY
            if code == 'installer-busy'
            else EXIT_HEALTH_CHECK
            if code == 'health-check-failed'
            else 1
        )
    return 0


if __name__ == '__main__':
    # Provisioning imports the same installer module and exception class.
    sys.modules.setdefault('install', sys.modules[__name__])
    sys.exit(main())
