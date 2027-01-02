"""Installer actions beyond install, upgrade and uninstall: host permissions,
the Nginx repair of a source host, Tianai removal, backups, restart, and a
new Docker deployment. Each one shows a plan, asks once and reports what it
found afterwards (install.py runs them)."""

import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

import provision_updater
from manager import (
    access,
    backups,
    command,
    common,
    components,
    consent,
    deploy,
    docker_host,
    docker_install,
    host_env,
    lang,
    messages,
    overview,
    persistence,
    preflight,
    removal,
    report,
    restore,
    results,
    status,
    systemd,
    tianai_runtime,
)
from manager.target import Target

FAILURES = (common.InstallError, OSError, subprocess.SubprocessError, ValueError)
UPDATE, REPAIR = access.UPDATE, access.REPAIR


def docker_root(args):
    return args.mode == 'docker' and os.geteuid() == 0


def located(args):
    """The deployment of this run (its host and unit found when unambiguous)."""
    if args.mode == 'source':
        host = host_env.detect_host(args.host)
        args.host = str(host)
        args.systemd = preflight.source_unit(args, host)
    target = Target.of(args)
    if args.mode == 'docker':
        args.project_name = args.project_name or target.project
    return target


def standalone_target(args):
    """Host and service for a command of a source host's Nginx repair."""
    args.stopped = False
    target = located(args)
    common.require(args.systemd, 'Web proxy repair needs the systemd service of the host')
    return target


def describe_target(plan, target):
    version = target.installed()
    text = {
        'docker': 'Docker: ',
        'source': lang.t('源码部署：', 'Source deployment: '),
    }[target.kind] + str(target.path)
    if target.unit:
        text += ' · systemd ' + target.unit
    if target.service:
        text += ' · ' + target.service
    plan.note('detected', text + (f' · CAPTCHA Plus v{version}' if version else ''))
    return overview.describe(plan, target)


def installed(target):
    version = target.installed()
    common.require(version, 'CAPTCHA Plus is not installed in this deployment')
    return version


# Online update ----------------------------------------------------------------


def run_authorize_update(args):
    """Enable or repair the online update permission, without touching the rest."""
    report.stage('requirements')
    args.stopped = False
    target = located(args)
    installed(target)
    plan = consent.Plan('授权计划：在线更新 / Execution plan: authorize online update')
    describe_target(plan, target)
    if docker_root(args):
        import docker_cli

        dep = target.deployment()
        docker_cli.registered(dep)
        docker_cli.plan_update(plan, dep, True)
        plan.need(
            'authorize-update',
            {'home': str(dep.home)},
            'grant',
            '宿主代理的“在线更新”权限 / the host agent’s online update permission',
        )
        zh, en, _ = status.STATES[status.permissions(target)['repair']]
        plan.note(
            'preserve',
            f'网页一键修复授权的现状（{zh}）与 Nginx 配置 / '
            f'the console repair permission as it is ({en}) and the Nginx configuration',
        )
        if not consent.accept(plan, args.yes):
            return False
        report.stage('authorization')
        args.tianai = components.runtime_present(target.destination)
        docker_cli.enable_update(args, dep)
        common.require(
            docker_host.capabilities(dep.home)['update'],
            'The online update permission could not be verified',
        )
    else:
        if args.mode == 'source':
            common.require(args.systemd, 'Automatic updater needs a systemd-managed source host')
            now = provision_updater.authorized(Path(args.host), args.systemd)
            found = provision_updater.assess(args, plan, update=True, repair=now['repair'])
        else:
            now = {'repair': None}
            found = provision_updater.assess(args, plan)
        common.require(
            found is not None,
            getattr(args, 'worker_unavailable', '') or 'Host update authorization was not granted',
        )
        plan.note(
            'preserve',
            '网页一键修复授权的现状与 Nginx 配置 / the console repair permission as it is and the Nginx configuration',
        )
        if not consent.accept(plan, args.yes):
            return False
        report.stage('authorization')
        provision_updater.provision(args, update=True, repair=now['repair'])
    report.record(
        'done',
        UPDATE,
        '已授权并验证：仅可更新 CAPTCHA Plus / granted and verified: updates of CAPTCHA Plus only',
    )
    record_permissions(target, ('repair', 'nginx', 'guard'))
    return True


def record_permissions(target, names):
    """What an operation left as it was, looked up now."""
    plain = overview.Plain()
    now = status.permissions(target)
    real = status.real_ip(target)['real_ip']
    rows = {
        'core': ('CAPTCHA Plus 核心扩展 / CAPTCHA Plus core extension', ''),
        'update': (UPDATE, status.shown(plain, now['update'])),
        'repair': (REPAIR, status.shown(plain, now['repair'])),
        'nginx': (
            '现有 Nginx 配置与真实 IP / Existing Nginx configuration and real client IP',
            status.shown(plain, real),
        ),
        'guard': (
            '持久化保护 / Persistence protection',
            guard_text(target),
        ),
    }
    for name in names:
        report.record('kept', *rows[name])


