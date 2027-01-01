"""Put a local backup back: extension, security settings, or both.

The service is stopped while the files change and starts again only with
CAPTCHA Plus: the host's registration (config.js, or the mounts in the
Compose file) is never removed, so there is no moment in which sign-in is
served with the password alone. The state before the restore is itself kept
as an automatic backup first; any failure puts it back and says whether that
was verified.

This is the local recovery policy, separate from the download policy: a
backup is trusted because this installer made it on this host (private
directory, digests), not because of a release signature.
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import (
    backups,
    common,
    compose_registration,
    deploy,
    docker_host,
    docker_install,
    lang,
    login_captcha,
    messages,
    persistence,
    preflight,
    report,
    systemd,
)

DATABASE = ('settings.sqlite', 'settings.key')
SIDE_FILES = ('settings.sqlite-journal', 'settings.sqlite-wal', 'settings.sqlite-shm')


class Service:
    """Stop, start and check the one deployment being restored."""

    def __init__(self, target):
        self.target = target
        self.docker = target.kind == 'docker'
        if self.docker:
            self.dep = target.deployment()
        else:
            common.require(target.unit, 'Restoring needs the systemd service of the host')
            self.control = systemd.SystemdControl(target.unit)
            self.probe = systemd.source_probe_config(target.path, target.unit)

    def stop(self):
        if self.docker:
            common.run(*self.dep.cmd, 'stop', self.dep.service)
        else:
            self.control.command('stop')

    def start(self):
        if self.docker:
            # Recreated, not started: the old container still holds the
            # directory that was replaced.
            docker_install.recreate(self.dep.cmd, self.dep.service)
        else:
            try:
                self.control.command('start')
            except subprocess.CalledProcessError as exc:
                raise common.InstallError(
                    'The service did not start with CAPTCHA Plus', 'health-check-failed'
                ) from exc

    def check(self):
        """CAPTCHA Plus loads and refuses its console without a session."""
        if self.docker:
            try:
                docker_install.check_http(self.dep.cmd, self.dep.service, True)
            except subprocess.CalledProcessError as exc:
                raise common.InstallError(
                    'The service did not start with CAPTCHA Plus', 'health-check-failed'
                ) from exc
            docker_host.verify_created(self.dep.container_info(), self.dep.compose, self.dep.home)
        else:
            systemd.check_source_http(self.target.unit, self.probe)


def verify(target, entry):
    """Everything that can be checked before anything changes. Returns the
    result of the integrity check; raises when the backup must not be used."""
    ok, reason = backups.compatibility(target, entry)
    common.require(ok, lang.pick(reason))
    state = backups.integrity(entry)
    common.require(
        state in ('ok', 'unverified'),
        lang.t('此备份不能使用：', 'This backup cannot be used: ')
        + lang.pick(backups.INTEGRITY[state]),
    )
    settings = backups.settings_folder(entry)
    summary = None
    if settings is not None:
        # Always proved anew: the key beside the database must decrypt it.
        with tempfile.TemporaryDirectory(
            prefix='.verify-', dir=backups.ensure_store(target)
        ) as work:
            copy = Path(work) / 'settings'
            backups.snapshot_settings(settings, copy)
            summary = backups.check_pair(target, copy)
            common.require(
                summary.get('paired'),
                'The security database and the key of this backup do not belong together',
            )
    version = entry['extension'].get('version')
    if version and login_captcha.predates('v' + version):
        login_captcha.keep_enforced(
            None,
            'v' + version,
            lambda: (
                summary.get('temporaryCaptchaChange')
                if summary
                else login_captcha.temporary(target)
            ),
        )
    return state


def replace_settings(target, source):
    """Swap the database and its key, keeping the directory's owner. The caller
    has stopped the service."""
    directory = target.settings_dir()
    common.require(directory is not None, 'The security settings directory was not found')
    owner = directory.parent.stat() if not directory.exists() else directory.lstat()
    if not directory.exists():
        directory.mkdir(mode=0o700)
        if os.geteuid() == 0:
            os.chown(directory, owner.st_uid, owner.st_gid)
    common.require(not directory.is_symlink(), 'Invalid security settings directory')
    for name in DATABASE:
        staged = directory / ('.' + name + '.restore')
        staged.unlink(missing_ok=True)
        fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as out, open(source / name, 'rb') as data:
            shutil.copyfileobj(data, out)
            out.flush()
            os.fsync(out.fileno())
        if os.geteuid() == 0:
            os.chown(staged, owner.st_uid, owner.st_gid)
    # The journal of the old database must not be applied to the new one.
    for name in SIDE_FILES:
        (directory / name).unlink(missing_ok=True)
    for name in DATABASE:
        os.replace(directory / ('.' + name + '.restore'), directory / name)


def restore_trust(target, entry):
    """Put a lost proxy trust back, only when the repair it belongs to is still
    installed with the same private token. A trust in force is never replaced."""
    saved = (entry.get('folder') or Path('/nonexistent')) / 'proxy-trust.json'
    if not saved.is_file() or backups.proxy_trust(target):
        return False
    values = json.loads(saved.read_text())
    token = values.get('PLUS_TRUSTED_PROXY_TOKEN')
    if target.kind == 'docker':
        from proxy_repair import docker_job

        helper = docker_job.helper_for(target.path, target.service)
        if not helper.parent.exists() or docker_job.helper_plan(helper)['token'] != token:
            return False
        docker_job.set_trust(
            target.deployment(), docker_host.trust_env(values['PLUS_TRUSTED_PROXY_IPS'], token)
        )
        return True
    from proxy_repair import env_file, repair_plan

    settings = target.settings_dir()
    if not (settings / 'proxy-repair.json').is_file():
        return False
    if repair_plan.read_plan(settings)['token'] != token:
        return False
    path = target.path / '.env'
    env_file.atomic_env(path, env_file.edit_env(path.read_text(), values, env_file.parse_env))
    return True


def register(target):
    """The restored release's own registration (never less than before)."""
    if target.kind == 'source':
        common.run('node', target.destination / 'scripts/manage-host.js', 'install', target.path)
        persistence.ensure(target.unit, target.path, target.destination)
        return
    dep = target.deployment()
    queue = os.geteuid() == 0
    if not (target.destination / 'docker-config.js').is_file():
        (target.destination / 'docker-config.js').write_text(docker_install.docker_config())
    compose_registration.register(dep.compose, dep.service, dep.home, dep.project, queue)
    common.run(*dep.cmd, 'config', '--quiet')


