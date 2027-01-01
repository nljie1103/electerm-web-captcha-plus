#!/usr/bin/env python3
"""Install without modifying Electerm Web source or replacing its official image.

Every action inspects first, shows one complete plan, asks once, carries it
out, looks at the deployment again and reports what it found
(manager/consent.py, manager/results.py, manager/report.py).
"""

import argparse
import os
import signal
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

# Sibling modules resolve the same way when run as a script or loaded by path.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import EXIT_HEALTH_CHECK, EXIT_INSTALLER_BUSY
from manager import (
    access,
    backups,
    command,
    common,
    components,
    consent,
    deploy,
    docker_install,
    lang,
    login_captcha,
    messages,
    overview,
    preflight,
    progress,
    removal,
    report,
    results,
    source_install,
    status,
)
from manager.target import Target

# Actions beyond installing and removing the extension: host_actions.py.
ACTIONS = (
    'install',
    'upgrade',
    'status',
    'uninstall',
    'restart',
    'create',
    'authorize-update',
    'disable-update',
    'authorize-repair',
    'repair-ip',
    'verify-proxy',
    'revoke-web-repair',
    'revoke-repair',
    'restore-proxy',
    'install-tianai',
    'remove-tianai',
    'backup',
    'restore',
    'clean-backups',
    *login_captcha.ACTIONS,
)


def given(text):
    """The value of an option that names something. An empty one, from a
    variable that is not set, must not be taken for an option left out: that
    one is looked for, starting in the current directory."""
    if not text.strip():
        raise argparse.ArgumentTypeError(
            lang.t(
                '值为空（变量可能没有设置）；未做任何更改',
                'the value is empty (perhaps a variable that is not set); nothing was changed',
            )
        )
    return text


def parser():
    out = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    out.add_argument('mode', choices=['source', 'docker'])
    out.add_argument('action', choices=ACTIONS)
    out.add_argument(
        '--domain',
        type=given,
        help='Exact public hostname for local Nginx IP repair or one-time web authorization',
    )
    out.add_argument(
        '--version', type=given, help='Exact release tag; default: current checkout HEAD'
    )
    out.add_argument(
        '--tianai',
        action='store_true',
        help='Prepare optional Java runtime; existing private runtime is inherited',
    )
    out.add_argument(
        '--online-update',
        action='store_true',
        help='Authorize online updates from the console (nothing else)',
    )
    out.add_argument(
        '--web-repair',
        action='store_true',
        help="Authorize the console's one-click Nginx repair (nothing else); Nginx is not changed",
    )
    out.add_argument(
        '--authorize-online-update',
        action='store_true',
        help='Explicitly authorize exact target service stop/start without a password',
    )
    out.add_argument('--host', type=given)
    out.add_argument('--extension-dir', type=given)
    out.add_argument('--systemd', type=given)
    out.add_argument('--stopped', action='store_true')
    out.add_argument(
        '--keep-backups',
        help='Known-good extension backups kept after a verified install (1-20, default 2)',
    )
    out.add_argument(
        '--auth-configured',
        action='store_true',
        help='Acknowledge host auth configured outside .env',
    )
    out.add_argument('--compose-file', type=given)
    out.add_argument(
        '--container',
        type=given,
        help='Docker: a container started with docker run, by name, instead of a Compose file',
    )
    out.add_argument('--service', type=given)
    out.add_argument('--project-name', type=given)
    out.add_argument(
        '--yes',
        action='store_true',
        help='Accept the displayed execution plan without asking (for administrators scripting the installer)',
    )
    out.add_argument(
        '--grant-hours',
        help='Docker: hours the single-use console repair stays valid (1-168, default 24)',
    )
    out.add_argument(
        '--no-web-repair',
        action='store_true',
        help='Kept for scripts written before v0.14.2; --online-update no longer implies the repair',
    )
    out.add_argument(
        '--purge',
        action='store_true',
        help='uninstall: also delete the extension, its settings, keys, runtime and backups',
    )
    out.add_argument(
        '--backup', type=given, action='append', help='restore, clean-backups: the ID of a backup'
    )
    out.add_argument(
        '--verbose',
        action='store_true',
        help='Show the output of npm, Docker, systemd and Nginx here instead of only in the operation log',
    )
    out.add_argument(
        '--replace',
        action='append',
        choices=sorted(login_captcha.NAMES),
        help='recover-captcha: replace only this CAPTCHA (default: all that need an outside service)',
    )
    out.add_argument(
        '--provider',
        action='append',
        choices=sorted(login_captcha.NAMES),
        help='enable-captcha, disable-captcha: the CAPTCHA; for a temporary change also several',
    )
    out.add_argument(
        '--temporary',
        metavar='MINUTES',
        help='disable-captcha: the service puts them back after so many minutes ({}-{})'.format(
            *login_captcha.MINUTES
        ),
    )
    out.add_argument('--directory', type=given, help='create: the new deployment directory')
    out.add_argument('--port', type=given, help='create: the local port (1024-65535)')
    out.add_argument(
        '--origin', type=given, help='create: the public https:// address, if there is one'
    )
    return out