def guard_text(target):
    try:
        if target.kind == 'docker':
            state = provision_updater.docker_agent_state(target.deployment())
            return {
                'active': '宿主代理运行中 / host agent running',
                'inactive': '宿主代理未运行 / host agent not running',
            }.get(state, '没有宿主代理 / no host agent')
        if target.unit:
            state = persistence.state(target.unit, target.path, target.destination)
            return (
                '没有启动检查 / no startup guard'
                if state == 'absent'
                else '启动检查已安装 / startup guard installed'
            )
    except FAILURES:
        return '未知 / unknown'
    return '没有 systemd 服务 / no systemd service'


def run_disable_update(args):
    """Withdraw the online update permission only; everything else stays."""
    report.stage('requirements')
    args.stopped = args.stopped or False
    target = located(args)
    plan = consent.Plan('执行计划：停用在线更新 / Execution plan: disable online update')
    describe_target(plan, target)
    if docker_root(args):
        import docker_cli

        dep = target.deployment()
        if docker_host.capabilities(dep.home)['update']:
            plan.need(
                'disable-update',
                {'home': str(dep.home)},
                'remove',
                '宿主代理的“在线更新”权限（宿主代理继续负责持久化保护） / '
                "the host agent's online update permission (the agent keeps guarding the registration)",
            )
        else:
            plan.note('detected', '在线更新未启用 / online update is not enabled')
    elif args.mode == 'source':
        worker = provision_updater.source_worker(Path(args.host), args.systemd)
        if worker and worker['update']:
            shared = console_repair(target) and worker['repair']
            plan.need(
                'disable-update',
                {'unit': worker['name'], 'shared': shared},
                'remove',
                '在线更新权限；宿主任务服务与其重启权限仍为网页 Nginx 修复保留 / '
                'the online update permission; the host task service and its restart permission stay for the console Nginx repair'
                if shared
                else '在线更新权限，以及不再需要的宿主任务服务与重启权限 / '
                'the online update permission, with the host task service and restart permission nothing else needs',
            )
        else:
            plan.note('detected', '在线更新未启用 / online update is not enabled')
    else:
        plan.note(
            'remove',
            '在线更新服务（如有） / the online update service, if any',
        )
    if not consent.accept(plan, args.yes):
        return False
    report.stage('authorization')
    if docker_root(args):
        if consent.planned('disable-update'):
            docker_cli.disable_update(dep)
            common.require(
                docker_host.capabilities(dep.home)['update'] is None, 'The grant is still present'
            )
        service = (
            '宿主代理（持久化保护仍需要） / Host agent (still needed by the persistence protection)'
        )
    elif args.mode == 'source':
        state = 'absent'
        if consent.planned('disable-update'):
            state = provision_updater.set_capabilities(args, False, shared)
        service = {
            'kept': '宿主任务服务（网页 Nginx 修复仍需要） / Host task service (still needed by the console Nginx repair)',
        }.get(state)
        if state == 'removed':
            report.record(
                'done',
                '宿主任务服务已移除，没有其他授权需要它 / Host task service removed; no other permission needs it',
            )
    else:
        provision_updater.disable(args)
        service = None
    report.record('done', '在线更新授权已撤销 / Online update authorization revoked')
    if service:
        report.record('kept', service)
    record_permissions(target, ('core', 'repair', 'nginx', 'guard'))
    return True


def console_repair(target):
    """Whether the console's repair rule of a source host exists."""
    import pwd

    from proxy_repair import root_helper, sudo_rule

    helper = root_helper.helper_for(target.path, target.unit)
    return sudo_rule.existing_rule(helper, pwd.getpwuid(os.getuid()).pw_name)


# Nginx repair of a source host ------------------------------------------------


def run_authorize_repair(args):
    """The console's one-click repair: its own permission, without online update."""
    from proxy_repair import terminal_setup

    report.stage('requirements')
    target = standalone_target(args)
    common.require(
        tuple(map(int, installed(target).split('.'))) >= (0, 6, 6),
        'Upgrade the installed extension to v0.6.6 or later first',
    )
    plan = consent.Plan(
        '授权计划：仅授权在网页中修复 Nginx / '
        'Execution plan: only authorize the Nginx repair in the web console'
    )
    describe_target(plan, target)
    now = provision_updater.source_worker(target.path, target.unit) or {'update': False}
    settings = target.settings_dir()
    repair = terminal_setup.assess(
        args, settings if settings and settings.is_dir() else None, args.domain
    )
    if repair['kind'] in ('kept', 'unavailable'):
        terminal_setup.describe(repair, plan)
        print(plan.render(), end='')
        raise common.InstallError(repair['reason'])
    updater = provision_updater.assess(args, plan, update=now['update'], repair=True)
    common.require(updater, getattr(args, 'worker_unavailable', ''))
    terminal_setup.describe(repair, plan)
    plan.note(
        'preserve',
        'Nginx 站点配置：本次只授权，不修改也不重载 Nginx；在线更新授权保持'
        + ('已授权' if now['update'] else '未授权')
        + ' / the Nginx site configuration: this only gives the permission and neither changes nor reloads '
        'Nginx; online update stays ' + ('granted' if now['update'] else 'not granted'),
    )
    if not consent.accept(plan, args.yes):
        return False
    report.stage('authorization')
    settings = provision_updater.provision(args, update=now['update'], repair=True)
    try:
        ok = terminal_setup.configure(args, settings, args.domain)
        common.require(ok, repair.get('reason') or 'Repair not configured')
    except BaseException:
        # The service must not keep a capability that was not granted.
        provision_updater.set_capabilities(args, now['update'], bool(now.get('repair')))
        raise
    access.granted(
        repair.get('domains') or [repair.get('domain')],
        access.until_revoked(),
        provision_updater.repair_seen(settings),
    )
    record_permissions(target, ('update',))
    results.after_grant(target)
    return True


