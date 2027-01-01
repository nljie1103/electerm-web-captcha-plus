"""Interactive entry point for the pinned release installer."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from manager import (
    common,
    components,
    compose_registration,
    deploy,
    docker_install,
    host_compat,
    host_env,
    lang,
    messages,
    preflight,
    standalone,
)

COMPOSE_NAMES = ('compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml')


def ask(tty, prompt, default=None):
    suffix = f' [{default}]' if default is not None else ''
    tty.write(lang.pick(prompt) + suffix + ': ')
    tty.flush()
    line = tty.readline()
    if not line:
        raise common.InstallError('Input closed; no automatic confirmation.')
    return line.strip() or default or ''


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
                [*standalone.command(path), 'config', '--images'],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            if any(
                host_compat.OFFICIAL_IMAGE.fullmatch(image.strip())
                for image in result.stdout.splitlines()
            ):
                eligible.append(path)
        except (OSError, subprocess.SubprocessError):
            pass
    # Containers started with docker run; each has a record instead of a file.
    return eligible + [p for p in standalone.candidates() if p not in eligible]


def candidate_text(kind, path):
    """A candidate with what tells it apart from the others (manager/overview.py)."""
    if not kind:
        return str(path)
    try:
        import tui
        from manager import overview

        return tui.deployment_label(overview.Plain(), kind, path)
    except Exception:  # noqa: BLE001 - the list must still be shown
        return str(path)


def choose_path(tty, candidates, label, kind=None):
    if len(candidates) == 1:
        return candidates[0]
    for i, path in enumerate(candidates, 1):
        tty.write(f'  {i}. {candidate_text(kind, path)}\n')
    default = '1' if len(candidates) == 1 else None
    choice = ask(tty, label + '（' + lang.t('编号或完整路径', 'number or path') + '）', default)
    if choice.isdecimal() and 1 <= int(choice) <= len(candidates):
        return candidates[int(choice) - 1]
    if not choice:
        raise common.InstallError('Specify a path.')
    return Path(choice).expanduser().resolve()


def compose_project(path):
    # Reuse an existing Compose project name when it can be identified uniquely.
    if standalone.is_record(path):
        return standalone.project(path.parent.name)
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
    """Ask for a new Docker deployment's facts and components, then let install.py
    show the one complete plan, confirm it once and carry it out."""
    common.require(shutil.which('docker'), 'Install Docker Engine and Compose first.')
    directory = ask(
        tty,
        '新部署目录 / New deployment directory',
        str(Path.home() / 'electerm-captcha-deploy'),
    )
    common.require(
        not Path(directory).expanduser().exists() and not Path(directory).expanduser().is_symlink(),
        'New deployment directory must not exist; no existing files are overwritten.',
    )
    port = ask(tty, '本地监听端口 / Local port', '8082')
    origin = ask(
        tty,
        'HTTPS 登录域名，建议只用一个，例如 https://login.example.com（没有则留空） / HTTPS login domain, one is recommended (optional)',
    )
    chosen = choose_components(tty, Path(directory).expanduser().absolute())
    if chosen is None:
        return
    common.run(
        'bash',
        common.ROOT / 'install.sh',
        'docker',
        'create',
        '--directory',
        directory,
        '--port',
        port,
        *(['--origin', origin] if origin else []),
        *chosen,
    )


def choose_components(tty, where):
    """The component screen of the management menu for a deployment in where;
    the installer's options, or None (back)."""
    import tui

    class Bilingual(tui.UI):
        def t(self, zh, en):
            return lang.t(zh, en)

    version = preflight.target_version(SimpleNamespace(version=None))
    try:
        chosen = components.choose(Bilingual(tty, 'zh', False), version, where)
    except EOFError:
        raise common.InstallError('Input closed; no automatic confirmation.') from None
    return None if chosen is components.BACK else components.flags(chosen)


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
        cmd = standalone.command(path, project)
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
            if host_compat.OFFICIAL_IMAGE.fullmatch(service.get('image', ''))
        ]
        if len(eligible) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]+', eligible[0]):
            return False
        home = path.parent / ('.captcha-plus-' + eligible[0])
        dest = home / 'extension'
        override = home / docker_install.LEGACY_OVERRIDE
        if home.is_symlink() or not deploy.managed(dest):
            return False
        # Registered in the Compose file itself, or (before 0.9.0) by the override.
        if compose_registration.status(path, home)[0] == 'registered':
            return True
        return (
            not override.is_symlink()
            and override.is_file()
            and docker_install.managed_override(override, dest, eligible[0])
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
    """Find the deployment, pick install or upgrade, and hand over to install.py.

    Questions are asked only where detection is ambiguous. install.py then
    shows the run's whole plan (backups, restarts, components, permissions)
    and asks for its single confirmation.
    """
    sources = source_candidates()
    composes = compose_candidates()
    tty.write(
        '\nElecterm Web CAPTCHA Plus · '
        + lang.t('一键安装', 'Quick setup')
        + '\n'
        + {
            'zh': '先只读检测，再显示一份完整计划，确认一次后执行；确认前不做任何更改。\n',
            'en': 'Inspects first, then shows one complete plan and asks once; nothing changes before you confirm.\n',
        }.get(
            lang.current(),
            '先只读检测，再显示一份完整计划，确认一次后执行；确认前不做任何更改。\n'
            'Inspects first, then shows one complete plan and asks once; nothing changes before you confirm.\n',
        )
    )
    mode = (
        'docker'
        if len(composes) == 1 and not sources
        else 'source'
        if len(sources) == 1 and not composes
        else None
    )
    if not mode:
        tty.write(
            lang.pick(
                '  1. 已有 Docker 部署（Compose 或独立容器） / Existing Docker deployment (Compose or a standalone container)\n'
                '  2. 已有源码部署 / Existing source host\n'
                '  3. 全新 Docker 部署 / New Docker deployment\n'
                '  0. 退出 / Exit\n'
            )
        )
        default = '1' if composes and not sources else '2' if sources and not composes else None
        choice = ask(tty, '选择 / Select', default)
        if choice == '0':
            return
        if choice == '3':
            return create_new(tty)
        common.require(choice in ('1', '2'), 'Choose 1, 2, 3 or 0.')
        mode = 'docker' if choice == '1' else 'source'
    if mode == 'docker':
        path = choose_path(tty, composes, 'Docker', 'docker')
        action = 'upgrade' if compose_registered(path) else 'install'
        args = ['docker', action, '--compose-file', str(path)]
        project = compose_project(path)
        if project:
            args += ['--project-name', project]
        tty.write(f'Docker: {path}\n')
    else:
        host = choose_path(tty, sources, 'Electerm Web directory', 'source')
        action = 'upgrade' if source_registered(host) else 'install'
        args = ['source', action, '--host', str(host)]
        tty.write(lang.t('源码部署', 'Source deployment') + f': {host}\n')
        data = source_data_path(host)
        if data:
            tty.write(lang.t('数据目录（.env）', 'Configured data directory') + f': {data}\n')
        unit = choose_unit(tty, host)
        args += ['--systemd', unit] if unit else ['--stopped']
    if action == 'install':
        # An upgrade keeps the components and permissions as they are.
        chosen = choose_components(tty, (path if mode == 'docker' else host).parent)
        if chosen is None:
            return
        args += chosen
    tty.write(
        lang.t('将升级', 'Upgrading') + '\n'
        if action == 'upgrade'
        else lang.t('将安装', 'Installing') + '\n'
    )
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
        print('Quick setup:', messages.explain(exc), file=sys.stderr)
        print(
            'Use explicit install.sh source/docker arguments for non-interactive deployment.',
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