def handler(args):
    import docker_cli
    import host_actions

    common_actions = {
        'install': run_setup,
        'upgrade': run_setup,
        'uninstall': run_uninstall,
        'restart': host_actions.run_restart,
        'authorize-update': host_actions.run_authorize_update,
        'disable-update': host_actions.run_disable_update,
        'verify-proxy': host_actions.run_verify_proxy,
        'install-tianai': host_actions.run_install_tianai,
        'remove-tianai': host_actions.run_remove_tianai,
        'backup': host_actions.run_backup,
        'restore': host_actions.run_restore,
        'clean-backups': host_actions.run_clean_backups,
        **dict.fromkeys(login_captcha.ACTIONS, login_captcha.run),
    }
    if args.action == 'restore-proxy':
        args.action = 'revoke-repair'
    if args.mode == 'docker':
        return {
            **common_actions,
            'create': host_actions.run_create,
            'repair-ip': docker_cli.run_repair,
            'authorize-repair': docker_cli.run_authorize,
            'revoke-web-repair': docker_cli.run_revoke_console,
            'revoke-repair': docker_cli.run_revoke,
        }[args.action]
    common.require(args.action != 'create', 'A new deployment is created with Docker')
    return {
        **common_actions,
        'repair-ip': host_actions.run_repair_ip,
        'authorize-repair': host_actions.run_authorize_repair,
        'revoke-web-repair': host_actions.run_revoke_console,
        'revoke-repair': host_actions.run_revoke_repair,
    }[args.action]


def interrupted(_signal, _frame):
    """The first Ctrl+C stops the run and rolls it back; further ones, also for
    the programs the rollback starts, are ignored until that is done."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    with progress.lasting_run():
        return carry_out(parser().parse_args())


def carry_out(args):
    consent.reset()
    report.reset()
    if args.purge:
        import host_actions

        host_actions.leave_installed_copy()
    if args.verbose:
        os.environ['CAPTCHA_PLUS_VERBOSE'] = '1'
    if args.action != 'status' and interactive():
        # A menu of this release appends to the log it names; for one of an
        # earlier release this run keeps a log of its own.
        shared = os.environ.get('CAPTCHA_PLUS_LOG_APPEND') == '1'
        progress.start(
            command.STATE / 'logs',
            args.action,
            verbose=os.environ.get('CAPTCHA_PLUS_VERBOSE') == '1',
            append_to=os.environ.get('CAPTCHA_PLUS_LOG') if shared else None,
            asks=not args.yes,
        )
    before = signal.signal(signal.SIGINT, interrupted)
    try:
        if args.action == 'status':
            (source_install.source if args.mode == 'source' else docker_install.docker)(args)
            if args.mode == 'docker':
                docker_status(args)
            return 0
        # Cancelled or refused: 1. An optional capability that failed after
        # the extension itself succeeded is reported but does not fail the run.
        ok = handler(args)(args)
        if ok is False:
            report.cancel()
        progress.end()
        finish()
        if ok is False and not (report.was_touched() or report.recorded()):
            progress.discard()
        return 1 if ok is False else 0
    except components.Impossible as exc:
        # Refused before anything was changed; nothing to roll back or to look up.
        progress.end()
        report.refuse(messages.explain(exc))
        finish()
        progress.discard()
        return 1
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        progress.end(ok=False)
        report.output(failed_output(exc))
        if report.status() != 'failed':
            report.fail(
                messages.explain(exc),
                rollback='failed' if report.was_touched() else 'not-applicable',
            )
        finish()
        if os.environ.get('CAPTCHA_PLUS_DEBUG') == '1':
            import traceback

            traceback.print_exc()
        if not interactive():
            # The update worker's log; an administrator has read the result.
            print(
                lang.t('安装管理器：', 'Installation manager: ') + messages.explain(exc),
                file=sys.stderr,
            )
        code = getattr(exc, 'code', None)
        return (
            EXIT_INSTALLER_BUSY
            if code == 'installer-busy'
            else EXIT_HEALTH_CHECK
            if code == 'health-check-failed'
            else 1
        )
    except KeyboardInterrupt as exc:
        # Every changing step has put back what it changed on the way here.
        progress.end(ok=False)
        if report.status() != 'failed':
            if report.was_touched() or report.recorded():
                report.fail(
                    messages.explain(exc),
                    rollback='failed' if report.was_touched() else 'not-applicable',
                )
            else:
                report.cancel()
                # Below the line the question stands on.
                print('\n' + lang.pick(consent.CANCELLED), flush=True)
        finish()
        if report.status() == 'cancelled':
            progress.discard()
        return EXIT_INTERRUPTED
    finally:
        signal.signal(signal.SIGINT, before)
        # An accepted plan belongs to this run only.
        consent.reset()
        progress.stop()


def failed_output(exc):
    """The last lines of the program whose failure ended the run, if one's did."""
    while exc is not None:
        if isinstance(exc, subprocess.CalledProcessError):
            return progress.last_output()
        exc = exc.__cause__ or exc.__context__
    return ()