def run_repair_ip(args):
    """Repair now with the administrator's own sudo; the console's permission is
    neither needed nor changed."""
    from proxy_repair import terminal_setup, web_job

    report.stage('requirements')
    target = standalone_target(args)
    settings = terminal_setup.private_settings_dir(target.path)
    plan = consent.Plan('修复计划：在终端修复访客 IP / Execution plan: repair IP from the terminal')
    describe_target(plan, target)
    found = terminal_setup.assess(args, settings, args.domain, web=False)
    terminal_setup.describe(found, plan)
    names = ', '.join(found.get('domains') or [str(found.get('domain'))])
    run = {'helper': str(found['helper']), 'domain': found.get('domain')}
    plan.need(
        'repair-run',
        run,
        'restart',
        f'为 {names} 应用 Nginx 修改、更新 .env 并停启 {args.systemd}，再验证 HTTPS 链路；任一步失败即回滚 / '
        f'apply the Nginx change for {names}, update .env, restart {args.systemd} and verify the '
        'HTTPS route; any failure rolls everything back',
    )
    plan.note(
        'preserve',
        '网页一键修复授权与在线更新授权的现状；无关的 Nginx 站点 / '
        'the console repair and online update permissions as they are; unrelated Nginx sites',
    )
    if not consent.accept(plan, args.yes):
        return False
    report.stage('nginx')
    common.require(consent.approved('repair-run', run, lambda plan: None), 'Repair not approved')
    # With a journal left, the repair was not undone completely.
    journal = settings / web_job.JOURNAL
    with results.watched(target, results.snapshot(target), also=lambda: not journal.exists()):
        report.touched()
        # The same sites as in the plan: naming the first one would leave out
        # the others and stop at the difference.
        terminal_setup.terminal_repair(args)
    return True


def run_revoke_console(args):
    """Only the console's permission to start a repair."""
    from proxy_repair import terminal_setup, web_job

    report.stage('requirements')
    target = standalone_target(args)
    worker = provision_updater.source_worker(target.path, target.unit)
    present = console_repair(target)
    plan = consent.Plan(
        '执行计划：撤销网页修复授权 / Execution plan: revoke the console repair permission'
    )
    describe_target(plan, target)
    if present:
        update = bool(worker and worker['update'])
        plan.need(
            'revoke-console',
            {'unit': args.systemd, 'update': update},
            'remove',
            '部署用户无密码运行修复器的 sudo 规则'
            + ('' if update else '，以及不再需要的宿主任务服务')
            + " / the deployment user's sudo rule for the repair helper"
            + ('' if update else ', with the host task service nothing else needs'),
        )
    else:
        plan.note('detected', '当前没有网页一键修复授权 / there is no console repair permission')
    terminal_setup.describe_kept(plan)
    if not consent.accept(plan, args.yes):
        return False
    if present:
        report.stage('authorization')
        web_job.revoke_console(args)
        if worker:
            provision_updater.set_capabilities(args, update, False)
    report.record('done', '网页一键修复授权已撤销 / Console repair permission revoked')
    record_permissions(target, ('update', 'nginx', 'guard'))
    return True


