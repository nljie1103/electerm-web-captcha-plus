"""Complete uninstallation: delete what belongs only to this deployment's
CAPTCHA Plus, after the standard uninstall took it out of the host.

Nothing is found by pattern in a directory of the host. Every path is either
the installer's own directory (which carries its marker) or a file the
extension is known to write, listed here by name; a directory is removed only
when nothing else is left in it. The Electerm data directory, its volume and
other deployments are never touched.
"""

import fcntl
import os
import re
import shutil
import stat
from pathlib import Path

from . import backups, command, common, deploy, lang, progress, report, standalone

# What the extension and its host services write into the security settings
# directory (…/captcha-plus). Names, never a pattern over the directory.
SETTINGS_FILES = (
    'settings.sqlite',
    'settings.sqlite-journal',
    'settings.sqlite-wal',
    'settings.sqlite-shm',
    'settings.key',
    'limits-status.json',
    'proxy-repair.json',
    'proxy-repair-journal.json',
    'proxy-verification.json',
)
SETTINGS_TEMP = re.compile(
    r'limits-status\.json\.\d+\.tmp|\.settings\.(?:sqlite|key)\.restore|\.captcha-plus-[A-Za-z0-9_]+'
)
SETTINGS_FOLDERS = ('online-update', 'update-backups')
ENV_BACKUP = re.compile(r'\.captcha-plus-proxy-backup-[A-Za-z0-9_]+')
HOME_ENTRIES = re.compile(
    r'extension|host|queue|agent|backups|install\.lock|registration\.json|compose\.override\.json'
    r'|extension-backup-[A-Za-z0-9_]+|\.captcha-plus-stage-[A-Za-z0-9_]+'
)


def safe_directory(path):
    """A real directory (not a link itself) that is no mount point and lies deep
    enough, wherever links lead to, to be nobody's root."""
    real = Path(os.path.realpath(path))
    common.require(
        stat.S_ISDIR(path.lstat().st_mode)
        and path.is_absolute()
        and len(real.parts) >= 4
        and real.name == path.name
        and not os.path.ismount(real),
        'Refusing to delete an unexpected path: ' + str(path),
    )
    return path


def settings_items(directory):
    """The known entries of a settings directory that exist, and what else is there."""
    if directory is None or not directory.is_dir():
        return [], []
    safe_directory(directory)
    known, other = [], []
    for entry in sorted(directory.iterdir()):
        ours = (
            entry.name in SETTINGS_FILES
            or entry.name in SETTINGS_FOLDERS
            or SETTINGS_TEMP.fullmatch(entry.name)
        )
        (known if ours else other).append(entry)
    return known, other


# What the manager keeps for its user, shared by all of that user's
# deployments: the language, the logs and the list of installations.
LOG = re.compile(r'\d{8}-\d{6}(?:-\d+)?-[a-z][a-z-]*\.log')


def _own(path):
    """A plain file of this user, reached through no link."""
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.geteuid()


def language_file():
    return Path.home() / '.config' / 'electerm-captcha-plus' / 'menu.json'


def current_log():
    """The log this run (or the menu that started it) is still writing."""
    path = progress.path() or os.environ.get('CAPTCHA_PLUS_LOG')
    return Path(path) if path else None


def leftovers(record):
    """What stays in this user's home after the last deployment: {'language',
    'logs' (earlier ones), 'current' (this run's log, still written),
    'others' (deployments that still use them)}."""
    folder = command.STATE / 'logs'
    current = current_log()
    logs = []
    if folder.is_dir() and not folder.is_symlink():
        logs = [p for p in sorted(folder.iterdir()) if LOG.fullmatch(p.name) and _own(p)]
    language = language_file()
    return {
        'language': language if _own(language) else None,
        'logs': [p for p in logs if p != current],
        'current': current if current in logs else None,
        'others': [e for e in command.load() if not command.same(e, record)],
    }


def describe_leftovers(plan, record, purge):
    """In the plan: which of them go, which stay, and why."""
    found = leftovers(record)
    paths = [
        str(p) for p in (found['language'], *([command.STATE / 'logs'] * bool(found['logs']))) if p
    ]
    if not paths:
        return
    if purge and not found['others']:
        plan.note(
            'remove',
            lang.t('语言选择与较早的操作日志', 'language choice and earlier operation logs')
            + ': '
            + ', '.join(paths),
        )
        return
    why = (
        lang.t('其他部署仍在使用', 'other deployments use them')
        if found['others']
        else lang.t('标准卸载不删除用户文件', 'a standard uninstallation deletes no user files')
    )
    plan.note(
        'preserve',
        lang.t('语言选择与操作日志（', 'language choice and operation logs (')
        + why
        + lang.t('）', ')')
        + ': '
        + ', '.join(paths),
    )


def delete_leftovers(record):
    """After a complete uninstallation of the last deployment; otherwise and
    for what is still needed: say where it stays and why."""
    found = leftovers(record)
    gone = []
    if not found['others']:
        for path in filter(None, (found['language'], *found['logs'])):
            path.unlink(missing_ok=True)
            gone.append(path)
        registry = command.registry_path()
        if _own(registry) and not command.load():
            registry.unlink()
        for folder in (language_file().parent, command.STATE / 'logs'):
            if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
                folder.rmdir()
    if gone:
        report.record(
            'done',
            '已删除 / Deleted',
            '语言选择与较早的操作日志 / language choice and earlier operation logs',
        )
    elif found['others'] and (found['language'] or found['logs']):
        report.record(
            'kept',
            '语言选择与操作日志 / Language choice and operation logs',
            '其他部署仍在使用 / other deployments use them: ' + str(command.STATE / 'logs'),
        )
    in_use = [found['current']]
    if not found['others'] and not _drop_menu_lock():
        in_use.append(command.STATE / 'menu.lock')
    if any(in_use):
        report.record(
            'kept',
            '本次操作的日志与锁文件 / Log and lock file of this run',
            '仍在使用，可在完成后自行删除 / still in use; delete them yourself afterwards: '
            + ', '.join(str(p) for p in in_use if p),
        )


