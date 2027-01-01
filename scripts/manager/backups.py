"""Backups of one CAPTCHA Plus deployment: create, list, check, prune, delete.

A backup holds what a restore needs and nothing of Electerm's own: the
extension's files (with its private Java runtime), the security database
together with the key that decrypts it (CAPTCHA providers, MFA and every
other setting are in it), the proxy trust a repair wrote, and a manifest
with the version, the deployment it belongs to and a digest of every part.

  manual     made by the administrator; never removed by retention
  automatic  made before an upgrade, a rollback or a restore; the newest
             `keep` valid ones stay (default 2)

An upgrade keeps the previous extension directory beside the new one; its
automatic backup refers to that directory instead of copying it. Everything
is stored in a private directory (0700, files 0600) outside any web root:
.captcha-plus-<service>/backups/saved for Docker, the administrator's state
directory for a source host. Backups contain secrets.

Copies that releases before v0.14.2 kept are listed too, without the parts
they do not have.
"""

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from . import command, common, deploy, docker_host, lang, messages, preflight

MANIFEST = 'manifest.json'
ID = re.compile(r'\d{8}-\d{6}-[a-f0-9]{6}')
JOURNAL = 'restore-in-progress.json'
RETENTION = 'retention.json'
KEEP_RANGE = (1, 20)
CHECK_SCRIPT = 'scripts/inspect-settings.js'
REASONS = {
    'manual': '手动创建 / Created manually',
    'before-upgrade': '升级前 / Before an upgrade',
    'before-rollback': '回滚前 / Before a rollback',
    'before-restore': '恢复前 / Before a restore',
    'before-captcha-recovery': '更换登录验证码前 / Before the sign-in CAPTCHA was replaced',
    'before-captcha-change': '更改登录验证码前 / Before a change of the sign-in CAPTCHAs',
    'before-update': '在线更新前（仅安全设置） / Before an online update (security settings only)',
    'retired': '旧版本留下的扩展副本（不含安全设置） / Extension copy kept by an earlier release (no security settings)',
}
FREE_MARGIN = 64 * 1024 * 1024


def identity(target):
    """What a backup belongs to: the deployment, never a domain or container id."""
    return {
        'kind': target.kind,
        'path': command.canonical(target.path),
        'service': target.service,
    }


def store(target):
    """The private directory of this deployment's backups (it may not exist yet)."""
    if target.kind == 'docker':
        return target.home / 'backups' / 'saved'
    key = '\0'.join(('source', command.canonical(target.path)))
    return command.STATE / 'backups' / hashlib.sha256(key.encode()).hexdigest()[:16]


def private(path):
    s = path.lstat()
    common.require(
        stat.S_ISDIR(s.st_mode) and s.st_uid == os.geteuid() and not s.st_mode & 0o077,
        'Private backup directory required: ' + str(path),
    )
    return path


def ensure_store(target):
    path = store(target)
    for parent in reversed([path, *path.parents][:3]):
        if not parent.exists():
            parent.mkdir(mode=0o700, parents=True)
    path.chmod(0o700)
    return private(path)


# Digests ------------------------------------------------------------------


def file_digest(path):
    out = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            out.update(block)
    return out.hexdigest()


# Written after a copy was made; not part of the release.
VOLATILE = {deploy.HEALTHY, deploy.FAILED}


def tree_digest(root):
    """(digest, files, bytes) of a directory: names, link targets, contents and
    execute bits. Python's own caches and the installer's markers do not count."""
    out, files, size = hashlib.sha256(), 0, 0
    entries = []
    for folder, names, plain in os.walk(root):
        names[:] = sorted(n for n in names if n != '__pycache__')
        for name in [n for n in names if os.path.islink(os.path.join(folder, n))] + plain:
            entries.append(os.path.join(folder, name))
    for path in sorted(entries):
        name = os.path.relpath(path, root)
        if name in VOLATILE:
            continue
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            line = f'link\0{name}\0{os.readlink(path)}\0'
        elif stat.S_ISREG(info.st_mode):
            line = f'file\0{name}\0{int(bool(info.st_mode & 0o100))}\0{file_digest(path)}\0'
            size += info.st_size
        else:
            raise common.InstallError('Unsupported file in the extension directory: ' + name)
        files += 1
        out.update(line.encode('utf8', 'surrogateescape'))
    return out.hexdigest(), files, size