def finish():
    """One result: for the administrator, and for the menu that started the run."""
    log = progress.path() or os.environ.get('CAPTCHA_PLUS_LOG')
    # Nothing was done: no time to tell, and the log is not kept (carry_out).
    if report.status() not in ('cancelled', 'refused'):
        report.fact('总用时 / Total time', progress.total())
        report.fact('操作日志 / Operation log', log)
    text = report.render()
    print(text, end='', flush=True)
    if not os.environ.get('CAPTCHA_PLUS_LOG'):
        # A menu logs what is shown itself.
        progress.write(text)
    path = os.environ.get('CAPTCHA_PLUS_RESULT')
    if path:
        try:
            report.write(path)
        except OSError as exc:
            print('Result file:', exc, file=sys.stderr)


UNATTENDED = 'CAPTCHA_PLUS_NONINTERACTIVE'
EXIT_INTERRUPTED = 130


def docker_root(args):
    """A Docker deployment administered as root: host components run as the root host agent."""
    return args.mode == 'docker' and os.geteuid() == 0


def docker_status(args):
    if os.geteuid() != 0:
        print(
            lang.t(
                '宿主组件：请以 root 运行 status 查看',
                'Host components: run status as root to inspect them',
            )
        )
        return
    import docker_cli
    from manager import docker_host

    dep, _ = docker_host.deployment(args)
    docker_cli.print_status(dep)


def accept(args, plan, word=None):
    """The run's single confirmation; unattended runs (the update worker) change only what needs no consent."""
    if os.environ.get(UNATTENDED) == '1':
        print(plan.render(), end='')
        consent.unattended()
        return True
    return consent.accept(plan, args.yes, word=word)


def interactive():
    """An administrator's run; the update worker leaves the command as it is."""
    return os.environ.get(UNATTENDED) != '1'


def install_command(record, first=False):
    """Record the deployment and write the electerm-captcha launcher (never
    fatal). first: a new installation, whose administrator is told about it."""
    label = '管理命令 / management command ' + command.NAME
    new = first or not command.launcher_path().exists()
    try:
        path, reason = command.register(record)
    except OSError as exc:
        report.record('failed', label, str(exc))
        return
    if path is None:
        report.record('skipped', label, reason)
        return
    report.record('done', label, str(path))
    if not new and command.on_path():
        # The facts below the result name the command.
        return
    current = lang.current()
    if first:
        zh = 'Electerm Web CAPTCHA Plus 安装成功。'
        en = 'Electerm Web CAPTCHA Plus installed successfully.'
        # Only below a result that says the same.
        report.finish(zh if current == 'zh' else en, only='success')
    zh = '随时打开管理菜单：electerm-captcha\n查看可用命令：electerm-captcha help'
    en = (
        'Open the management menu at any time: electerm-captcha\n'
        'For available commands: electerm-captcha help'
    )
    if not command.on_path():
        zh += f'\n（{path.parent} 不在 PATH 中，请使用完整路径 {path}）'
        en += f'\n({path.parent} is not on PATH; use the full path {path})'
    report.finish(zh if current == 'zh' else en if current == 'en' else en + '\n\n' + zh)