def run_revoke_repair(args):
    """Restore the original proxy configuration of a source host."""
    from proxy_repair import root_helper, terminal_setup, web_job

    report.stage('requirements')
    target = standalone_target(args)
    helper = root_helper.helper_for(target.path, args.systemd)
    worker = provision_updater.source_worker(target.path, target.unit)
    plan = consent.Plan(
        '执行计划：恢复原始代理配置 / Execution plan: restore the original proxy configuration'
    )
    describe_target(plan, target)
    present = helper.parent.exists() or helper.parent.is_symlink()
    if present:
        plan.need(
            'revoke',
            {'helper': str(helper)},
            'remove',
            '恢复 Nginx 站点，删除修复器、免密规则与 .env 中的代理信任 / '
            'restore the Nginx site; remove the helper, its passwordless rule and the .env proxy trust',
        )
        plan.note(
            'restart',
            f'{args.systemd}: '
            + lang.t('若 .env 改变则停启一次', 'stopped and started once if .env changes'),
        )
        terminal_setup.describe_restore(plan)
    else:
        plan.note(
            'detected',
            '没有由 CAPTCHA Plus 修改的代理配置 / no proxy configuration was changed by CAPTCHA Plus',
        )
    if not consent.accept(plan, args.yes):
        return False
    update = bool(worker and worker['update'])
    if present:
        report.stage('nginx')
        with results.watched(target, results.snapshot(target)):
            changed = web_job.revoke(args)
            report.touched()
            control = systemd.SystemdControl(args.systemd)
            if changed:
                control.command('stop')
                control.command('start')
            report.stage('verify')
            systemd.check_source_http(
                args.systemd, systemd.source_probe_config(target.path, args.systemd)
            )
        if worker and worker['enabled']:
            provision_updater.set_capabilities(args, update, False)
    terminal_setup.record_restored(update=update, present=present)
    return True


def run_verify_proxy(args):
    """Detect and verify: read-only, per domain (proxy_repair/diagnosis.py)."""
    from proxy_repair import diagnosis

    report.stage('requirements')
    target = located(args) if args.mode == 'docker' or args.stopped else standalone_target(args)
    installed(target)
    plain = overview.Plain()
    now = status.permissions(target)
    permission = (
        {'valid': 'ok', 'unauthorized': 'info'}.get(now['repair'], 'warn'),
        lang.t('网页一键修复授权：', 'Console repair permission: ')
        + status.repair_text(plain, now)
        + (
            lang.t('；sudo 规则，直到撤销前有效', '; a sudo rule, valid until revoked')
            if target.kind == 'source' and now['repair'] == 'valid'
            else ''
        ),
    )
    rows, result = diagnosis.run(target, permission)
    marks = {'ok': '✓', 'warn': '!', 'error': '✗', 'info': '-'}
    section = None
    for name, level, text in rows:
        if name != section:
            print('\n' + lang.pick(name), flush=True)
            section = name
        print(f'  {marks[level]} {text}', flush=True)
    for name, level, text in rows:
        if level == 'error':
            report.record('failed', name, text)
    if result:
        for domain in result['unanswered']:
            report.record(
                'unknown',
                lang.t('真实访客 IP：', 'Real client IP: ') + domain,
                lang.pick(diagnosis.silent_text(result['silent'].get(domain)))
                + lang.t('，当前无法确认', '; cannot be confirmed now'),
            )
        for domain in result['gone']:
            report.record(
                'skipped',
                lang.t('真实访客 IP：', 'Real client IP: ') + domain,
                lang.t(
                    '已没有指向本部署的站点，不再计入',
                    'no site leads to this deployment any more; not counted',
                ),
            )
        for domain in result['verified']:
            report.record(
                'done',
                lang.t('真实访客 IP：', 'Real client IP: ') + domain,
                lang.t('已验证', 'verified'),
            )
    elif not report.failed():
        report.record(
            'kept',
            '真实访客 IP / Real client IP',
            '未验证：没有可以端到端验证的修复 / not verified: there is no repair to verify end to end',
        )
    return True


# Tianai -------------------------------------------------------------------------


def run_install_tianai(args):
    """The runtime alone. Where it is not supported this is refused before a
    plan is made: there is nothing to agree to and nothing that could be done."""
    report.stage('requirements')
    target = located(args)
    installed(target)
    components.require_supported(target.destination)
    plan = consent.Plan(
        '执行计划：安装或修复天爱运行时 / Execution plan: install or repair the Tianai runtime'
    )
    describe_target(plan, target)
    facts = tianai_runtime.plan_repair(target, plan)
    if not consent.accept(plan, args.yes):
        return False
    if facts is None:
        report.record(
            'kept',
            deploy.TIANAI,
            '文件完整，无需修复，未做任何更改 / its files are intact; no repair needed, nothing was changed',
        )
        return True
    before = results.snapshot(target)
    with results.watched(target, before):
        tianai_runtime.repair(target, facts)
        report.stage('answers')
        common.require(
            before['answers'] == 'unreachable'
            or results.settled(target, before['answers'], 10) == before['answers'],
            'The service did not start with CAPTCHA Plus',
        )
    record_permissions(target, ('core',))
    return True


def run_remove_tianai(args):
    report.stage('requirements')
    target = located(args)
    plan = consent.Plan('执行计划：移除天爱运行时 / Execution plan: remove the Tianai runtime')
    describe_target(plan, target)
    facts = components.plan_removal(target, plan)
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('tianai-remove', facts, lambda p: None), 'Not approved')
    before = results.snapshot(target)
    with results.watched(target, before):
        components.remove_runtime(target)
        report.stage('answers')
        common.require(
            before['answers'] == 'unreachable'
            or results.settled(target, before['answers'], 10) == before['answers'],
            'The service did not start with CAPTCHA Plus',
        )
    record_permissions(target, ('core',))
    return True


