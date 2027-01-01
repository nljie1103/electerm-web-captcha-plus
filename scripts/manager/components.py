"""The optional components: choosing them, and the Tianai runtime itself.

Online update and Nginx repair are host permissions (manager/access.py);
Tianai is a private Java runtime inside the extension's directory. It comes
with the installer's normal, verified run (install or upgrade with --tianai)
or is installed, repaired (manager/tianai_runtime.py) and removed on its own.

Whether it may run where a deployment lives is asked before anything is said
about its files: a preference kept from an earlier release, or files that are
no longer used, are not a damaged installation where Tianai is not supported.

Tianai has two parts with two sources. The Java runtime (.runtime) comes from
its own verified archive and is replaced alone. The service file and its
checksum (runtime/) belong to the extension: a new Java cannot repair them,
only the signed release they came with can.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import common, docker_host, environment, lang, report

NAMES = {
    'tianai': ('天爱验证码运行时', 'Tianai CAPTCHA Runtime'),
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


def selection_lines(t, version, supported=True):
    """The component screen; t(zh, en) picks the language. supported: whether
    Tianai can run where the deployment is, or will be."""
    rows = [t(*NAMES[c]) for c in COMPONENTS]
    if not supported:
        rows[0] += t('（当前部署目录不支持）', ' (not supported in this directory)')
    rows += [
        t('安装全部组件（推荐）', 'Install All Components (Recommended)')
        if supported
        else t('安装全部可用组件（推荐）', 'Install All Available Components (Recommended)'),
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


def choose(ui, version, destination=None):
    """Ask once. Returns a tuple of components, or BACK. ui: tui.UI.
    destination: the extension's directory, which need not exist yet."""
    supported = destination is None or place(destination)['state'] == 'supported'
    ui.title(ui.t('选择安装组件', 'Select Installation Components'))
    for line in selection_lines(ui.t, version, supported):
        ui.write(line)
    while True:
        answer = ui.ask(ui.t('请选择', 'Select'), '4')
        chosen = parse_selection(answer)
        if chosen is BACK or (chosen is not None and (supported or 'tianai' not in chosen)):
            return chosen
        if chosen is not None and answer.strip() in ('', '4'):
            return tuple(c for c in chosen if c != 'tianai')
        if chosen is not None:
            for line in unsupported_text(place(destination)):
                ui.warn(ui.t(*line))
            continue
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

# What is said, in every view, where the private runtime cannot be used: the
# fact, then the reason. Neither is a fault, and nothing repairs it.
UNSUPPORTED = (
    (
        '当前部署目录不支持内置天爱，已跳过，无需修复。',
        'The built-in Tianai is not supported in this deployment directory; it is skipped and needs no repair.',
    ),
    (
        '宝塔会定期重设此目录的文件权限，可能导致内置 Java 无法运行。其他验证码不受此限制。',
        'BaoTa/aaPanel regularly resets the file permissions in this directory, so the bundled Java may '
        'stop working. The other CAPTCHAs are not affected.',
    ),
)
UNDETERMINED = (
    (
        '无法确认当前部署目录是否支持内置天爱，内置天爱保持停用。',
        'Whether this deployment directory supports the built-in Tianai cannot be determined, so it stays off.',
    ),
    (
        '无法读取部署目录的真实位置，请以 root 身份重新检查。其他验证码不受影响。',
        'The real location of the directory cannot be read; check again as root. The other CAPTCHAs are not affected.',
    ),
)


def unsupported_text(record):
    """((zh, en) what holds here, (zh, en) why) of a place() that is not 'supported'."""
    return UNSUPPORTED if record['state'] == 'protected_environment' else UNDETERMINED


def unsupported(record):
    """The same in the language of this run."""
    fact, reason = unsupported_text(record)
    return lang.t(fact[0] + reason[0], fact[1] + ' ' + reason[1])