def tree_size(root):
    total = 0
    for folder, _, names in os.walk(root):
        for name in names:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(folder, name)).st_size
    return total


# Security settings ----------------------------------------------------------


def snapshot_settings(source, target):
    """Copy the database and its key. SQLite's online backup includes committed
    changes of a running service; the two files always travel together."""
    target.mkdir(mode=0o700)
    key, database = source / 'settings.key', source / 'settings.sqlite'
    for path in (key, database):
        s = path.lstat()
        common.require(
            stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not s.st_mode & 0o077,
            'Private security database and key required',
        )
    shutil.copyfile(key, target / 'settings.key')
    with contextlib.closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as live:
        with contextlib.closing(sqlite3.connect(target / 'settings.sqlite')) as copy:
            live.backup(copy)
    for name in ('settings.key', 'settings.sqlite'):
        (target / name).chmod(0o600)


IMPORT = re.compile(r"^import .*? from '(\.[^']+)'", re.M)


def script_files(root, name):
    """A script and every local module it imports, relative to root."""
    todo, seen = [name], []
    while todo:
        current = todo.pop()
        if current in seen:
            continue
        seen.append(current)
        for found in IMPORT.findall((root / current).read_text()):
            todo.append(os.path.normpath(os.path.join(os.path.dirname(current), found)))
    return seen