# Restart ------------------------------------------------------------------------


def run_restart(args):
    """Restart this deployment only and check that CAPTCHA Plus loads."""
    report.stage('requirements')
    target = located(args)
    if target.kind == 'source':
        common.require(target.unit, 'Specify --systemd UNIT (or stop the host and pass --stopped)')
    else:
        common.require(
            target.service,
            'Cannot uniquely detect the official Electerm Web service. Specify --service.',
        )
    protected = target.registered()
    plan = consent.Plan('执行计划：重启 / Execution plan: restart')
    describe_target(plan, target)
    facts = {'path': str(target.path), 'service': target.service or target.unit}
    plan.need(
        'restart',
        facts,
        'restart',
        lang.t(
            f'重启 {target.service or target.unit}；期间无法登录，设置与数据不变',
            f'restart {target.service or target.unit}; sign-in is unavailable meanwhile, settings and data are unchanged',
        ),
    )
    plan.note(
        'preserve',
        '全部认证设置、CAPTCHA Plus 注册与持久化保护 / '
        'every authentication setting, the CAPTCHA Plus registration and the persistence protection',
    )
    if not consent.accept(plan, args.yes):
        return False
    before = results.snapshot(target)
    with results.watched(target, before):
        report.stage('switch')
        report.touched()
        if target.kind == 'docker':
            from proxy_repair import docker_job

            dep = target.deployment()
            with (
                common.operation_lock(target.home / 'install.lock', common.GUARD_WAIT_SECONDS)
                if (target.home.is_dir())
                else _nothing()
            ):
                docker_job.restart(dep)
                report.stage('verify')
                docker_install.check_http(dep.cmd, dep.service, protected)
        else:
            control = systemd.SystemdControl(target.unit)
            control.command('stop')
            control.command('start')
            report.stage('verify')
            systemd.check_source_http(
                target.unit,
                systemd.source_probe_config(target.path, target.unit),
                extension=protected,
            )
    report.record('done', '服务已重启 / Service restarted', target.service or target.unit)
    if protected:
        report.record(
            'done',
            'CAPTCHA Plus 已加载，控制台要求登录 / CAPTCHA Plus is loaded, the console requires a session',
        )
    else:
        report.record(
            'failed',
            'CAPTCHA Plus',
            '此部署没有安装 CAPTCHA Plus，登录只受密码保护 / not installed here, password-only sign-in',
        )
    return True


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# Backups --------------------------------------------------------------------------


def run_backup(args):
    report.stage('requirements')
    target = located(args)
    installed(target)
    plan = consent.Plan('执行计划：创建备份 / Execution plan: create a backup')
    describe_target(plan, target)
    plan.note(
        'safety',
        '包含扩展文件与 Java 运行时、安全数据库及其密钥、验证码与二次验证配置、代理信任；仅当前用户可读：'
        f'{backups.store(target)} / contains the extension files with the Java runtime, the security database with its '
        f'key, the CAPTCHA and MFA configuration and the proxy trust; readable only by this user: {backups.store(target)}',
    )
    print(plan.render(), end='', flush=True)
    report.stage('backup')
    with locked(target):
        data = backups.create(target, 'manual', copy_extension=True)
    entry = backups.find(target, data['id'])
    state = backups.integrity(entry)
    common.require(state == 'ok', 'The copied extension does not match the backup')
    report.record('done', '备份已创建并校验 / Backup created and checked', backups.describe(entry))
    report.fact('备份编号 / Backup ID', data['id'])
    report.fact('位置 / Location', str(backups.store(target) / data['id']))
    if not data['settings']['present']:
        report.finish(
            lang.t(
                '此部署还没有保存过安全设置，因此备份只包含扩展文件。',
                'No security settings were ever saved here, so the backup holds only the extension files.',
            )
        )
    report.finish(
        lang.t(
            '备份含有密钥与凭据，请勿放入公开目录。Electerm Web 自身的数据不在此备份中，请另行备份。',
            'The backup contains keys and credentials; never put it in a public directory. Electerm Web’s own data is '
            'not part of it: back that up separately.',
        )
    )
    return True


def locked(target):
    if target.kind == 'docker':
        return common.operation_lock(target.home / 'install.lock', common.GUARD_WAIT_SECONDS)
    return common.operation_lock(target.path / '.captcha-plus-install.lock')