def place(destination):
    """environment.assess() of the directory the extension is in, or will be:
    a plan is made before the directories of a new deployment exist."""
    path = Path(destination)
    try:
        while not path.exists() and path != path.parent:
            path = path.parent
    except OSError:
        # Closed to this user: where it really is cannot be seen.
        return {'state': 'unknown', 'reason': 'path-unresolved', 'path': str(destination)}
    return environment.assess(path)


def runtime(destination):
    return Path(destination) / '.runtime'


def runtime_present(destination):
    """Whether it was chosen once (the preference) or its files are there."""
    folder = runtime(destination)
    try:
        return (folder / 'tianai-enabled').is_file() or runtime_files(destination)
    except PermissionError:
        # It is there, but closed to this user (runtime_fault says why).
        return True


def runtime_files(destination):
    """Whether files of a Java runtime are there, used or not."""
    try:
        return (runtime(destination) / 'jre').exists()
    except PermissionError:
        return True


def local_state(destination, deep=False, record=None):
    """What can be said of the private runtime of a deployment:

    unsupported   the panel resets this directory: skipped, not a fault
    undetermined  where the directory really is cannot be seen
    absent, installed, damaged, extension-damaged
                  as runtime_state(), where it is supported
    """
    found = (record or place(destination))['state']
    if found == 'protected_environment':
        return 'unsupported'
    return runtime_state(destination, deep) if found == 'supported' else 'undetermined'


UNUSABLE = ('unsupported', 'undetermined')


DIGEST = re.compile('[0-9a-f]{64}')

# service_fault: what is wrong, and that only the release itself puts it right.
SERVICE_FAULTS = {
    'service-missing': ('天爱服务文件缺失', 'the Tianai service file is missing'),
    'service-changed': (
        '天爱服务文件不完整或被修改',
        'the Tianai service file is incomplete or was changed',
    ),
    'checksum-missing': (
        '天爱服务文件的校验清单缺失',
        'the checksum of the Tianai service file is missing',
    ),
    'checksum-invalid': (
        '天爱服务文件的校验清单为空或格式错误',
        'the checksum of the Tianai service file is empty or malformed',
    ),
    'service-closed': (
        '无法读取天爱服务文件，请先检查文件权限与存储',
        'the Tianai service file cannot be read; check its permissions and the storage first',
    ),
}
SERVICE_REMEDY = (
    '该文件属于 CAPTCHA Plus 扩展，单独重装 Java 运行时无法修复。请在宿主机运行 electerm-captcha repair：'
    '它会先显示计划，确认后从已验证签名的发布重新安装当前版本，保留设置、密钥与已启用的组件。',
    'The file belongs to the CAPTCHA Plus extension, and another Java runtime does not repair it. Run '
    'electerm-captcha repair on this host: it shows its plan first and, once confirmed, installs the same release '
    'again from its signed source; settings, keys and the enabled components are kept.',
)


def service_text(fault):
    """((zh, en) what is wrong, (zh, en) what to do) for a service_fault()."""
    return SERVICE_FAULTS[fault], SERVICE_REMEDY


def service_fault(destination):
    """Why the extension's own part of Tianai cannot be used, a key of
    SERVICE_FAULTS, or None when the service file is the released one. The
    same judgement as scripts/check-runtime.js."""
    from .backups import file_digest

    folder = Path(destination) / 'runtime'
    try:
        words = (folder / 'SHA256SUMS').read_text(encoding='ascii', errors='replace').split()
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return 'checksum-missing'
    except OSError:
        return 'service-closed'
    if not words or not DIGEST.fullmatch(words[0]):
        return 'checksum-invalid'
    try:
        same = file_digest(folder / 'tianai-service.jar') == words[0]
    except (FileNotFoundError, IsADirectoryError):
        return 'service-missing'
    except OSError:
        return 'service-closed'
    return None if same else 'service-changed'


