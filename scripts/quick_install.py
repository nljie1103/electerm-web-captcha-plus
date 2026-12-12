"""Interactive entry point for the pinned release installer."""

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

from manager import common, deploy, docker_install, host_compat, host_env

COMPOSE_NAMES = ('compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml')
OFFICIAL_TAG = '6.3.6'


def ask(tty, prompt, default=None):
    suffix = f' [{default}]' if default is not None else ''
    tty.write(prompt + suffix + ': ')
    tty.flush()
    line = tty.readline()
    if not line:
        raise common.InstallError('Input closed; no automatic confirmation.')
    return line.strip() or default or ''


def confirm(tty, prompt):
    if ask(tty, prompt + ' (Y/n)', 'Y').lower() not in ('y', 'yes'):
        raise common.InstallError('Cancelled.')


def query_systemd(*args):
    try:
        return subprocess.run(
            ['systemctl', *args], check=False, capture_output=True, text=True, timeout=10
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ''


def systemd_units():
    # Include stopped/disabled installed units as well as loaded transient units.
    units = set()
    for cmd in (
        ('list-unit-files', '--type=service', '--no-legend', '--no-pager'),
        ('list-units', '--type=service', '--all', '--plain', '--no-legend', '--no-pager'),
    ):
        for line in query_systemd(*cmd).splitlines():
            fields = line.split()
            if (
                fields
                and re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', fields[0])
                and not fields[0].startswith('-')
                and not fields[0].endswith('@.service')
            ):
                units.add(fields[0])
    records = {}
    names = sorted(units)
    # Batched read-only metadata; never print ExecStart or environment secrets.
    for offset in range(0, len(names), 50):
        output = query_systemd(
            'show',
            '--no-pager',
            '-p',
            'Id',
            '-p',
            'LoadState',
            '-p',
            'WorkingDirectory',
            '-p',
            'ExecStart',
            '-p',
            'User',
            *names[offset : offset + 50],
        )
        for block in output.strip().split('\n\n'):
            record = dict(line.split('=', 1) for line in block.splitlines() if '=' in line)
            if record.get('Id') and record.get('LoadState') == 'loaded':
                records[record['Id']] = record
    return records


def unit_matches_host(record, host):
    cwd = record.get('WorkingDirectory', '')
    if not cwd.startswith('/') or Path(cwd).resolve() != host.resolve():
        return False
    command = record.get('ExecStart', '')
    # Match direct node entry points or the documented npm/script launcher.
    # Unknown wrappers are left for manual selection, not guessed by unit name.
    argv = re.search(r'argv\[\]=(.*?)(?: ;|$)', command)
    if not argv:
        return False
    try:
        import shlex

        words = shlex.split(argv.group(1))
    except ValueError:
        return False
    if not words:
        return False
    executable = Path(words[0]).name
    if executable in ('node', 'nodejs'):
        entry = (host / host_compat.APP_ENTRY).resolve()
        return any(
            (host / word).resolve() == entry for word in words[1:] if not word.startswith('-')
        )
    if executable in ('npm', 'npm-cli.js'):
        return words[1:3] == ['run', 'prod']
    return (host / words[0]).resolve() == (host / 'run-electerm-web.sh').resolve()


def systemd_candidates(host):
    return sorted(
        unit for unit, record in systemd_units().items() if unit_matches_host(record, host)
    )


def source_candidates():
    locations = (
        Path.cwd(),
        Path.cwd() / 'electerm-web',
        Path.home() / 'electerm-web',
        Path('/opt/electerm-web'),
        Path('/app/electerm-web'),
    )
    discovered = [
        Path(record['WorkingDirectory'])
        for record in systemd_units().values()
        if record.get('WorkingDirectory', '').startswith('/')
    ]
    return sorted({p.resolve() for p in (*locations, *discovered) if host_env.host_ok(p)})


def compose_candidates():
    dirs = (
        Path.cwd(),
        Path.cwd() / 'electerm-web',
        Path.home() / 'electerm-web',
        Path('/opt/electerm'),
        Path('/opt/electerm-web'),
        Path('/app/electerm-web'),
    )
    candidates = {
        (p / name).resolve() for p in dirs for name in COMPOSE_NAMES if (p / name).is_file()
    }
    # Compose reports project names and file paths; do not inspect environment values.
    if shutil.which('docker'):
        try:
            result = subprocess.run(
                ['docker', 'compose', 'ls', '--all', '--format', 'json'],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            for project in json.loads(result.stdout):
                files = project.get('ConfigFiles', '').split(',')
                base = Path(files[0]) if files and files[0] else None
                if (
                    base
                    and base.is_file()
                    and (
                        len(files) == 1
                        or (
                            len(files) == 2
                            and Path(files[1]).name == 'compose.override.json'
                            and Path(files[1]).parent.name.startswith('.captcha-plus-')
                        )
                    )
                ):
                    candidates.add(base.resolve())
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    # Avoid auto-selecting unrelated Compose projects. Read images only.
    if not shutil.which('docker'):
        return []
    eligible = []
    for path in sorted(candidates):
        try:
            result = subprocess.run(
                ['docker', 'compose', '-f', str(path), 'config', '--images'],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if any(
                re.fullmatch(
                    r'(?:docker\.io/)?zxdong262/electerm-web(?::[^@ ]+|@sha256:[a-f0-9]+)?',
                    image.strip(),
                )
                for image in result.stdout.splitlines()
            ):
                eligible.append(path)
        except (OSError, subprocess.SubprocessError):
            pass
    return eligible


def choose_path(tty, candidates, label):
    if len(candidates) == 1:
        return candidates[0]
    for i, path in enumerate(candidates, 1):
        tty.write(f'  {i}. {path}\n')
    default = '1' if len(candidates) == 1 else None
    choice = ask(tty, label + '（编号或完整路径 / number or path）', default)
    if choice.isdecimal() and 1 <= int(choice) <= len(candidates):
        return candidates[int(choice) - 1]
    if not choice:
        raise common.InstallError('Specify a path.')
    return Path(choice).expanduser().resolve()


def compose_project(path):
    # Reuse an existing Compose project name when it can be identified uniquely.
    try:
        result = subprocess.run(
            ['docker', 'compose', 'ls', '--all', '--format', 'json'],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        names = {
            p['Name']
            for p in json.loads(result.stdout)
            if p.get('ConfigFiles', '').split(',')[0] == str(path)
        }
        if len(names) == 1:
            return names.pop()
        if len(names) > 1:
            raise common.InstallError(
                'Multiple Compose projects use this file; specify --project-name explicitly.'
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def create_new(tty):
    common.require(shutil.which('docker'), 'Install Docker Engine and Compose first.')
    common.run('docker', 'compose', 'version')
    target = (
        Path(
            ask(
                tty,
                '新部署目录 / New deployment directory',
                str(Path.home() / 'electerm-captcha-deploy'),
            )
        )
        .expanduser()
        .absolute()
    )
    common.require(
        not target.exists() and not target.is_symlink(),
        'New deployment directory must not exist; no existing files are overwritten.',
    )
    port = ask(tty, '本地监听端口 / Local port', '8082')
    common.require(port.isdecimal() and 1024 <= int(port) <= 65535, 'Port must be 1024–65535.')
    origin = ask(tty, 'HTTPS 反代域名（没有则留空） / HTTPS origin (optional)')
    if origin:
        from urllib.parse import urlsplit

        u = urlsplit(origin)
        common.require(
            u.scheme == 'https'
            and u.hostname
            and not u.path
            and not u.query
            and not u.fragment
            and not u.username
            and not u.password
            and u.port != 443
            and origin == 'https://' + u.netloc
            and not any(c.isspace() or c in '#$' for c in origin),
            'Use an exact HTTPS origin without a path or trailing slash.',
        )
    tty.write(
        f'Official image: zxdong262/electerm-web:{OFFICIAL_TAG}\n'
        f'Local address: http://127.0.0.1:{port}\n'
        'A random administrator password will be stored in a private .env file.\n'
    )
    confirm(tty, '创建并启动新服务？ / Create and start this service?')
    tianai = ask(tty, '安装天爱 Java？ / Prepare Tianai Java? (Y/n)', 'Y').lower() in ('y', 'yes')
    target.mkdir(parents=True, mode=0o700, exist_ok=False)
    config = target / 'compose.yml'
    # A new project must not accidentally reuse a stopped project's named volume.
    project = 'electerm-captcha-' + secrets.token_hex(6)
    config.write_text(
        'name: ' + project + '\n' + (common.ROOT / 'examples/docker-compose.yml').read_text()
    )
    envfile = target / '.env'
    fd = os.open(envfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write('SERVER_PASS=' + secrets.token_urlsafe(32) + '\n')
        f.write('PUBLIC_ORIGIN=' + origin + '\n')
        f.write('ELECTERM_WEB_PORT=' + port + '\n')
        f.write('ELECTERM_WEB_TAG=' + OFFICIAL_TAG + '\n')
    # Caller shell variables must not override new deployment credentials.
    for key in (
        'SERVER_PASS',
        'PUBLIC_ORIGIN',
        'ELECTERM_WEB_PORT',
        'ELECTERM_WEB_TAG',
        'COMPOSE_PROJECT_NAME',
        'COMPOSE_FILE',
        'COMPOSE_ENV_FILES',
        'COMPOSE_DISABLE_ENV_FILE',
    ):
        os.environ.pop(key, None)
    args = ['docker', 'install', '--compose-file', config]
    if tianai:
        args += ['--tianai']
    args += ['--online-update']
    common.run('bash', common.ROOT / 'install.sh', *args)
    tty.write(
        f'\n部署成功 / Deployed: {origin or f"http://127.0.0.1:{port}"}\n'
        f'管理员密码保存在 / Administrator password saved in: {envfile}\n'
        'Use a trusted HTTPS reverse proxy for remote access.\n'
    )


def source_registered(host):
    dest = host.parent / 'electerm-web-captcha-plus-installed'
    if not deploy.managed(dest):
        return False
    try:
        return 'registration: managed' in common.run(
            'node', dest / 'scripts/manage-host.js', 'status', host, capture=True
        )
    except (OSError, subprocess.SubprocessError):
        return False


def compose_registered(path):
    try:
        project = compose_project(path)
        cmd = ['docker', 'compose', '-f', str(path)]
        if project:
            cmd += ['-p', project]
        config = json.loads(
            subprocess.run(
                [*cmd, 'config', '--format', 'json'],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
        )
        eligible = [
            name
            for name, service in config.get('services', {}).items()
            if re.fullmatch(
                r'(?:docker\.io/)?zxdong262/electerm-web(?::[^@ ]+|@sha256:[a-f0-9]+)?',
                service.get('image', ''),
            )
        ]
        if len(eligible) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]+', eligible[0]):
            return False
        home = path.parent / ('.captcha-plus-' + eligible[0])
        dest = home / 'extension'
        override = home / 'compose.override.json'
        return (
            not home.is_symlink()
            and deploy.managed(dest)
            and not override.is_symlink()
            and override.is_file()
            and json.loads(override.read_text())
            == docker_install.compose_override(dest, eligible[0])
        )
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError):
        return False


def source_data_path(host):
    # .env is parsed as data, not sourced. Service-level overrides may differ.
    code = """const fs=require('node:fs'),u=require('node:util'),p=require('node:path');
const f=process.argv[1]; if(fs.existsSync(f)){
const e=u.parseEnv(fs.readFileSync(f,'utf8'));
if(e.DB_PATH && p.isAbsolute(e.DB_PATH))console.log(p.normalize(e.DB_PATH));}"""
    try:
        path = subprocess.run(
            ['node', '-e', code, str(host / '.env')],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        if path.startswith('/') and not any(ord(c) < 32 or ord(c) == 127 for c in path):
            return path
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def choose_unit(tty, host):
    units = systemd_candidates(host)
    if len(units) == 1:
        return units[0]
    for i, unit in enumerate(units, 1):
        tty.write(f'  {i}. {unit}\n')
    unit = ask(
        tty, 'systemd 服务名或编号（手动停机则留空） / systemd unit or number (blank if stopped)'
    )
    if unit.isdecimal() and 1 <= int(unit) <= len(units):
        return units[int(unit) - 1]
    return unit


def wizard(tty):
    sources = source_candidates()
    composes = compose_candidates()
    tty.write(
        '\nElecterm Web CAPTCHA Plus · 一键安装 / Quick setup\n'
        '现有宿主必须已备份，保留主机恢复权限；仅服务管理可能需要系统授权。\n'
        'Back up existing data. Only service management may require system authorization.\n'
        '安装及升级默认启用在线更新服务，若需要一次性停启授权将单独确认。\n'
        'Install and upgrade enable the host updater; any required service authorization is confirmed separately.\n'
    )
    mode = (
        '1'
        if len(composes) == 1 and not sources
        else '2'
        if len(sources) == 1 and not composes
        else None
    )
    if mode:
        tty.write(
            '已识别源码部署 / Detected source deployment\n'
            if mode == '2'
            else '已识别 Compose 部署 / Detected Compose deployment\n'
        )
        registered = (
            source_registered(sources[0]) if mode == '2' else compose_registered(composes[0])
        )
        default = 'upgrade' if registered else 'install'
        action = ask(tty, '操作 / Action (install/upgrade/status/uninstall/other/exit)', default)
        if action == 'exit':
            return
        if action == 'other':
            mode = None
    if not mode:
        tty.write(
            '  1. 已有 Docker Compose / Existing Compose\n'
            '  2. 已有源码部署 / Existing source host\n'
            '  3. 全新 Docker 部署 / New Docker deployment\n'
            '  0. 退出 / Exit\n'
        )
        default = '1' if composes and not sources else '2' if sources and not composes else None
        mode = ask(tty, '选择 / Select', default)
        if mode == '0':
            return
        if mode == '3':
            return create_new(tty)
        common.require(mode in ('1', '2'), 'Choose 1, 2, 3 or 0.')
        action = ask(tty, '操作 / Action (install/upgrade/status/uninstall)', 'install')
    common.require(action in ('install', 'upgrade', 'status', 'uninstall'), 'Invalid action.')
    if mode == '1':
        path = choose_path(tty, composes, 'Compose file')
        registered = compose_registered(path) if action == 'install' else action == 'upgrade'
        args = ['docker', action, '--compose-file', str(path)]
        project = compose_project(path)
        if project:
            args += ['--project-name', project]
        if action != 'status':
            confirm(
                tty,
                '确认已备份，允许重建选定容器？ / Backed up and allow selected service recreation?',
            )
    else:
        host = choose_path(tty, sources, 'Electerm Web directory')
        registered = source_registered(host) if action == 'install' else action == 'upgrade'
        args = ['source', action, '--host', str(host)]
        data = source_data_path(host)
        if data:
            tty.write(f'数据目录（.env） / Configured data directory: {data}\n')
        if action != 'status':
            unit = choose_unit(tty, host)
            if unit:
                args += ['--systemd', unit]
                confirm(
                    tty,
                    '确认已备份，允许停止并重启该服务 '
                    + unit
                    + '？ / Backed up and allow service restart?',
                )
            else:
                confirm(tty, '确认已备份且宿主已经停止？ / Backed up and host is stopped?')
                args += ['--stopped']
    if action in ('install', 'upgrade'):
        if action == 'install' and not registered:
            if ask(tty, '安装天爱 Java？ / Prepare Tianai Java? (Y/n)', 'Y').lower() in (
                'y',
                'yes',
            ):
                args += ['--tianai']
        else:
            tty.write(
                '自动继承已安装的天爱环境 / Preserve existing Tianai runtime automatically.\n'
            )
        args += ['--online-update']
    common.run('bash', common.ROOT / 'install.sh', *args)


def main():
    try:
        with open('/dev/tty', encoding='utf-8') as reader, open(
            '/dev/tty', 'w', encoding='utf-8', buffering=1
        ) as writer:

            class Terminal:
                readline = reader.readline
                write = writer.write
                flush = writer.flush

            wizard(Terminal())
    except (common.InstallError, OSError, subprocess.CalledProcessError, ValueError) as exc:
        print('Quick setup:', exc, file=sys.stderr)
        print(
            'Use explicit install.sh source/docker arguments for non-interactive deployment.',
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