def run_restore(args):
    report.stage('requirements')
    target = located(args)
    installed(target)
    common.require(args.backup and len(args.backup) == 1, 'No such backup of this deployment: -')
    entry = backups.find(target, args.backup[0])
    state = restore.verify(target, entry)
    plan = consent.Plan('执行计划：恢复本地备份 / Execution plan: restore a local backup')
    describe_target(plan, target)
    facts = restore.plan(target, entry, plan)
    plan.note('detected', lang.t('完整性：', 'Integrity: ') + lang.pick(backups.INTEGRITY[state]))
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('restore', facts, lambda p: None), 'Not approved')
    before = results.snapshot(target)
    with results.watched(target, before):
        done = restore.run(target, entry)
    if done['extension']:
        report.record(
            'done', 'CAPTCHA Plus 核心扩展 / CAPTCHA Plus core extension', 'v' + done['extension']
        )
    if done['settings']:
        report.record(
            'done', '安全设置及其密钥已恢复 / Security settings and their key restored', entry['id']
        )
    if done['trust']:
        report.record('done', '代理信任已恢复 / Proxy trust restored')
    report.record(
        'done',
        '恢复前的状态已自动备份 / The state before the restore was backed up',
        done['recovery'],
    )
    follow_release(args, target)
    results.deployment_facts(target)
    return True


def follow_release(args, target):
    """After the extension became another release: the host services run its code."""
    try:
        if docker_root(args):
            import docker_cli

            docker_cli.refresh_agent(target.deployment())
            report.record('kept', '宿主代理，授权不变 / Host agent, permissions unchanged')
        elif target.kind == 'source':
            state = provision_updater.adapt_worker(args, 'v' + target.installed())
            if state == 'suspended':
                report.record(
                    'skipped',
                    access.SERVICE,
                    '该版本不支持相互独立的授权，服务已停用 / this release does not know separate permissions; the service was switched off',
                )
            elif state != 'absent':
                report.record(
                    'kept', '宿主任务服务，授权不变 / Host task service, permissions unchanged'
                )
    except FAILURES as exc:
        report.record('failed', access.SERVICE, messages.explain(exc))


def run_clean_backups(args):
    """Delete exactly the backups that are listed (or, without IDs, the automatic
    ones beyond the retention)."""
    report.stage('requirements')
    target = located(args)
    found = backups.entries(target)
    if args.backup:
        chosen = [backups.find(target, backup_id) for backup_id in dict.fromkeys(args.backup)]
        candidates = []
    else:
        chosen = backups.surplus(target, backups.retention(target), found)
        candidates = backups.failed_candidates(target) if not backups.restoring(target) else []
    guarded = backups.protected(target, found)
    for entry in chosen:
        common.require(
            entry['id'] not in guarded,
            lang.t('此备份不能删除：', 'This backup cannot be deleted: ')
            + entry['id']
            + ' ('
            + lang.pick(guarded.get(entry['id'], ''))
            + ')',
        )
    plan = consent.Plan('执行计划：清理备份 / Execution plan: delete backups')
    describe_target(plan, target)
    if not chosen and not candidates:
        plan.note('detected', '没有需要清理的备份 / there is nothing to delete')
        consent.accept(plan, args.yes)
        report.record('kept', '所有备份 / All backups', '没有需要清理的备份 / nothing to delete')
        return True
    facts = {'ids': [e['id'] for e in chosen], 'candidates': [str(p) for p in candidates]}
    plan.need(
        'clean',
        facts,
        'remove',
        *[backups.describe(e) + ' · ' + e['id'] for e in chosen],
        *[
            lang.t('失败的升级留下的副本：', 'copy left by a failed upgrade: ') + str(p)
            for p in candidates
        ],
    )
    plan.note(
        'preserve',
        'Electerm Web 的数据、其他部署的备份、最近的恢复点与未列出的备份 / '
        "Electerm Web's data, other deployments' backups, the latest recovery point and every backup not listed",
    )
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('clean', facts, lambda p: None), 'Not approved')
    report.stage('remove')
    with locked(target):
        for entry in chosen:
            backups.delete(target, entry)
            report.record('done', '已删除 / Deleted', entry['id'])
        for path in candidates:
            shutil.rmtree(removal.safe_directory(path))
            report.record('done', '已删除 / Deleted', path.name)
    return True


# Uninstall ------------------------------------------------------------------------


def leave_installed_copy():
    """A complete uninstall deletes the copy this program may be running from:
    continue from a private copy of the scripts."""
    if os.environ.get('CAPTCHA_PLUS_RELOCATED') or not (common.ROOT / deploy.MARKER).is_file():
        return
    work = Path(tempfile.mkdtemp(prefix='electerm-captcha-uninstall-'))
    skip = shutil.ignore_patterns('__pycache__')
    for name in ('scripts', 'settings', 'captcha', 'limits', 'runtime'):
        shutil.copytree(common.ROOT / name, work / name, ignore=skip)
    for name in ('install.sh', 'package.json'):
        shutil.copy2(common.ROOT / name, work / name)
    os.environ['CAPTCHA_PLUS_RELOCATED'] = str(work)
    # Ctrl+C is the copy's to handle: it rolls back before it ends.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    code = subprocess.call([sys.executable, str(work / 'scripts' / 'install.py'), *sys.argv[1:]])
    shutil.rmtree(work, ignore_errors=True)
    sys.exit(code)


