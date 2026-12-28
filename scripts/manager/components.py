"""The optional components: choosing them, and the Tianai runtime itself.

Online update and Nginx repair are host permissions (manager/access.py);
Tianai is a private Java runtime inside the extension's directory. It is
installed by the installer's normal, verified run (install or upgrade with
--tianai) and removed here.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from . import common, docker_host, lang, report

NAMES = {
    'tianai': ('Tianai 天爱验证码运行时', 'Tianai CAPTCHA Runtime'),
    'online_update': ('在线更新及宿主授权', 'Online Update and Host Authorization'),
    'nginx': (
        'Nginx 反向代理管理及修复授权',
        'Nginx Reverse Proxy Management and Repair Authorization',
    ),
}
COMPONENTS = tuple(NAMES)
FLAGS = {'tianai': '--tianai', 'online_update': '--online-update', 'nginx': '--web-repair'}
BACK = object()


def parse_selection(text):
    """The components an answer selects, BACK for 0, or None when it is not valid.

    1, 2 and 3 name components and combine in ascending order without
    repeats (12, 13, 23, 123); 4 (or nothing) is all of them, 5 none.
    """
    text = text.strip() or '4'
    if text == '0':
        return BACK
    if text == '4':
        return COMPONENTS
    if text == '5':
        return ()
    digits = [c for c in text if c in '123']
    if len(digits) != len(text) or digits != sorted(set(digits)):
        return None
    return tuple(COMPONENTS[int(c) - 1] for c in digits)


def selection_lines(t, version):
    """The component screen; t(zh, en) picks the language."""
    rows = [t(*NAMES[c]) for c in COMPONENTS]
    rows += [
        t('安装全部组件（推荐）', 'Install All Components (Recommended)'),
        t('仅安装核心扩展', 'Install Core Extension Only'),
    ]
    return [
        t('目标版本：', 'Target Version: ') + version,
        t('必需组件：', 'Required Component:'),
        '  ' + t('CAPTCHA Plus 核心扩展', 'CAPTCHA Plus Core Extension'),
        t('可选组件：', 'Optional Components:'),
        *(f'  {i}. {row}' for i, row in enumerate(rows, 1)),
        '  0. ' + t('返回', 'Back'),
        t(
            '支持多选，例如输入 13 安装组件 1 和 3。',
            'Multiple selections are supported.\nFor example, enter 13 to install components 1 and 3.',
        ),
    ]


def choose(ui, version):
    """Ask once. Returns a tuple of components, or BACK. ui: tui.UI."""
    ui.title(ui.t('选择安装组件', 'Select Installation Components'))
    for line in selection_lines(ui.t, version):
        ui.write(line)
    while True:
        chosen = parse_selection(ui.ask(ui.t('请选择', 'Select'), '4'))
        if chosen is not None:
            return chosen
        ui.warn(
            ui.t(
                '无效的选择，未做任何更改。请输入 0、4、5，或 1、2、3 的组合（例如 13）。',
                'Not a valid selection; nothing was changed. Enter 0, 4, 5, or a combination of 1, 2 and 3 (for example 13).',
            )
        )


def flags(chosen):
    """install.sh options for a selection."""
    return [FLAGS[c] for c in COMPONENTS if c in chosen]


# Tianai ----------------------------------------------------------------------


def runtime(destination):
    return Path(destination) / '.runtime'


def runtime_present(destination):
    folder = runtime(destination)
    try:
        return (folder / 'tianai-enabled').is_file() or (folder / 'jre').exists()
    except PermissionError:
        # It is there, but closed to this user (runtime_fault says why).
        return True


def runtime_fault(destination):
    """Why a runtime that is not whole cannot be used, or repaired in place:
    'wrong-owner', 'permissions', 'read-only' (the storage), or None when files
    are missing or changed. Looks only; a repair builds a new runtime from the
    verified archive and never changes the owner or mode of anything else."""
    destination = Path(destination)
    try:
        if os.statvfs(destination).f_flag & os.ST_RDONLY:
            return 'read-only'
        owner = destination.stat().st_uid
    except OSError:
        return None
    closed = False
    path = runtime(destination)
    for name in ('', 'jre', 'bin', 'java'):
        path = path / name if name else path
        try:
            info = path.lstat()
        except PermissionError:
            return 'permissions'
        except OSError:
            break
        if info.st_uid != owner:
            return 'wrong-owner'
        closed = closed or not info.st_mode & 0o100
    return 'permissions' if closed else None


def runtime_state(destination, deep=False):
    """'absent', 'installed' or 'damaged', from the files alone: the Java
    runtime is never started for this. deep compares every file with the
    manifest of the verified archive ('installed' then means intact)."""
    from .backups import file_digest

    folder = runtime(destination)
    if not runtime_present(destination):
        return 'absent'
    java = folder / 'jre' / 'bin' / 'java'
    try:
        manifest = json.loads((folder / 'jre.manifest.json').read_text())['files']
        if not java.is_file() or not java.stat().st_mode & 0o100:
            return 'damaged'
        for name, item in manifest.items():
            path = folder / 'jre' / name
            info = path.stat()
            if info.st_size != item['size'] or (item['exec'] and not info.st_mode & 0o100):
                return 'damaged'
            if deep and file_digest(path) != item['sha256']:
                return 'damaged'
        jar = Path(destination) / 'runtime'
        if (
            deep
            and file_digest(jar / 'tianai-service.jar')
            != (jar / 'SHA256SUMS').read_text().split()[0]
        ):
            return 'damaged'
    except (OSError, ValueError, KeyError, TypeError):
        return 'damaged'
    return 'installed'


def carry_over(previous, stage):
    """Copy the runtime of the replaced release into the new one, when it is
    whole. One with a wrong owner, wrong modes or changed files is not carried
    on: the setup step then installs it again from the verified archive."""
    if runtime_state(previous) != 'installed':
        return False
    try:
        shutil.copytree(runtime(previous), runtime(stage), symlinks=True)
        return True
    except (shutil.Error, OSError):
        shutil.rmtree(runtime(stage), ignore_errors=True)
        return False


def runtime_running(target, info=None):
    """True while the deployment's private Java service runs, False while it does
    not (sleeping), None when that cannot be seen. Looks at processes only."""
    jar = 'tianai-service.jar'
    try:
        if target.kind == 'docker':
            info = info or target.container()
            if not info or not (info.get('State') or {}).get('Running'):
                return False
            out = subprocess.run(
                ['docker', 'top', info['Id'], '-eo', 'pid,args'],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return jar in out.stdout if out.returncode == 0 else None
        wanted = str(Path(target.destination) / 'runtime' / jar)
        for entry in Path('/proc').iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                if wanted in (entry / 'cmdline').read_bytes().decode(errors='replace').split('\0'):
                    return True
            except OSError:
                continue
        return False
    except (common.InstallError, OSError, subprocess.SubprocessError):
        return None


def tianai_required(summary):
    """Whether removing the runtime could break sign-in: True, False, or None
    when the policy could not be read (which also blocks a removal)."""
    if not summary or (summary.get('present') and not summary.get('paired')):
        return None
    if summary['tianai']['external']:
        return False
    return 'tianai' in summary['captcha']['types']


def plan_removal(target, plan):
    """The facts of a removal, after everything that forbids it was checked."""
    destination = target.destination
    folder = runtime(destination)
    common.require(target.installed(), 'CAPTCHA Plus is not installed in this deployment')
    common.require(
        runtime_present(destination), 'The Tianai runtime is not installed in this deployment'
    )
    needed = tianai_required(target.settings_summary())
    common.require(
        needed is not None,
        'The security settings could not be read, so it is not certain that sign-in works without '
        'Tianai; start the service (and upgrade CAPTCHA Plus if it is older than v0.14.2), then try again',
    )
    common.require(
        not needed,
        'Tianai is a required sign-in CAPTCHA of this deployment. Choose and test another CAPTCHA '
        'in the web security console first, then uninstall the runtime',
    )
    common.require(
        not folder.is_symlink() and folder.parent == Path(destination), 'Invalid runtime directory'
    )
    facts = {'runtime': str(folder)}
    plan.need(
        'tianai-remove',
        facts,
        'remove',
        f'天爱运行时 {folder}（扩展私有的 Java 与标记文件） / '
        f'the Tianai runtime {folder} (the extension’s private Java and its marker)',
    )
    plan.note(
        'preserve',
        '系统中的其他 Java、CAPTCHA Plus 与全部安全设置 / '
        'any other Java on this system, CAPTCHA Plus and every security setting',
    )
    return facts


def remove_runtime(target):
    """Delete the private runtime; later upgrades do not bring it back."""
    folder = runtime(target.destination)
    lock = (
        common.operation_lock(target.home / 'install.lock', common.GUARD_WAIT_SECONDS)
        if target.kind == 'docker'
        else common.operation_lock(target.path / '.captcha-plus-install.lock')
    )
    with lock:
        # Checked again under the lock: the policy may have changed meanwhile.
        common.require(
            tianai_required(target.settings_summary()) is False,
            'Tianai became a required sign-in CAPTCHA meanwhile; nothing was removed',
        )
        report.stage('remove')
        report.touched()
        aside = folder.with_name('.runtime-removed')
        if aside.exists():
            shutil.rmtree(aside)
        folder.rename(aside)
        shutil.rmtree(aside)
        if target.kind == 'docker' and os.geteuid() == 0:
            caps = docker_host.capabilities(target.home)
            if caps['update'] and caps['update']['tianai']:
                # A later console update must not install it again.
                caps['update'] = {'tianai': False}
                docker_host.save_capabilities(target.home, caps)
    report.record(
        'done',
        '天爱运行时已卸载 / Tianai runtime removed',
        lang.t('系统中的其他 Java 未改动', 'other Java installations were not touched'),
    )