def _drop_menu_lock():
    """The menu's lock file, unless a menu holds it. False when it stays."""
    path = command.STATE / 'menu.lock'
    if not _own(path):
        return True
    descriptor = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path.unlink()
        return True
    except BlockingIOError:
        return False
    finally:
        os.close(descriptor)


def remove_helper_root():
    """The directory of every deployment's Nginx repair helper goes with the
    last one: only when it is empty, a directory of root itself and no link."""
    from proxy_repair import root_helper

    try:
        info = root_helper.ROOT.lstat()
    except OSError:
        return
    if stat.S_ISDIR(info.st_mode) and info.st_uid == 0:
        common.run('sudo', 'rmdir', '--ignore-fail-on-non-empty', '--', root_helper.ROOT)


def inventory(target):
    """[(path, zh, en)] of everything a complete uninstall deletes, checked now."""
    out = []
    destination = target.destination
    if destination.exists() or destination.is_symlink():
        common.require(
            deploy.managed(destination),
            'Refusing to delete an unexpected path: ' + str(destination),
        )
        out.append(
            (
                safe_directory(destination),
                '扩展程序与 Java 运行时',
                'extension files and Java runtime',
            )
        )
    for path in [*backups.retired_copies(target), *backups.failed_candidates(target)]:
        out.append((safe_directory(path), '历史扩展副本', 'earlier extension copy'))
    directory = target.settings_dir()
    known, _ = settings_items(directory)
    if known:
        out.append(
            (
                directory,
                '安全数据库、密钥、验证码与二次验证配置',
                'security database, key, CAPTCHA and MFA configuration',
            )
        )
    folder = backups.store(target)
    if folder.is_dir():
        out.append((safe_directory(folder), '扩展备份', 'extension backups'))
    if target.kind == 'docker':
        if target.home.is_dir():
            common.require(
                re.fullmatch(r'\.captcha-plus-[A-Za-z0-9_-]+', target.home.name),
                'Refusing to delete an unexpected path: ' + str(target.home),
            )
            out.append((safe_directory(target.home), '安装器目录', "the installer's directory"))
    else:
        for path in sorted(target.path.iterdir()):
            if ENV_BACKUP.fullmatch(path.name) and path.is_dir() and not path.is_symlink():
                out.append((path, '修复前的 .env 副本', '.env copy from before a repair'))
    return out


def describe(target, plan):
    items = inventory(target)
    for path, zh, en in items:
        plan.note('remove', lang.t(zh, en) + ': ' + str(path))
    _, other = settings_items(target.settings_dir())
    if other:
        plan.note(
            'preserve',
            lang.t(
                '安全设置目录中不是由扩展创建的文件：',
                'files in the settings directory the extension did not create: ',
            )
            + ', '.join(p.name for p in other),
        )
    return items


def delete_settings(directory):
    known, other = settings_items(directory)
    for path in known:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    if directory is not None and directory.is_dir() and not other:
        directory.rmdir()
    return bool(known)


def purge(target, settings):
    """Delete the inventory. settings: the directory found while the service
    still ran (a removed container no longer names its volume)."""
    report.stage('remove')
    destination = target.destination
    done = []
    for path in [*backups.retired_copies(target), *backups.failed_candidates(target)]:
        shutil.rmtree(safe_directory(path))
    if delete_settings(settings):
        done.append(
            '安全设置、密钥、验证码凭据与二次验证配置 / security settings, key, CAPTCHA credentials and MFA configuration'
        )
    folder = backups.store(target)
    if folder.is_dir():
        shutil.rmtree(safe_directory(folder))
    done.append('扩展备份 / extension backups')
    if destination.exists():
        common.require(
            deploy.managed(destination),
            'Refusing to delete an unexpected path: ' + str(destination),
        )
        shutil.rmtree(safe_directory(destination))
    done.append('扩展程序与 Java 运行时 / extension files and Java runtime')
    if target.kind == 'docker':
        remove_home(target.home)
        if target.standalone:
            # The record beside it only served to manage this container.
            target.path.unlink(missing_ok=True)
            for folder in (target.path.parent, standalone.ROOT):
                if folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()):
                    folder.rmdir()
    else:
        for path in list(target.path.iterdir()):
            if ENV_BACKUP.fullmatch(path.name) and path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
        (target.path / '.captcha-plus-install.lock').unlink(missing_ok=True)
        # The state directory itself holds the registry and logs of all deployments.
        parent = command.STATE / 'backups'
        if parent.is_dir() and not any(parent.iterdir()):
            parent.rmdir()
    for text in done:
        report.record('done', '已删除 / Deleted', text)


def remove_home(home):
    """The installer's directory beside the Compose file: only its own entries."""
    if not home.is_dir():
        return
    safe_directory(home)
    left = []
    for entry in sorted(home.iterdir()):
        if not HOME_ENTRIES.fullmatch(entry.name):
            left.append(entry.name)
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    if left:
        report.record(
            'kept',
            '安装器目录中的其他文件 / Other files in the installer directory',
            ', '.join(left),
        )
    else:
        home.rmdir()