def plan_purge(plan, target, purge):
    """Adds what is kept or deleted; returns the settings directory to delete."""
    settings = target.settings_dir()
    if not purge:
        plan.note(
            'preserve',
            '扩展数据：安全设置数据库及其密钥、二次验证配置、Java 运行时与备份 / '
            'the extension data: security database with its key, MFA configuration, Java runtime and backups',
        )
    else:
        # Never reported as deleted when it cannot be reached from here.
        problem = backups.unavailable(target)
        common.require(not problem, problem)
        removal.describe(target, plan)
        plan.note(
            'caution',
            '验证码凭据、二次验证密钥与恢复代码将被永久删除，无法恢复 / '
            'CAPTCHA credentials, MFA secrets and recovery codes are deleted for good and cannot be recovered',
        )
    plan.note(
        'preserve',
        'Electerm Web 官方程序、其数据与数据卷、管理员账户和密码；系统中的其他 Java；其他部署；无关的 Nginx 站点 / '
        'the official Electerm Web program, its data and volumes, the administrator account and password; other Java '
        'installations; other deployments; unrelated Nginx sites',
    )
    return settings


def verify_official(args, target):
    """After an uninstall: Electerm Web itself must answer again, without the extension."""
    name = '官方 Electerm Web 服务 / Official Electerm Web service'
    try:
        if target.kind == 'source':
            if not target.unit:
                report.record(
                    'skipped', name, '服务由您手动启动，未检查 / started by you; not checked'
                )
                return
            systemd.check_source_http(
                target.unit,
                systemd.source_probe_config(target.path, target.unit),
                extension=False,
            )
        else:
            answer = results.settled(target, 'not-loaded', 45)
            common.require(
                answer == 'not-loaded', 'Updated service did not pass the local HTTP health check'
            )
        report.record(
            'done',
            name,
            '运行正常，登录只受账户密码保护 / running; sign-in is protected by the account password only',
        )
    except FAILURES as exc:
        report.record('failed', name, messages.explain(exc))


def finish_purge(target, settings, clean):
    """Delete the data only once nothing on the host depends on it any more."""
    if not clean:
        report.record(
            'failed',
            '扩展数据已保留 / Extension data kept',
            '有宿主授权或 Nginx 修改未能撤销；请处理后重新执行完全卸载 / a host permission or Nginx change could '
            'not be withdrawn; resolve it, then run the complete uninstall again',
        )
        return False
    try:
        removal.purge(target, settings)
        return True
    except FAILURES as exc:
        report.record('failed', '扩展数据 / Extension data', messages.explain(exc))
        return False


# A new Docker deployment -------------------------------------------------------------

OFFICIAL_TAG = '6.8.6'


class FreshAccess(access.DockerAccess):
    """The permissions of a deployment that does not exist yet: the Nginx site
    in front of it is found by its port, the rest once it runs."""

    def __init__(self, args, dep, port, origin):
        super().__init__(args, dep)
        self.port, self.origin = port, origin

    def plan(self, plan):
        import docker_cli
        from proxy_repair import docker_job, nginx_route

        docker_cli.plan_update(plan, self.dep, self.args.online_update, fresh=True)
        if not access.wanted_repair(self.args):
            return
        try:
            found = nginx_route.detect_sites(
                {'PUBLIC_ORIGIN': self.origin}, self.port, self.args.domain
            )
            first = found['sites'][0]
            self.found = {
                'domain': first['domain'],
                'domains': [s['domain'] for s in found['sites']],
                'sites': found['sites'],
                'port': self.port,
                'helper': str(docker_job.helper_for(self.dep.compose, self.dep.service)),
                'config': str(first['config']),
                'gateway': None,
                'network': None,
                'source': found['source'],
                'real_ip': first['real_ip'],
                'skipped': found['skipped'],
                'ignored': [place for s in found['sites'] for place in s['ignored']],
                'existing': None,
            }
        except FAILURES as exc:
            self.repair_reason = messages.explain(exc)
            access.unavailable(plan, REPAIR, self.repair_reason)
            return
        docker_cli.describe_grant(plan, self.found, docker_cli.grant_hours(self.args), bound=False)


def valid_origin(origin):
    from urllib.parse import urlsplit

    if not origin:
        return True
    try:
        u = urlsplit(origin)
        return bool(
            u.scheme == 'https'
            and u.hostname
            and not u.path
            and not u.query
            and not u.fragment
            and not u.username
            and not u.password
            and u.port != 443
            and origin == 'https://' + u.netloc
            and not any(c.isspace() or c in '#$' for c in origin)
        )
    except ValueError:
        return False