def manifest_files(folder):
    """{name: {'size', 'sha256', 'exec'}} of the Java archive that was
    installed, or None when the record of it is missing, cut off or not one
    that scripts/install-runtime.js writes: nothing can be compared with it
    then. Raises OSError when it is there and cannot be read."""
    try:
        data = json.loads((folder / 'jre.manifest.json').read_text(encoding='utf8'))
    except (FileNotFoundError, ValueError):
        return None
    files = data.get('files') if isinstance(data, dict) and data.get('version') == 1 else None
    if not isinstance(files, dict) or 'bin/java' not in files:
        return None
    for name, item in files.items():
        parts = name.split('/')
        if not isinstance(item, dict) or '' in parts or '..' in parts or '.' in parts:
            return None
        size, digest = item.get('size'), item.get('sha256')
        if type(size) is not int or size < 0 or not isinstance(item.get('exec'), bool):
            return None
        if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
            return None
    return files


def runtime_fault(destination):
    """Why a Java runtime that is not whole cannot be used, or repaired in place:
    'wrong-owner', 'permissions', 'read-only' (the storage), 'unrecorded' (no
    usable record of its files), or None when files are missing or changed.
    Looks only; a repair builds a new runtime from the verified archive and
    never changes the owner or mode of anything else."""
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
            return None
        if info.st_uid != owner:
            return 'wrong-owner'
        closed = closed or not info.st_mode & 0o100
    if closed:
        return 'permissions'
    try:
        return 'unrecorded' if manifest_files(runtime(destination)) is None else None
    except OSError:
        return 'permissions'


def runtime_state(destination, deep=False):
    """'absent' (not chosen here), 'extension-damaged' (service_fault: only the
    release itself puts it right), 'installed' or 'damaged' (java_state)."""
    if not runtime_present(destination):
        return 'absent'
    return 'extension-damaged' if service_fault(destination) else java_state(destination, deep)


def java_state(destination, deep=False):
    """'absent', 'installed' or 'damaged' of the Java runtime alone, from its
    files: it is never started for this. deep compares every file with the
    manifest of the verified archive ('installed' then means intact)."""
    from .backups import file_digest

    folder = runtime(destination)
    if not runtime_present(destination):
        return 'absent'
    java = folder / 'jre' / 'bin' / 'java'
    try:
        files = manifest_files(folder)
        if files is None or not java.is_file() or not java.stat().st_mode & 0o100:
            return 'damaged'
        for name, item in files.items():
            path = folder / 'jre' / name
            info = path.stat()
            if info.st_size != item['size'] or (item['exec'] and not info.st_mode & 0o100):
                return 'damaged'
            if deep and file_digest(path) != item['sha256']:
                return 'damaged'
    except OSError:
        return 'damaged'
    return 'installed'


class Impossible(common.InstallError):
    """The one thing asked for cannot be done here; nothing was changed."""


def require_supported(destination, more=('', '')):
    """Refuse to install or repair the runtime where it cannot be used."""
    record = place(destination)
    if record['state'] != 'supported':
        raise Impossible(unsupported(record) + lang.t(*more))


def require_service(destination):
    """Refuse to install or repair the Java runtime alone where the part of the
    extension it works for is damaged: it could not be used afterwards."""
    fault = service_fault(destination)
    if fault:
        what, remedy = service_text(fault)
        raise Impossible(
            lang.t(what[0] + '。' + remedy[0], what[1][:1].upper() + what[1][1:] + '. ' + remedy[1])
        )


def refuse_impossible(args, installed, version, destination):
    """`--tianai` on an installation that already has this release, and nothing
    else asked for, is about the runtime alone. Where that cannot be used it
    is refused here, before anything else is looked at or changed: installing
    the same extension again would not bring it. What was asked for besides
    is carried out, and the plan says what is not."""
    if not args.tianai or not installed or 'v' + installed != version:
        return
    if args.online_update or getattr(args, 'web_repair', False):
        return
    require_supported(
        destination,
        (
            '如只想重新安装核心扩展，请去掉 --tianai。',
            ' To install only the core extension again, leave out --tianai.',
        ),
    )


def carry_over(previous, stage):
    """Copy the runtime of the replaced release into the new one, when it is
    whole. One with a wrong owner, wrong modes or changed files is not carried
    on: the setup step then installs it again from the verified archive."""
    if java_state(previous) != 'installed':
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
