"""The persistent management command, electerm-captcha.

A successful interactive install or upgrade records its deployment here and
writes a small launcher: /usr/local/bin/electerm-captcha for root, otherwise
~/.local/bin/electerm-captcha (no sudo). The launcher runs
scripts/manage_cli.py from an installed copy of the extension, so it works
offline and without Electerm Web running; it never installs anything when it
starts. Uninstalling a deployment removes its record, and the launcher goes
with the last one. A file of that name that this installer did not write is
never replaced or removed.
"""

import json
import os
import shlex
import tempfile
from pathlib import Path

NAME = 'electerm-captcha'
MARK = '# electerm-captcha-plus management command (written by the installer)'
STATE = Path.home() / '.local' / 'state' / 'electerm-captcha-plus'
REGISTRY = 'installations.json'
PLAN_KEY = 'management-command'
REMOVE_KEY = 'management-command-record'


def bin_dir():
    return Path('/usr/local/bin') if os.geteuid() == 0 else Path.home() / '.local' / 'bin'


def launcher_path():
    return bin_dir() / NAME


def registry_path():
    return STATE / REGISTRY


def load():
    """The recorded deployments: [{kind, path, service, project, unit, destination}]."""
    try:
        data = json.loads(registry_path().read_text())
    except (OSError, ValueError):
        return []
    out = []
    for item in data.get('installations', []) if isinstance(data, dict) else []:
        if (
            isinstance(item, dict)
            and item.get('kind') in ('docker', 'source')
            and isinstance(item.get('path'), str)
            and isinstance(item.get('destination'), str)
            and item['path'].startswith('/')
            and item['destination'].startswith('/')
        ):
            out.append(
                {
                    'kind': item['kind'],
                    'path': item['path'],
                    'service': item.get('service')
                    if isinstance(item.get('service'), str)
                    else None,
                    'project': item.get('project')
                    if isinstance(item.get('project'), str)
                    else None,
                    'unit': item.get('unit') if isinstance(item.get('unit'), str) else None,
                    'destination': item['destination'],
                }
            )
    return reconcile(out)


def canonical(path):
    """One spelling per file: links and relative parts resolved.

    Records written before v0.11.0 kept the path as typed, so a Compose file
    reached through a linked directory was recorded twice under two names.
    """
    return os.path.realpath(path)


def key(entry):
    """What makes two records the same deployment (never a domain or a container)."""
    return (entry['kind'], canonical(entry['path']), entry.get('service'), entry.get('unit'))


def reconcile(entries):
    """Merge records of one deployment; the latest record of each one wins.

    Records of different deployments, and records whose files are gone, are
    kept as they are: nothing ambiguous is dropped.
    """
    latest = {}
    for item in entries:
        latest[key(item)] = {**item, 'path': canonical(item['path'])}
    return list(latest.values())


def _write_private(path, text, mode):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as out:
            out.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save(entries):
    _write_private(registry_path(), json.dumps({'installations': entries}, indent=2) + '\n', 0o600)


def same(a, b):
    return key(a) == key(b)


def entry(kind, path, destination, service=None, project=None, unit=None):
    return {
        'kind': kind,
        'path': canonical(path),
        'service': service,
        'project': project,
        'unit': unit,
        'destination': str(Path(os.path.abspath(destination))),
    }


def launcher_text(destinations):
    """A POSIX sh launcher that runs the first intact installed copy.

    As root it runs only a copy whose scripts are owned by root and not
    writable by group or others; otherwise only one owned by the caller.
    """
    lines = [
        '#!/bin/sh',
        MARK,
        '# Remove with: install.sh <mode> uninstall (or electerm-captcha uninstall).',
        'set -u',
        'me=$(id -u)',
        'for dir in ' + ' '.join(shlex.quote(d) for d in destinations) + '; do',
        '  cli="$dir/scripts/manage_cli.py"',
        '  [ -f "$cli" ] || continue',
        '  bad=$(find "$dir" "$dir/scripts" "$dir/scripts/manager" "$dir/install.sh" -maxdepth 1'
        ' \\( ! -user "$me" -o -perm -0020 -o -perm -0002 \\) -print 2>/dev/null | head -n 1)',
        '  if [ -n "$bad" ]; then',
        '    echo "electerm-captcha: skipping $dir (not owned by this user or writable by others: $bad)" >&2',
        '    continue',
        '  fi',
        '  exec python3 -I "$cli" "$@"',
        'done',
        'echo "electerm-captcha: no intact installed copy found; run the installer again." >&2',
        'exit 1',
        '',
    ]
    return '\n'.join(lines)


def ours(path):
    try:
        return MARK in path.read_text(errors='replace').splitlines()[:3]
    except OSError:
        return False


def write_launcher(entries):
    """Writes or refreshes the launcher; (path, None) or (None, reason)."""
    path = launcher_path()
    if path.is_symlink() or (path.exists() and not ours(path)):
        return None, 'a different file named ' + NAME + ' exists at ' + str(path)
    # Newest installed copy first: it understands every older deployment.
    destinations = [e['destination'] for e in sorted(entries, key=_version_key, reverse=True)]
    _write_private(path, launcher_text(list(dict.fromkeys(destinations))), 0o755)
    return path, None


def _version_key(item):
    try:
        raw = json.loads((Path(item['destination']) / 'package.json').read_text())['version']
        return tuple(int(x) for x in raw.split('.'))
    except (OSError, ValueError, KeyError, TypeError):
        return (0,)


def registered(record):
    return any(same(e, record) for e in load())


def register(record):
    """Records a deployment and refreshes the launcher; (path, None) or (None, reason)."""
    entries = [e for e in load() if not same(e, record)] + [record]
    save(entries)
    return write_launcher(entries)


def unregister(record):
    """Drops a deployment's record; removes the launcher with the last one.

    Returns 'removed', 'kept' (other deployments remain) or 'absent'.
    """
    entries = load()
    remaining = [e for e in entries if not same(e, record)]
    if len(remaining) != len(entries):
        save(remaining)
    path = launcher_path()
    if remaining:
        if path.exists() and ours(path):
            write_launcher(remaining)
        return 'kept'
    if path.exists() and not path.is_symlink() and ours(path):
        path.unlink()
        return 'removed'
    return 'absent'


def on_path():
    return str(bin_dir()) in os.environ.get('PATH', '').split(os.pathsep)


def describe(plan):
    """Plans the command with an install or upgrade (never as the run's only change)."""
    if not plan.changes():
        return
    path = launcher_path()
    if path.is_symlink() or (path.exists() and not ours(path)):
        plan.note(
            'caution',
            f'{path} 已存在且不是本安装器写入，管理命令不会安装 / '
            f'{path} exists and was not written by this installer; the management command is not installed',
        )
        return
    zh, en = ('更新', 'updated') if path.exists() else ('安装', 'installed')
    plan.need(
        PLAN_KEY,
        {'path': str(path)},
        'install',
        f'管理命令 {NAME}（{zh}：{path}） / management command {NAME} ({en}: {path})',
    )