def run(target, entry):
    """Restore, verified; the caller showed the plan and holds no lock.

    Returns {'recovery': id of the backup made first, 'extension': version or
    None, 'settings': bool, 'trust': bool}.
    """
    if target.kind == 'docker':
        lock = common.operation_lock(target.home / 'install.lock', common.GUARD_WAIT_SECONDS)
    else:
        lock = common.operation_lock(target.path / '.captcha-plus-install.lock')
    with lock:
        return _run(target, entry)


def _run(target, entry):
    report.stage('requirements')
    verify(target, entry)
    service = Service(target)
    extension, settings = backups.extension_folder(entry), backups.settings_folder(entry)
    destination, root = target.destination, backups.ensure_store(target)
    report.stage('backup')
    recovery = backups.create(target, 'before-restore', copy_extension=extension is None)
    journal = root / backups.JOURNAL
    stage = retired = None
    try:
        if extension is not None:
            report.stage('prepare')
            backups.require_space(destination.parent, backups.tree_size(extension))
            stage = Path(tempfile.mkdtemp(prefix='.captcha-plus-stage-', dir=destination.parent))
            stage.rmdir()
            shutil.copytree(extension, stage, symlinks=True)
            stage.chmod(0o755)
            for marker in (deploy.HEALTHY, deploy.FAILED):
                (stage / marker).unlink(missing_ok=True)
            common.require(
                entry.get('legacy')
                or backups.tree_digest(stage)[0] == entry['extension']['digest'],
                'The copied extension does not match the backup',
            )
        docker_host.atomic_private(
            journal, json.dumps({'backup': entry['id'], 'recovery': recovery['id']})
        )
    except BaseException:
        if stage and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
        journal.unlink(missing_ok=True)
        backups.discard(target, recovery['id'])
        raise
    trust = changed = False
    try:
        report.stage('restore')
        report.touched()
        service.stop()
        if stage is not None:
            retired = deploy.activate(stage, destination)
        if settings is not None:
            changed = True
            replace_settings(target, settings)
        if stage is not None:
            register(target)
        trust = restore_trust(target, entry)
        report.stage('verify')
        service.start()
        service.check()
        deploy.mark_healthy(destination)
    except BaseException:
        undo(target, service, recovery, retired, changed)
        journal.unlink(missing_ok=True)
        raise
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage, ignore_errors=True)
    if retired is not None:
        backups.retire(target, recovery['id'], retired)
    journal.unlink(missing_ok=True)
    backups.prune(target)
    return {
        'recovery': recovery['id'],
        'extension': entry['extension'].get('version') if extension is not None else None,
        'settings': settings is not None,
        'trust': trust,
        'at': int(time.time()),
    }


