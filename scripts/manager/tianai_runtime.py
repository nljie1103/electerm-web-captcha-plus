"""Install or repair the private Tianai runtime of a deployment, and nothing
else: no release is downloaded, the extension is not installed again, no
backup is made or removed, and the service is neither stopped nor restarted.

The new runtime is prepared in a directory of its own beside the extension,
from the verified archive its own scripts name, and has to pass their
self-test there. Only then it takes the place of the old one, which comes
back when anything goes wrong. The service looks for the runtime each time
it starts Tianai, so the next sign-in that needs it finds the new one.

Where the panel resets the directory of the deployment Tianai is not
supported (manager/environment.py); such a request is refused before anything
is prepared, because no repair could last. So is one where the extension's own
service file or its checksum is damaged: every new runtime is tested with it.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import common, components, consent, deploy, report

# What install-runtime.js and check-tianai.js need of the extension.
NEEDED = ('package.json', 'captcha', 'failure-log.js', 'runtime', 'scripts')
KEY = 'tianai-install'


def image_of(target):
    """The image a Docker deployment runs, in which its Java is checked."""
    if target.kind != 'docker':
        return None
    info = target.container()
    common.require(info and info.get('Image'), 'The container of this deployment is not there')
    return info['Image']


def owner_required(target):
    """What is written belongs to the user of the extension's directory."""
    if target.kind == 'source':
        common.require(
            target.destination.stat().st_uid == os.geteuid(),
            'Run this as the user who owns the deployment',
        )


def plan_repair(target, plan):
    """The facts of an installation or repair of the runtime alone, or None
    (noted) when the files are whole and there is nothing to repair."""
    destination = target.destination
    folder = components.runtime(destination)
    common.require(
        not folder.is_symlink() and folder.parent == Path(destination), 'Invalid runtime directory'
    )
    owner_required(target)
    components.require_service(destination)
    state = components.runtime_state(destination, deep=True)
    if state == 'installed':
        plan.note(
            'preserve',
            '天爱验证码运行时：文件完整，无需修复 / Tianai CAPTCHA runtime: its files are intact, no repair needed',
        )
        return None
    facts = {'runtime': str(folder), 'state': state}
    plan.need(
        KEY,
        facts,
        'install',
        f'天爱 Java 运行时 {folder}（扩展私有，来自经校验的安装包，通过自检后才启用） / '
        f'the Tianai Java runtime {folder} (private to the extension, from the verified archive, used only after it '
        'passed its self-test)',
    )
    plan.note(
        'preserve',
        '核心扩展、安全设置、备份与宿主授权；不重新安装扩展，不重启服务 / the core extension, the security settings, '
        'backups and host permissions; the extension is not installed again and the service is not restarted',
    )
    return facts


def prepared(target, image):
    """A directory beside the extension with a runtime that passed its self-test."""
    destination = target.destination
    stage = Path(tempfile.mkdtemp(prefix='.captcha-plus-stage-', dir=destination.parent))
    try:
        stage.chmod(0o755)
        for name in NEEDED:
            source = destination / name
            if source.is_dir():
                shutil.copytree(source, stage / name)
            else:
                shutil.copy2(source, stage / name)
        try:
            deploy.in_stage(stage, deploy.TIANAI_SETUP, image)
        except (OSError, subprocess.CalledProcessError) as exc:
            # The result shows the last lines of the program: a download that
            # was refused, a checksum, or what the self-test found.
            raise common.InstallError(
                'The Java runtime could not be installed or did not pass its self-test; the previous files are unchanged'
            ) from exc
        if image:
            deploy.readable(stage / '.runtime')
        (stage / '.runtime/tianai-enabled').touch()
        common.require(
            components.runtime_state(stage, deep=True) == 'installed',
            'The new Java runtime is not complete; the previous files are unchanged',
        )
        return stage
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def exchange(destination, stage):
    """Put the new runtime where the old one was; the old one comes back when
    that fails. Returns a leftover this user may not delete, or None."""
    folder = components.runtime(destination)
    aside = None
    if folder.exists():
        aside = Path(tempfile.mkdtemp(prefix='.runtime-replaced-', dir=destination))
        aside.rmdir()
        folder.rename(aside)
    try:
        (stage / '.runtime').rename(folder)
        common.require(
            components.runtime_state(destination, deep=True) == 'installed',
            'The new Java runtime is not complete',
        )
    except BaseException:
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        if aside:
            aside.rename(folder)
        raise
    if aside:
        shutil.rmtree(aside, ignore_errors=True)
    return aside if aside and aside.exists() else None


def repair(target, facts):
    """Prepare, check and exchange, under the lock of every other operation."""
    common.require(consent.approved(KEY, facts, lambda plan: None), 'Not approved')
    lock = (
        common.operation_lock(target.home / 'install.lock', common.GUARD_WAIT_SECONDS)
        if target.kind == 'docker'
        else common.operation_lock(target.path / '.captcha-plus-install.lock')
    )
    with lock:
        # Looked at again under the lock: the plan may have waited for hours.
        components.require_supported(target.destination)
        components.require_service(target.destination)
        report.stage('runtime')
        stage = prepared(target, image_of(target))
        try:
            report.stage('runtime-switch')
            report.touched()
            left = exchange(target.destination, stage)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    report.record('done', deploy.TIANAI, deploy.TIANAI_READY)
    if left:
        report.record(
            'kept',
            '旧的运行时文件（属于其他用户，无法删除） / the previous runtime files (they belong to another user and '
            'cannot be deleted)',
            str(left),
        )