def uninstall_command(record):
    """Drop the deployment's record; the launcher goes with the last one."""
    try:
        state = command.unregister(record)
    except OSError as exc:
        report.record('failed', '管理命令 / management command ' + command.NAME, str(exc))
        return
    if state == 'removed':
        report.record('done', '管理命令已移除 / management command removed', command.NAME)
    elif state == 'kept':
        report.record(
            'kept',
            '管理命令 / management command ' + command.NAME,
            '仍有其他部署在使用 / other installations still use it',
        )


CORE = 'CAPTCHA Plus 核心扩展 / CAPTCHA Plus core extension'


def plan_title(args, installed):
    if not installed:
        zh, en = '完整安装计划', 'Execution plan'
    elif preflight.downgrade(args, installed):
        zh, en = '回滚计划', 'Execution plan (rollback)'
    else:
        zh, en = '升级计划', 'Execution plan'
    kind = '源码部署' if args.mode == 'source' else 'Docker 部署'
    return lang.t(f'{zh}：{kind}', f'{en}: {args.mode} {args.action}')


def plan_backup(plan, target, installed, given=None):
    """The automatic backup every upgrade, rollback and reinstall starts with.
    Returns its reason, or None when none can be made (stated in the plan).
    given: --keep-backups, for this run only; otherwise the stored setting."""
    if not installed:
        plan.note(
            'safety',
            '安装失败时移除本次写入的内容与授权，恢复安装前的状态 / '
            'if the installation fails, everything it wrote and granted is removed again',
        )
        return None
    problem = backups.unavailable(target)
    stored = backups.retention(target)
    keep = given or stored
    once_zh = once_en = ''
    if given and given != stored:
        once_zh = f'（--keep-backups 仅对本次有效，已保存的设置仍为 {stored}）'
        once_en = f' (--keep-backups counts for this run only; the stored setting stays {stored})'
    if problem:
        plan.note(
            'caution',
            '无法备份安全设置（' + messages.text(problem) + '）；仅保留扩展文件 / '
            'the security settings cannot be backed up ('
            + problem
            + '); only the extension files are kept',
        )
    else:
        plan.note(
            'safety',
            f'先创建自动备份：安全数据库及其密钥、扩展文件；保留最近 {keep} 个自动备份{once_zh}，手动备份不受影响 / '
            f'an automatic backup is made first: security database with its key, extension files; the newest {keep} '
            f'automatic backups are kept{once_en}, manual ones are never affected',
        )
    return None if problem else 'before-upgrade'


def make_backup(target, reason):
    if not reason:
        return None
    report.stage('backup')
    try:
        return backups.create(target, reason, copy_extension=False)
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        if interactive():
            raise
        # The update worker made its own copy of the settings before this run.
        print('Backup:', exc, file=sys.stderr)
        return None


def settle_backup(target, made, args):
    """After a successful switch the replaced directory completes the backup."""
    retired = getattr(args, 'retired', None)
    try:
        if made and retired:
            backups.retire(target, made['id'], retired)
            report.record('done', '自动备份 / Automatic backup', made['id'])
        elif made:
            backups.discard(target, made['id'])
        if getattr(args, 'healthy', False):
            backups.prune(target, getattr(args, 'keep_backups', None))
    except (common.InstallError, OSError, ValueError) as exc:
        report.record('failed', '自动备份 / Automatic backup', messages.explain(exc))