def run_create(args, tty=None):
    """A new Compose deployment of the official image, with CAPTCHA Plus and the
    chosen components in the same plan. A failure removes everything it made."""
    report.stage('requirements')
    common.require(shutil.which('docker'), 'Install Docker Engine and Compose first.')
    common.run('docker', 'compose', 'version')
    common.require(args.directory, 'Specify a path.')
    target = Path(args.directory).expanduser().absolute()
    common.require(
        not target.exists() and not target.is_symlink(),
        'New deployment directory must not exist; no existing files are overwritten.',
    )
    port = str(args.port or '8082')
    common.require(port.isdecimal() and 1024 <= int(port) <= 65535, 'Port must be 1024–65535.')
    origin = args.origin or ''
    common.require(
        valid_origin(origin), 'Use an exact HTTPS origin without a path or trailing slash.'
    )
    version = preflight.target_version(args)
    config = target / 'compose.yml'
    # A new project must not accidentally reuse a stopped project's named volume.
    project = 'electerm-captcha-' + secrets.token_hex(6)
    service = 'electerm-web'
    args.service, args.project_name, args.compose_file = service, project, str(config)
    plan = consent.Plan('完整安装计划：全新 Docker 部署 / Execution plan: new Docker deployment')
    plan.note(
        'install',
        f'{target}/compose.yml 与私有 .env（随机管理员密码） / {target}/compose.yml and a private .env with a random administrator password',
    )
    plan.note(
        'install',
        f'官方镜像 zxdong262/electerm-web:{OFFICIAL_TAG}，仅监听 http://127.0.0.1:{port} / '
        f'official image, listening only on http://127.0.0.1:{port}'
        + (f' · PUBLIC_ORIGIN {origin}' if origin else ''),
    )
    plan.need(
        'new-docker', {'target': str(target), 'port': port}, 'install', f'CAPTCHA Plus {version}'
    )
    preflight.describe_scope(plan, args, None, OFFICIAL_TAG)
    preflight.describe_tianai(plan, target / 'x', args.tianai)
    command.describe(plan)
    dep = docker_host.Deployment(config, service, project)
    permissions = (
        FreshAccess(args, dep, int(port), origin)
        if os.geteuid() == 0
        else access.UserDockerAccess(args, fresh=True)
    )
    permissions.plan(plan)
    plan.note('restart', '新容器创建并启动一次 / the new container is created and started once')
    plan.note(
        'safety',
        '任一步失败将删除本次创建的目录、容器与数据卷 / any failure removes the directory, containers and volume this run created',
    )
    if not consent.accept(plan, args.yes, tty=tty):
        return False
    report.stage('prepare')
    report.touched()
    try:
        write_new(target, config, project, port, origin)
        args.action = 'install'
        docker_install.docker(args)
    except BaseException as exc:
        gone = remove_new(target, config, project)
        report.record('failed', 'CAPTCHA Plus 核心扩展 / CAPTCHA Plus core extension', version)
        report.fail(
            messages.explain(exc),
            rollback='verified' if gone else 'failed',
            version='新部署已移除 / the new deployment was removed' if gone else None,
        )
        raise
    report.record(
        'done',
        'CAPTCHA Plus 核心扩展 / CAPTCHA Plus core extension',
        version + ' · ' + lang.t('已安装', 'installed'),
    )
    record = command.entry('docker', config, dep.destination, service=service, project=project)
    if consent.planned(command.PLAN_KEY):
        import install

        install.install_command(record, first=True)
    report.stage('authorization')
    permissions.apply()
    report.fact(
        '管理员密码保存在 / Administrator password saved in',
        str(target / '.env') + ' (SERVER_PASS)',
    )
    results.deployment_facts(Target('docker', config, service=service, project=project))
    if not origin:
        report.finish(
            lang.t(
                '需要从其他设备访问时，请先在前面配置受信任的 HTTPS 反向代理。',
                'For access from other devices, put a trusted HTTPS reverse proxy in front first.',
            )
        )
    return True


def write_new(target, config, project, port, origin):
    target.mkdir(parents=True, mode=0o700, exist_ok=False)
    config.write_text(
        'name: ' + project + '\n' + (common.ROOT / 'examples/docker-compose.yml').read_text()
    )
    fd = os.open(target / '.env', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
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


def remove_new(target, config, project):
    """Undo a failed new deployment: everything in it was created by this run.
    True when nothing of it is left."""
    common.require(re.fullmatch(r'electerm-captcha-[a-f0-9]{12}', project), 'Invalid project')
    if config.is_file():
        subprocess.run(
            [
                'docker',
                'compose',
                '-f',
                str(config),
                '-p',
                project,
                'down',
                '--volumes',
                '--remove-orphans',
            ],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    shutil.rmtree(target, ignore_errors=True)
    left = subprocess.run(
        [
            'docker',
            'ps',
            '-a',
            '-q',
            '--filter',
            'label=com.docker.compose.project=' + project,
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    print(
        lang.t(
            '新部署失败，已删除本次创建的目录、容器与数据卷',
            'New deployment failed; the directory, containers and volume it created were removed.',
        ),
        file=sys.stderr,
    )
    return not target.exists() and left.returncode == 0 and not left.stdout.strip()