def check_pair(target, settings, image=None):
    """What inspect-settings.js says about a copy: it decrypts the settings
    with the key beside them, which only the right key can do. Prints no secret."""
    if target.kind == 'source':
        args = ['node', str(common.ROOT / CHECK_SCRIPT), '--dir', str(settings)]
        result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    else:
        # A container without network that sees only the copy and the script.
        image = image or (target.container() or {}).get('Image')
        common.require(image, 'No container image to check the security database with')
        with tempfile.TemporaryDirectory(prefix='.check-', dir=settings.parent) as work:
            for name in script_files(common.ROOT, CHECK_SCRIPT):
                (Path(work) / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(common.ROOT / name, Path(work) / name)
            (Path(work) / 'package.json').write_text('{"type":"module"}\n')
            result = subprocess.run(
                [
                    'docker',
                    'run',
                    '--rm',
                    '--network',
                    'none',
                    '--user',
                    f'{os.geteuid()}:{os.getegid()}',
                    '--mount',
                    f'type=bind,src={work},dst=/check,readonly',
                    '--mount',
                    f'type=bind,src={settings},dst=/settings,readonly',
                    '--entrypoint',
                    'node',
                    image,
                    '/check/' + CHECK_SCRIPT,
                    '--dir',
                    '/settings',
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
    try:
        data = json.loads(result.stdout)
    except ValueError:
        said = [line.strip() for line in (result.stderr or '').splitlines() if line.strip()]
        # Node.js ends a crash with its version; the reason is further up.
        reason = [line for line in said if re.match(r'\w*Error\b', line)] or said or ['no answer']
        raise common.InstallError(
            'The security database copy could not be checked: ' + reason[-1][:200]
        ) from None
    return data


# Creating -------------------------------------------------------------------


def proxy_trust(target):
    """The proxy trust a repair wrote ({key: value}, with its private token), or None."""
    import proxy_config

    try:
        if target.kind == 'docker':
            text = docker_host.read_host_file(docker_host.trust_file(target.home))
            return docker_host.parse_trust(text) if text else None
        from proxy_repair import env_file

        env = env_file.parse_env((target.path / '.env').read_text())
    except (common.InstallError, OSError, ValueError):
        return None
    values = {k: env.get(k) for k in proxy_config.KEYS}
    return values if values[proxy_config.KEYS[0]] == 'trusted-proxy' else None


def write_manifest(folder, data):
    docker_host.atomic_private(folder / MANIFEST, json.dumps(data, indent=2, sort_keys=True) + '\n')


def require_space(path, size):
    free = shutil.disk_usage(path).free
    common.require(
        free > size + FREE_MARGIN,
        f'Not enough free space for the backup: {human(size + FREE_MARGIN)} needed, {human(free)} free',
    )


def unavailable(target):
    """Why this user cannot back up the deployment's settings, or None. A
    deployment that has never started has none, which is not a problem."""
    settings = target.settings_dir()
    if settings is None:
        return 'The security settings directory of this deployment was not found'
    try:
        if (settings / 'settings.sqlite').exists():
            with open(settings / 'settings.key', 'rb'):
                pass
    except PermissionError:
        return (
            'The security settings of this deployment are readable only by root; run this as root'
        )
    except OSError:
        return 'Private security database and key required'
    return None


def look(target):
    """What inspect-settings.js says about the settings as they are now, from a
    private copy that is deleted again: also when the service does not run."""
    problem = unavailable(target)
    common.require(not problem, problem)
    settings = target.settings_dir()
    if not (settings / 'settings.sqlite').exists():
        return {'present': False}
    with tempfile.TemporaryDirectory(prefix='.look-', dir=ensure_store(target)) as work:
        snapshot_settings(settings, Path(work) / 'settings')
        return check_pair(target, Path(work) / 'settings')


def create(target, reason, copy_extension):
    """Write a backup and return its manifest.

    copy_extension=False (before an upgrade or restore) leaves the extension
    part open: the caller names the retired directory with retire(). The
    backup becomes visible only when it is complete and checked.
    """
    installed = target.installed()
    common.require(installed, 'CAPTCHA Plus is not installed in this deployment')
    root = ensure_store(target)
    problem = unavailable(target)
    common.require(not problem, problem)
    settings = target.settings_dir()
    present = (settings / 'settings.sqlite').exists()
    backup_id = time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3)
    work = Path(tempfile.mkdtemp(prefix='.partial-', dir=root))
    try:
        data = {
            'version': 1,
            'id': backup_id,
            'type': 'manual' if reason == 'manual' else 'automatic',
            'reason': reason,
            'createdAt': int(time.time()),
            'deployment': identity(target),
            'settings': {'present': present},
            'files': {},
        }
        if present:
            snapshot_settings(settings, work / 'settings')
            summary = check_pair(target, work / 'settings')
            common.require(
                summary.get('paired'),
                'The security database cannot be decrypted with its key; nothing was backed up',
            )
            data['settings'].update(paired=True, revision=summary['revision'])
        trust = proxy_trust(target)
        if trust:
            docker_host.atomic_private(work / 'proxy-trust.json', json.dumps(trust))
        if copy_extension:
            require_space(root, tree_size(target.destination))
            shutil.copytree(
                target.destination,
                work / 'extension',
                symlinks=True,
                ignore=shutil.ignore_patterns('__pycache__'),
            )
            digest, files, size = tree_digest(work / 'extension')
            common.require(
                digest == tree_digest(target.destination)[0],
                'The extension files changed while they were copied; try again',
            )
            data['extension'] = {'where': 'copy', 'digest': digest, 'files': files, 'bytes': size}
        else:
            data['extension'] = {'where': 'pending'}
        data['extension'].update(
            version=installed, tianai=(target.destination / '.runtime').is_dir()
        )
        for path in sorted(work.rglob('*')):
            name = path.relative_to(work)
            if path.is_file() and name.parts[0] != 'extension':
                path.chmod(0o600)
                data['files'][str(name)] = file_digest(path)
        write_manifest(work, data)
        work.rename(root / backup_id)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return data


def retire(target, backup_id, directory):
    """The extension part of an automatic backup: the directory an upgrade replaced."""
    folder = store(target) / backup_id
    data = json.loads((folder / MANIFEST).read_text())
    digest, files, size = tree_digest(directory)
    data['extension'].update(
        where='retired', path=str(directory), digest=digest, files=files, bytes=size
    )
    write_manifest(folder, data)


def settings_only(target, backup_id):
    """An automatic backup of an operation that leaves the extension alone."""
    folder = store(target) / backup_id
    data = json.loads((folder / MANIFEST).read_text())
    data['extension'] = {'version': None, 'where': 'none'}
    write_manifest(folder, data)


def discard(target, backup_id):
    """Drop a backup whose operation never replaced anything."""
    folder = store(target) / backup_id
    if ID.fullmatch(backup_id) and folder.parent == store(target) and folder.is_dir():
        shutil.rmtree(folder)


# Listing --------------------------------------------------------------------


def _manifest(folder):
    data = json.loads((folder / MANIFEST).read_text())
    common.require(
        isinstance(data, dict)
        and data.get('version') == 1
        and data.get('id') == folder.name
        and data.get('type') in ('manual', 'automatic')
        and isinstance(data.get('deployment'), dict)
        and isinstance(data.get('extension'), dict)
        and isinstance(data.get('settings'), dict)
        and isinstance(data.get('files'), dict),
        'Unreadable backup manifest',
    )
    return data


def retired_copies(target):
    """Extension directories earlier upgrades left beside the installation."""
    destination = target.destination
    if not destination.parent.is_dir():
        return []
    return [
        p
        for p in destination.parent.iterdir()
        if p.name.startswith(destination.name + '-backup-')
        and deploy.managed(p)
        and not (p / deploy.FAILED).exists()
    ]


def failed_candidates(target):
    """Extension directories of upgrades that failed; kept for diagnosis only."""
    destination = target.destination
    if not destination.parent.is_dir():
        return []
    return [
        p
        for p in destination.parent.iterdir()
        if p.name.startswith(destination.name + '-backup-')
        and deploy.managed(p)
        and (p / deploy.FAILED).exists()
    ]


def entries(target):
    """Every backup of this deployment, newest first: manifests, and what
    earlier releases kept in the form of one ('legacy' names its directory)."""
    out, used = [], set()
    root = store(target)
    if root.is_dir() and not root.is_symlink():
        for folder in root.iterdir():
            if not ID.fullmatch(folder.name) or folder.is_symlink() or not folder.is_dir():
                continue
            try:
                data = _manifest(folder)
            except (common.InstallError, OSError, ValueError):
                data = {
                    'id': folder.name,
                    'type': 'manual',
                    'reason': 'manual',
                    'createdAt': int(folder.lstat().st_mtime),
                    'broken': True,
                    'deployment': identity(target),
                    'extension': {'version': None, 'where': 'unknown'},
                    'settings': {'present': False},
                    'files': {},
                }
            if data['extension'].get('path'):
                used.add(data['extension']['path'])
            out.append({**data, 'folder': folder})
    for path in retired_copies(target):
        if str(path) in used:
            continue
        with contextlib.suppress(OSError, ValueError, KeyError):
            out.append(
                {
                    'id': path.name[len(target.destination.name) + 1 :],
                    'type': 'automatic',
                    'reason': 'retired',
                    'createdAt': int(path.lstat().st_ctime),
                    'deployment': identity(target),
                    'extension': {
                        'version': deploy.version(path),
                        'where': 'retired',
                        'path': str(path),
                    },
                    'settings': {'present': False},
                    'files': {},
                    'legacy': str(path),
                }
            )
    settings = target.settings_dir()
    with contextlib.suppress(OSError, TypeError):
        for path in (settings / 'update-backups').iterdir():
            if not path.name.startswith('before-') or path.is_symlink() or not path.is_dir():
                continue
            out.append(
                {
                    'id': path.name,
                    'type': 'automatic',
                    'reason': 'before-update',
                    'createdAt': int(path.lstat().st_mtime),
                    'deployment': identity(target),
                    'extension': {'version': None, 'where': 'none'},
                    'settings': {'present': True},
                    'files': {},
                    'legacy': str(path),
                }
            )
    return sorted(out, key=lambda e: (e['createdAt'], e['id']), reverse=True)


def find(target, backup_id):
    for entry in entries(target):
        if entry['id'] == backup_id:
            return entry
    raise common.InstallError('No such backup of this deployment: ' + str(backup_id))


def settings_folder(entry):
    if not entry['settings'].get('present'):
        return None
    return Path(entry['legacy']) if entry.get('legacy') else entry['folder'] / 'settings'


def extension_folder(entry):
    where = entry['extension'].get('where')
    if where == 'copy':
        return entry['folder'] / 'extension'
    return Path(entry['extension']['path']) if where == 'retired' else None


def size_of(entry):
    total = 0
    for folder in (extension_folder(entry), settings_folder(entry)):
        if folder and folder.is_dir():
            total += tree_size(folder)
    return total


def integrity(entry):
    """'ok' (every digest matches), 'unverified' (made by an earlier release,
    which recorded none), 'incomplete' or 'damaged'."""
    if entry.get('broken'):
        return 'damaged'
    try:
        extension = extension_folder(entry)
        if entry['extension'].get('where') in ('pending', 'unknown'):
            return 'incomplete'
        if extension is not None and not extension.is_dir():
            return 'incomplete'
        for name, digest in entry['files'].items():
            if file_digest(entry['folder'] / name) != digest:
                return 'damaged'
        if entry.get('legacy'):
            return 'unverified'
        if extension is not None and tree_digest(extension)[0] != entry['extension'].get('digest'):
            return 'damaged'
        return 'ok'
    except FileNotFoundError:
        return 'incomplete'
    except (common.InstallError, OSError):
        return 'damaged'


INTEGRITY = {
    'ok': '完整 / Intact',
    'unverified': '旧版本创建，没有校验信息 / Made by an earlier release, no digests',
    'incomplete': '不完整 / Incomplete',
    'damaged': '已损坏 / Damaged',
}


def compatibility(target, entry):
    """(True, '') or (False, reason): whether this deployment can use the backup."""
    if entry['deployment'] != identity(target):
        return False, '属于另一个部署 / Belongs to another deployment'
    version = entry['extension'].get('version')
    if version and preflight.predates_persistence('v' + version):
        return (
            False,
            f'v{version} 早于持久化保护（v0.9.0），不能直接恢复 / '
            f'v{version} predates the persistence guard (v0.9.0) and cannot be restored directly',
        )
    return True, ''


def human(size):
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1024 or unit == 'GB':
            return f'{value:.0f} {unit}' if unit in ('B', 'KB') else f'{value:.1f} {unit}'
        value /= 1024
    return f'{value:.1f} GB'


def describe(entry, checked=None):
    """One line per backup, in the chosen language."""
    version = entry['extension'].get('version')
    parts = [
        time.strftime('%Y-%m-%d %H:%M', time.localtime(entry['createdAt'])),
        ('CAPTCHA Plus v' + version)
        if version
        else lang.pick('仅安全设置 / Security settings only'),
        lang.pick('手动 / Manual' if entry['type'] == 'manual' else '自动 / Automatic')
        + ' · '
        + lang.pick(REASONS.get(entry['reason'], entry['reason'])),
        human(size_of(entry)),
    ]
    if checked:
        parts.append(lang.pick(INTEGRITY[checked]))
    return ' · '.join(parts)


# Retention and deletion -----------------------------------------------------


def retention(target):
    """How many automatic backups this deployment keeps: the environment
    (automation), the administrator's setting, or 2."""
    if os.environ.get('CAPTCHA_PLUS_KEEP_BACKUPS'):
        return deploy.keep_backups()
    try:
        value = json.loads((store(target) / RETENTION).read_text())['automatic']
        return value if KEEP_RANGE[0] <= value <= KEEP_RANGE[1] else deploy.DEFAULT_KEEP_BACKUPS
    except (OSError, ValueError, KeyError, TypeError):
        return deploy.DEFAULT_KEEP_BACKUPS


def set_retention(target, value):
    common.require(
        type(value) is int and KEEP_RANGE[0] <= value <= KEEP_RANGE[1],
        'Backup retention must be between 1 and 20.',
    )
    docker_host.atomic_private(ensure_store(target) / RETENTION, json.dumps({'automatic': value}))


def restoring(target):
    """The journal of a restore that has not finished, or None."""
    try:
        return json.loads((store(target) / JOURNAL).read_text())
    except (OSError, ValueError):
        return None


def protected(target, found=None):
    """{id: reason} of backups that must not be deleted: the newest automatic
    recovery point, and everything while a restore is unfinished."""
    found = entries(target) if found is None else found
    if restoring(target):
        reason = '恢复尚未完成 / A restore has not finished'
        return {e['id']: reason for e in found}
    for entry in found:
        folder = extension_folder(entry) if entry['type'] == 'automatic' else None
        if entry['extension'].get('version') and folder is not None and folder.is_dir():
            return {entry['id']: '最近的恢复点 / The latest recovery point'}
    return {}


def delete(target, entry):
    """Remove one backup of this deployment. Every path is checked again here."""
    root = store(target)
    paths = []
    if entry['extension'].get('where') == 'retired':
        path = Path(entry['extension']['path'])
        if path.exists() or path.is_symlink():
            common.require(
                path.parent == target.destination.parent
                and path.name.startswith(target.destination.name + '-backup-')
                and deploy.managed(path)
                and path.lstat().st_uid == os.geteuid(),
                'Refusing to delete a directory that is not a backup of this deployment: '
                + str(path),
            )
            paths.append(path)
    if entry['reason'] == 'before-update':
        path = Path(entry['legacy'])
        common.require(
            path.parent == (target.settings_dir() or root) / 'update-backups'
            and path.name.startswith('before-')
            and stat.S_ISDIR(path.lstat().st_mode),
            'Refusing to delete a directory that is not a backup of this deployment: ' + str(path),
        )
        paths.append(path)
    if entry.get('folder'):
        path = entry['folder']
        common.require(
            path.parent == root
            and ID.fullmatch(path.name)
            and stat.S_ISDIR(path.lstat().st_mode)
            and path.lstat().st_uid == os.geteuid(),
            'Refusing to delete a directory that is not a backup of this deployment: ' + str(path),
        )
        paths.append(path)
    for path in paths:
        shutil.rmtree(path)


def surplus(target, keep, found=None):
    """Automatic backups beyond the newest `keep`, by kind of content, and
    those whose extension directory is gone. Manual ones never appear."""
    found = entries(target) if found is None else found
    guarded = protected(target, found)
    whole, settings_only, out = 0, 0, []
    for entry in found:
        if entry['type'] != 'automatic' or entry['id'] in guarded:
            whole += entry['type'] == 'automatic' and entry['reason'] != 'before-update'
            continue
        # The online update's copies, and operations that left the extension
        # alone (settings_only): counted on their own.
        if entry['reason'] == 'before-update' or entry['extension'].get('where') == 'none':
            settings_only += 1
            if settings_only > keep:
                out.append(entry)
            continue
        folder = extension_folder(entry)
        if folder is None or not folder.is_dir():
            out.append(entry)
            continue
        whole += 1
        if whole > keep:
            out.append(entry)
    return out


def prune(target, keep=None):
    """After a verified operation: apply the retention to automatic backups."""
    removed = []
    for entry in surplus(target, retention(target) if keep is None else keep):
        try:
            delete(target, entry)
            removed.append(entry['id'])
        except (common.InstallError, OSError) as exc:
            messages.say('Backup not removed:', entry['id'], messages.text(exc), flush=True)
    return removed