def run_setup(args):
    """install/upgrade: inspect, plan everything, confirm once, apply, verify, report."""
    report.stage('requirements')
    common.require(
        args.mode == 'source' or not args.container or os.geteuid() == 0,
        'Manage a standalone container as root',
    )
    plan = consent.Plan('')
    if args.mode == 'source':
        host, destination, installed = preflight.source(args, plan)
        args.host = str(host)
        record = command.entry('source', host, destination, unit=args.systemd)
    else:
        host = None
        compose, service, installed = preflight.docker(args, plan)
        record = command.entry(
            'docker',
            compose,
            compose.parent / ('.captcha-plus-' + service) / 'extension',
            service=service,
            project=args.project_name,
        )
    target = Target.of(args)
    if interactive():
        components.refuse_impossible(
            args, installed, preflight.target_version(args), target.destination
        )
    plan.title = plan_title(args, installed)
    if interactive():
        overview.describe(plan, target)
    if installed:
        login_captcha.keep_enforced(
            plan, preflight.target_version(args), lambda: login_captcha.temporary(target, installed)
        )
    # One number for the plan, the retired extension copies and the pruning.
    given = args.keep_backups and deploy.keep_backups(args.keep_backups)
    reason = plan_backup(plan, target, installed, given)
    if reason and preflight.downgrade(args, installed):
        reason = 'before-rollback'
    args.keep_backups = given or (backups.retention(target) if installed else None)
    if interactive():
        command.describe(plan)
    permissions = access.of(args, host)
    permissions.plan(plan)
    before = results.snapshot(target) if interactive() else None
    if not accept(args, plan):
        return False
    return apply_setup(args, target, installed, record, permissions, reason, before)


def apply_setup(args, target, installed, record, permissions, reason, before):
    made = None
    with results.watched(target, before, unattended=not interactive()):
        made = make_backup(target, reason)
        report.stage('authorization')
        permissions.before()
        try:
            (source_install.source if args.mode == 'source' else docker_install.docker)(args)
        except BaseException:
            permissions.undo()
            if made:
                backups.discard(target, made['id'])
            report.record('failed', CORE, preflight.target_version(args))
            raise
    version = preflight.target_version(args)
    zh, en = (
        ('已安装', 'installed')
        if not installed
        else ('已重新安装', 'reinstalled')
        if 'v' + installed == version
        else (f'已从 v{installed} 回滚', f'rolled back from v{installed}')
        if preflight.downgrade(args, installed)
        else (f'已从 v{installed} 升级', f'upgraded from v{installed}')
    )
    report.record('done', CORE, version + ' · ' + lang.t(zh, en))
    settle_backup(target, made, args)
    if consent.planned(command.PLAN_KEY):
        install_command(record, first=not installed)
    report.stage('authorization')
    permissions.apply()
    if interactive():
        results.deployment_facts(target)
    return True