def undo(target, service, recovery, retired, settings_changed):
    """Back to the state before the restore. Its result is judged by the caller,
    who inspects the deployment again."""
    try:
        service.stop()
    except (common.InstallError, OSError, subprocess.SubprocessError):
        messages.say('Rollback: the service could not be stopped first.', flush=True)
    if settings_changed and recovery['settings']['present']:
        replace_settings(target, backups.store(target) / recovery['id'] / 'settings')
    if retired is not None:
        # The candidate is only a copy of a backup that still exists.
        candidate = deploy.reserve_backup(target.destination)
        target.destination.rename(candidate)
        retired.rename(target.destination)
        shutil.rmtree(candidate, ignore_errors=True)
        register(target)
    service.start()
    service.check()
    backups.discard(target, recovery['id'])


def plan(target, entry, plan_):
    """What a restore will do, for the run's single confirmation."""
    version = entry['extension'].get('version')
    has_settings = entry['settings'].get('present')
    plan_.note('detected', '备份 / Backup: ' + entry['id'] + ' · ' + backups.describe(entry))
    plan_.note(
        'detected',
        lang.t('当前版本：', 'Current version: ') + 'v' + str(target.installed()),
    )
    facts = {'backup': entry['id'], 'path': str(target.path)}
    parts = []
    if version:
        parts.append(f'CAPTCHA Plus v{version}')
    if has_settings:
        parts.append(
            lang.t(
                '安全设置（验证码、二次验证、限流等）及其密钥',
                'the security settings (CAPTCHA, MFA, rate limits) with their key',
            )
        )
    plan_.need(
        'restore',
        facts,
        'migrate',
        lang.t('恢复：', 'Restore: ') + lang.t('与', ' and ').join(parts)
        if lang.current()
        else '恢复 / Restore: ' + ', '.join(parts),
    )
    if not has_settings:
        plan_.note(
            'preserve',
            '当前的安全设置（此备份不包含设置） / the current security settings (this backup has none)',
        )
    if not version:
        plan_.note('preserve', '当前的扩展文件 / the current extension files')
    plan_.note(
        'preserve',
        'Electerm Web、其数据与管理员密码；在线更新与 Nginx 修复授权；Nginx 站点配置 / '
        'Electerm Web, its data and administrator password; the online update and Nginx repair '
        'permissions; the Nginx site configuration',
    )
    if version and preflight.predates_capabilities('v' + version):
        plan_.note(
            'caution',
            f'v{version} 不支持相互独立的宿主授权：若源码部署只授权了网页 Nginx 修复而没有在线更新，宿主任务服务会停用，直到重新授权 / '
            f'v{version} does not know separate host permissions: on a source host with only the console '
            'Nginx repair granted, the host task service is switched off until it is authorized again',
        )
    plan_.note(
        'restart',
        '服务停止，恢复后启动一次；期间无法登录 / the service is stopped, restored and started once; '
        'sign-in is unavailable meanwhile',
    )
    plan_.note(
        'safety',
        '恢复前先把当前状态保存为自动备份；启动后验证扩展已加载且控制台要求登录，失败则自动退回 / '
        'the current state is saved as an automatic backup first; afterwards the extension must load '
        'and the console must require sign-in, or everything is put back',
    )
    return facts