def run_uninstall(args):
    """Standard (keeps the extension's data) or, with --purge, complete."""
    import host_actions
    from provision_updater import disable
    from proxy_repair import web_job

    report.stage('requirements')
    plan = consent.Plan(
        '执行计划：完全卸载 / Execution plan: complete uninstall'
        if args.purge
        else '执行计划：标准卸载 / Execution plan: uninstall'
    )
    if args.mode == 'source':
        host, destination, _ = preflight.source(args, plan)
        record = command.entry('source', host, destination, unit=args.systemd)
    else:
        compose, service, _ = preflight.docker(args, plan)
        record = command.entry(
            'docker',
            compose,
            compose.parent / ('.captcha-plus-' + service) / 'extension',
            service=service,
        )
    target = Target.of(args)
    overview.describe(plan, target)
    # Only what is there is announced and reported; removing it is attempted
    # in any case, in case it could not be read.
    now = status.permissions(target)
    unknown = 'unknown' in (now['update'], now['repair'])
    had_service = unknown or now['host_service'] != 'absent'
    had_update = unknown or now['update'] == 'authorized'
    had_repair = unknown or now['helper'] != 'not-installed'
    if had_service:
        plan.note(
            'remove',
            '宿主代理（持久化保护，先停止）与它的授权 / the host agent (persistence guard, stopped first) and its permissions'
            if docker_root(args)
            else '宿主任务服务、它的授权与服务启停权限 / the host task service, its permissions and the stop/start permission',
        )
    if had_repair:
        plan.note(
            'remove',
            'Nginx 修复：恢复 Nginx 站点，删除修复器、免密规则与代理信任 / '
            'the Nginx repair: the Nginx sites are restored; helper, passwordless rule and proxy trust are removed',
        )
    registered = target.registered()
    if command.registered(record):
        plan.need(
            command.REMOVE_KEY,
            {'path': record['path']},
            'remove',
            '此部署的管理命令记录（最后一个部署卸载时移除 electerm-captcha） / '
            "this deployment's management command record (electerm-captcha goes with the last one)",
        )
    settings = host_actions.plan_purge(plan, target, args.purge)
    # A complete uninstallation deletes the settings with everything in them.
    keeps = registered and not args.purge
    ending = login_captcha.before_uninstall(target) if keeps else None
    login_captcha.plan_uninstall(plan, ending)
    removal.describe_leftovers(plan, record, args.purge)
    before = results.snapshot(target)
    if not accept(args, plan, word='PURGE' if args.purge else 'UNINSTALL'):
        return False
    dep, guarded = None, False
    ended = login_captcha.ended_for_uninstall(target, ending) if keeps else nullcontext()
    with results.watched(target, before), ended:
        if docker_root(args):
            import docker_cli
            import provision_updater
            from manager import docker_host

            dep, _ = docker_host.deployment(args)
            # The persistence guard would register CAPTCHA Plus again.
            guarded = provision_updater.disable_docker_agent(dep)
        if registered:
            try:
                (source_install.source if args.mode == 'source' else docker_install.docker)(args)
            except BaseException:
                if dep is not None and guarded:
                    provision_updater.provision_docker_agent(dep)
                raise
        report.record(
            'done',
            'CAPTCHA Plus 已注销 / CAPTCHA Plus unregistered',
            '' if registered else '此前已注销 / it was not registered',
        )
    clean = True
    if dep is not None:
        if guarded:
            report.record('done', '宿主代理已移除 / Host agent removed')
        for outcome, label, detail in docker_cli.remove_components(dep):
            clean = clean and outcome != 'failed'
            if had_repair or outcome == 'failed':
                report.record(outcome, label, detail)
    try:
        disable(args)
        if had_update:
            report.record('done', '在线更新授权已移除 / Online update permission removed')
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        clean = False
        report.record(
            'failed',
            '在线更新 / Online update',
            lang.t(
                '未能停用宿主任务服务，请检查宿主：',
                'could not disable the worker; check the host service: ',
            )
            + messages.explain(exc),
        )
    if args.mode == 'source':
        try:
            web_job.revoke(args)
            if had_repair:
                report.record(
                    'done',
                    'Nginx 站点已恢复，修复器、代理信任与授权已移除 / '
                    'Nginx sites restored; helper, proxy trust and permission removed',
                )
        except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
            clean = False
            report.record(
                'failed',
                'Nginx 修复 / Nginx repair',
                lang.t(
                    '没有完全撤销，请处理后重试：',
                    'not fully revoked; rerun "install.sh source revoke-repair": ',
                )
                + messages.explain(exc),
            )
    # Empty once the last repair is gone, whichever way it was uninstalled.
    if now['helper'] != 'not-installed' or args.purge:
        try:
            removal.remove_helper_root()
        except (common.InstallError, OSError, subprocess.SubprocessError) as exc:
            progress.write(f'{messages.text(exc)}\n')
    host_actions.verify_official(args, target)
    purged = host_actions.finish_purge(target, settings, clean) if args.purge else True
    if consent.planned(command.REMOVE_KEY) and purged:
        uninstall_command(record)
    if args.purge and purged:
        removal.delete_leftovers(record)
    if not args.purge:
        report.record(
            'kept',
            '扩展数据 / Extension data',
            '安全设置及密钥、Java 运行时与备份；重新安装后可继续使用 / '
            'security settings with their key, Java runtime and backups; a new installation uses them again',
        )
        places = [target.destination, settings, backups.store(target)]
        report.record(
            'kept', '保留位置 / Kept in', ', '.join(str(p) for p in places if p and is_there(p))
        )
    return True


def is_there(directory):
    """Also where this user may not look, as in a volume of Docker's."""
    try:
        return Path(directory).is_dir()
    except PermissionError:
        return True


if __name__ == '__main__':
    sys.exit(main())
