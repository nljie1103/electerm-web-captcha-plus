#!/usr/bin/env python3
"""Install without modifying Electerm Web source or replacing its official image."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

# Sibling modules resolve the same way when run as a script or loaded by path.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import EXIT_HEALTH_CHECK, EXIT_INSTALLER_BUSY
from manager import (
    command,
    common,
    consent,
    docker_install,
    host_env,
    lang,
    preflight,
    report,
    source_install,
    systemd,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['source', 'docker'])
    parser.add_argument(
        'action',
        choices=[
            'install',
            'upgrade',
            'status',
            'uninstall',
            'repair-ip',
            'authorize-repair',
            'revoke-repair',
            'disable-update',
        ],
    )
    parser.add_argument(
        '--domain',
        help='Exact public hostname for local Nginx IP repair or one-time web authorization',
    )
    parser.add_argument('--version', help='Exact release tag; default: current checkout HEAD')
    parser.add_argument(
        '--tianai',
        action='store_true',
        help='Prepare optional Java runtime; existing private runtime is inherited',
    )
    parser.add_argument(
        '--online-update', action='store_true', help='Configure the persistent host updater'
    )
    parser.add_argument(
        '--authorize-online-update',
        action='store_true',
        help='Explicitly authorize exact target service stop/start without a password',
    )
    parser.add_argument('--host')
    parser.add_argument('--extension-dir')
    parser.add_argument('--systemd')
    parser.add_argument('--stopped', action='store_true')
    parser.add_argument(
        '--keep-backups',
        help='Known-good extension backups kept after a verified install (1-20, default 2)',
    )
    parser.add_argument(
        '--auth-configured',
        action='store_true',
        help='Acknowledge host auth configured outside .env',
    )
    parser.add_argument('--compose-file')
    parser.add_argument('--service')
    parser.add_argument('--project-name')
    parser.add_argument(
        '--yes',
        action='store_true',
        help='Accept the displayed execution plan without asking (for administrators scripting the installer)',
    )
    parser.add_argument(
        '--grant-hours',
        help='Docker authorize-repair: hours the single-use console repair stays valid (1-168, default 24)',
    )
    parser.add_argument(
        '--no-web-repair',
        action='store_true',
        help='Leave web proxy IP repair out of an install or upgrade plan',
    )
    args = parser.parse_args()
    consent.reset()
    report.reset()
    try:
        if args.action == 'status':
            (source_install.source if args.mode == 'source' else docker_install.docker)(args)
            if args.mode == 'docker':
                docker_status(args)
            return 0
        if args.mode == 'docker' and args.action in (
            'repair-ip',
            'authorize-repair',
            'revoke-repair',
        ):
            import docker_cli

            run = {
                'authorize-repair': docker_cli.run_authorize,
                'repair-ip': docker_cli.run_repair,
                'revoke-repair': docker_cli.run_revoke,
            }[args.action]
            result = run(args)
            print(report.render(), end='')
            return 1 if result is False else 0
        run = {
            'disable-update': run_disable_update,
            'install': run_setup,
            'upgrade': run_setup,
            'uninstall': run_uninstall,
            'authorize-repair': run_authorize_repair,
            'repair-ip': run_repair_ip,
            'revoke-repair': run_revoke_repair,
        }[args.action]
        # Cancelled or refused: 1. An optional capability that failed after
        # the extension itself succeeded is reported but does not fail the run.
        result = run(args)
        print(report.render(), end='')
        return 1 if result is False else 0
    except (common.InstallError, OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(report.render(), end='')
        if os.environ.get('CAPTCHA_PLUS_DEBUG') == '1':
            import traceback

            traceback.print_exc()
        print('Installation manager:', str(exc), file=sys.stderr)
        code = getattr(exc, 'code', None)
        return (
            EXIT_INSTALLER_BUSY
            if code == 'installer-busy'
            else EXIT_HEALTH_CHECK
            if code == 'health-check-failed'
            else 1
        )
    finally:
        # An accepted plan belongs to this run only.
        consent.reset()


UNATTENDED = 'CAPTCHA_PLUS_NONINTERACTIVE'


def docker_root(args):
    """A Docker deployment administered as root: host components run as the root host agent."""
    return args.mode == 'docker' and os.geteuid() == 0


def docker_status(args):
    if os.geteuid() != 0:
        print('Host components / 宿主组件: run status as root to inspect them')
        return
    import docker_cli
    from manager import docker_host

    dep, _ = docker_host.deployment(args)
    docker_cli.print_status(dep)


def accept(args, plan):
    """The run's single confirmation; unattended runs (the update worker) change only what needs no consent."""
    if os.environ.get(UNATTENDED) == '1':
        print(plan.render(), end='')
        consent.unattended()
        return True
    return consent.accept(plan, args.yes)


def interactive():
    """An administrator's run; the update worker leaves the command as it is."""
    return os.environ.get(UNATTENDED) != '1'


def install_command(record):
    """Record the deployment and write the electerm-captcha launcher (never fatal)."""
    label = '管理命令 / management command ' + command.NAME
    try:
        path, reason = command.register(record)
    except OSError as exc:
        report.record('failed', label, str(exc))
        return
    if path is None:
        report.record('skipped', label, reason)
        return
    report.record('done', label, str(path))
    zh = (
        'Electerm Web CAPTCHA Plus 安装成功。\n'
        '随时打开管理菜单：electerm-captcha\n'
        '查看可用命令：electerm-captcha help'
    )
    en = (
        'Electerm Web CAPTCHA Plus installed successfully.\n'
        'Open the management menu at any time: electerm-captcha\n'
        'For available commands: electerm-captcha help'
    )
    if not command.on_path():
        zh += f'\n（{path.parent} 不在 PATH 中，请使用完整路径 {path}）'
        en += f'\n({path.parent} is not on PATH; use the full path {path})'
    current = lang.current()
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
            'other installations still use it',
        )


def repair_settings(updater):
    settings = updater and updater.get('settings')
    return settings if settings and settings.is_dir() else None


def run_setup(args):
    """install/upgrade: inspect, plan everything, confirm once, apply, verify, report."""
    from provision_updater import assess as assess_updater
    from provision_updater import install_rule, provision, remove_rule
    from proxy_repair import terminal_setup

    title = '安装计划 / Execution plan: ' + args.mode + ' ' + args.action
    plan = consent.Plan(title)
    if args.mode == 'source':
        host, destination, installed = preflight.source(args, plan)
        record = command.entry('source', host, destination, unit=args.systemd)
    else:
        compose, service, installed = preflight.docker(args, plan)
        record = command.entry(
            'docker',
            compose,
            compose.parent / ('.captcha-plus-' + service) / 'extension',
            service=service,
            project=args.project_name,
        )
    if interactive():
        command.describe(plan)
    dep = None
    if docker_root(args):
        import docker_cli
        from manager import docker_host

        dep, _ = docker_host.deployment(args)
        docker_cli.require_agent_release(dep, preflight.target_version(args))
        docker_cli.plan_update(plan, dep, args.online_update)
        updater = None
    else:
        updater = assess_updater(args, plan) if args.online_update else None
    repair = None
    if updater and args.mode == 'source' and args.systemd and not args.no_web_repair:
        repair = terminal_setup.assess(
            args, repair_settings(updater), args.domain, choose=terminal_setup.terminal_chooser
        )
        terminal_setup.describe(repair, plan)
    if not accept(args, plan):
        return False
    # A new stop/start rule goes in before the extension's own restart, which
    # then runs with fresh, passwordless sudo and so proves the rule: one
    # restart instead of a separate verification restart.
    granted = None
    if updater and updater['state'] == 'missing' and consent.planned('updater-grant'):
        consent.approved(
            'updater-grant',
            {'unit': updater['ctl'].unit, 'user': updater['user']},
            lambda plan: None,
        )
        install_rule(updater['ctl'], updater['user'])
        granted = (updater['user'], updater['ctl'].unit)
    try:
        (source_install.source if args.mode == 'source' else docker_install.docker)(args)
    except BaseException:
        if granted:
            remove_rule(*granted)
            report.record(
                'skipped',
                'sudo stop/start 授权 / stop/start permission',
                'removed again because the installation failed',
            )
        report.record('failed', 'CAPTCHA Plus ' + preflight.target_version(args))
        raise
    report.record(
        'done',
        'CAPTCHA Plus '
        + preflight.target_version(args)
        + (
            ''
            if not installed
            else ' (reinstalled)'
            if 'v' + installed == preflight.target_version(args)
            else ' (upgraded from v' + installed + ')'
        ),
    )
    if consent.planned(command.PLAN_KEY):
        install_command(record)
    if dep is not None:
        return docker_components(args, dep)
    if not updater:
        return True
    try:
        settings = provision(args)
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        if granted:
            remove_rule(*granted)
        print('Online update: not enabled; ' + str(exc), file=sys.stderr)
        print(
            'Extension installation succeeded. Terminal upgrades remain available.', file=sys.stderr
        )
        report.record('failed', '在线更新 / Online update', str(exc))
        return True
    report.record('done', '在线更新 / Online update')
    if repair is None:
        return True
    try:
        ok = terminal_setup.configure(
            args,
            settings,
            repair.get('domain') if repair['kind'] in terminal_setup.CHANGING else args.domain,
        )
    except consent.PlanChanged:
        raise
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        print('Web proxy repair: not authorized; ' + str(exc), file=sys.stderr)
        report.record('failed', '后台一键 IP 修复 / Web IP repair', str(exc))
        return True
    if ok:
        report.record('done', '后台一键 IP 修复 / Web IP repair', repair.get('domain') or '')
    else:
        report.record(
            'kept' if repair['kind'] == 'kept' else 'skipped',
            '后台一键 IP 修复 / Web IP repair',
            repair.get('reason', 'not authorized'),
        )
    return True


def docker_components(args, dep):
    """After a successful Docker install or upgrade as root: the host agent, which
    always guards the registration and updates only when enabled."""
    import docker_cli

    try:
        docker_cli.refresh_agent(dep)
        report.record('done', '持久化保护（宿主代理） / persistence guard (host agent)')
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        print('Host agent: ' + str(exc), file=sys.stderr)
        print(
            'CAPTCHA Plus is installed and registered in the Compose file; the guard that restores '
            'it after a panel rewrite is not running. Rerun the installer to start it.',
            file=sys.stderr,
        )
        report.record('failed', '持久化保护（宿主代理） / persistence guard (host agent)', str(exc))
        return True
    if not args.online_update:
        return True
    try:
        docker_cli.enable_update(args, dep)
        report.record('done', '在线更新 / Online update')
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        print('Online update: ' + str(exc), file=sys.stderr)
        report.record('failed', '在线更新 / Online update', str(exc))
    return True


def run_uninstall(args):
    from provision_updater import disable
    from proxy_repair import web_job

    plan = consent.Plan('卸载计划 / Execution plan: ' + args.mode + ' uninstall')
    if args.mode == 'source':
        host, destination, installed = preflight.source(args, plan)
        record = command.entry('source', host, destination, unit=args.systemd)
        plan.note(
            'remove',
            '在线更新服务与其 sudo 授权（如有） / the online update worker and its sudo rule, if any',
        )
        if args.systemd:
            plan.note(
                'remove',
                '后台一键 IP 修复（如有）：恢复 Nginx 站点，删除修复器、授权与 .env 中的代理信任 / '
                'web IP repair, if any: the Nginx site is restored; helper, rules and the .env proxy trust are removed',
            )
    else:
        compose, service, _ = preflight.docker(args, plan)
        record = command.entry(
            'docker',
            compose,
            compose.parent / ('.captcha-plus-' + service) / 'extension',
            service=service,
        )
        plan.note('remove', '在线更新服务（如有） / the online update worker, if any')
        if docker_root(args):
            plan.note(
                'remove',
                '宿主代理（持久化保护，先停止）与代理修复（如有）：恢复 Nginx 站点，删除修复器与代理信任 / '
                'the host agent (persistence guard, stopped first) and proxy repair, if any: the Nginx site '
                'is restored; helper and proxy trust removed',
            )
    if command.registered(record):
        plan.need(
            command.REMOVE_KEY,
            {'path': record['path']},
            'remove',
            '此部署的管理命令记录（最后一个部署卸载时移除 electerm-captcha） / '
            "this deployment's management command record (electerm-captcha goes with the last one)",
        )
    if not accept(args, plan):
        return False
    dep = None
    if docker_root(args):
        import docker_cli
        import provision_updater
        from manager import docker_host

        dep, _ = docker_host.deployment(args)
        # The persistence guard would register CAPTCHA Plus again.
        guarded = provision_updater.disable_docker_agent(dep)
    try:
        (source_install.source if args.mode == 'source' else docker_install.docker)(args)
    except BaseException:
        if dep is not None and guarded:
            provision_updater.provision_docker_agent(dep)
        raise
    report.record('done', 'CAPTCHA Plus 已注销 / unregistered')
    if consent.planned(command.REMOVE_KEY):
        uninstall_command(record)
    if dep is not None:
        if guarded:
            report.record('done', '宿主代理已移除 / host agent removed')
        for status, label, detail in docker_cli.remove_components(dep):
            report.record(status, label, detail)
    try:
        disable(args)
        report.record('done', '在线更新已移除 / online update removed')
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        report.record(
            'failed',
            '在线更新 / Online update',
            'could not disable the worker; check the host service: ' + str(exc),
        )
    if args.mode == 'source':
        try:
            web_job.revoke(args)
            report.record('done', '后台一键 IP 修复已撤销 / web IP repair revoked')
        except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
            report.record(
                'failed',
                '后台一键 IP 修复 / Web IP repair',
                'not fully revoked; rerun "install.sh source revoke-repair": ' + str(exc),
            )
    return True


def run_disable_update(args):
    """Remove the online update capability only; proxy repair is left as it is."""
    from provision_updater import disable

    plan = consent.Plan('停用在线更新 / Execution plan: disable online update')
    if docker_root(args):
        import docker_cli
        from manager import docker_host

        dep, _ = docker_host.deployment(args)
        caps = docker_host.capabilities(dep.home)
        docker_cli.describe_deployment(plan, dep)
        if caps['update']:
            plan.need(
                'disable-update',
                {'home': str(dep.home)},
                'remove',
                "宿主代理的“更新”能力（修复授权保持不变） / the host agent's update capability (repair is unchanged)",
            )
        else:
            plan.note('detected', '在线更新未启用 / online update is not enabled')
        if not accept(args, plan):
            return False
        if consent.planned('disable-update'):
            docker_cli.disable_update(dep)
        report.record('done', '在线更新已停用 / online update disabled')
        return True
    plan.note(
        'remove',
        '在线更新服务与其 sudo 授权（如有） / the online update worker and its sudo rule, if any',
    )
    if not accept(args, plan):
        return False
    disable(args)
    report.record('done', '在线更新已停用 / online update disabled')
    return True


def standalone_target(args):
    """Host and service for a standalone repair command (detected when unambiguous)."""
    host = host_env.detect_host(args.host)
    args.host = str(host)
    args.stopped = False
    args.systemd = preflight.source_unit(args, host)
    common.require(args.systemd, 'Web proxy repair needs the systemd service of the host')
    return host


def run_authorize_repair(args):
    from provision_updater import assess as assess_updater
    from provision_updater import provision
    from proxy_repair import terminal_setup

    host = standalone_target(args)
    destination = preflight.destination_for(args, host)
    installed = preflight.installed_version(destination)
    common.require(
        installed and tuple(map(int, installed.split('.'))) >= (0, 6, 6),
        'Upgrade the installed extension to v0.6.6 or later first',
    )
    plan = consent.Plan('授权计划 / Execution plan: authorize web IP repair')
    plan.note(
        'detected', f'源码部署 / Source deployment: {host} · systemd {args.systemd} · v{installed}'
    )
    updater = assess_updater(args, plan)
    common.require(updater, 'Online update is required for web repair on this host')
    repair = terminal_setup.assess(
        args, repair_settings(updater), args.domain, choose=terminal_setup.terminal_chooser
    )
    terminal_setup.describe(repair, plan)
    if not accept(args, plan):
        return False
    settings = provision(args)
    report.record('done', '在线更新 / Online update')
    ok = terminal_setup.configure(
        args,
        settings,
        repair.get('domain') if repair['kind'] in terminal_setup.CHANGING else args.domain,
    )
    report.record(
        'done' if ok else 'skipped',
        '后台一键 IP 修复 / Web IP repair',
        repair.get('domain') if ok else repair.get('reason', 'not authorized'),
    )
    return ok


def run_repair_ip(args):
    from proxy_repair import terminal_setup

    host = standalone_target(args)
    settings = terminal_setup.private_settings_dir(host)
    plan = consent.Plan('IP 修复计划 / Execution plan: repair IP from the terminal')
    plan.note('detected', f'源码部署 / Source deployment: {host} · systemd {args.systemd}')
    found = terminal_setup.assess(
        args, settings, args.domain, web=False, choose=terminal_setup.terminal_chooser
    )
    terminal_setup.describe(found, plan)
    run = {'helper': str(found['helper']), 'domain': found.get('domain')}
    plan.need(
        'repair-run',
        run,
        'restart',
        f'为 {found.get("domain")} 应用 Nginx 修改、更新 .env 并停启 {args.systemd}，再验证 HTTPS 链路；任一步失败即回滚 / '
        f'apply the Nginx change for {found.get("domain")}, update .env, restart {args.systemd} and verify the '
        'HTTPS route; any failure rolls everything back',
    )
    if not accept(args, plan):
        return False
    common.require(consent.approved('repair-run', run, lambda plan: None), 'Repair not approved')
    terminal_setup.terminal_repair(args, found.get('domain'))
    report.record('done', 'IP 修复 / IP repair', found.get('domain') or '')
    return True


def run_revoke_repair(args):
    from proxy_repair import root_helper, web_job

    host = standalone_target(args)
    helper = root_helper.helper_for(host, args.systemd)
    plan = consent.Plan('撤销计划 / Execution plan: revoke web IP repair')
    plan.note('detected', f'源码部署 / Source deployment: {host} · systemd {args.systemd}')
    if helper.parent.exists() or helper.parent.is_symlink():
        plan.need(
            'revoke',
            {'helper': str(helper)},
            'remove',
            '恢复 Nginx 站点，删除修复器、免密规则与 .env 中的代理信任 / '
            'restore the Nginx site; remove the helper, its passwordless rule and the .env proxy trust',
        )
        plan.note(
            'restart',
            f'{args.systemd}: 若 .env 改变则停启一次 / stopped and started once if .env changes',
        )
    else:
        plan.note('detected', '没有已安装的修复器 / no repair helper is installed')
    if not accept(args, plan):
        return False
    if consent.planned('revoke') and web_job.revoke(args):
        control = systemd.SystemdControl(args.systemd)
        control.command('stop')
        control.command('start')
        systemd.check_source_http(
            args.systemd, systemd.source_probe_config(Path(args.host), args.systemd)
        )
    print('Web proxy repair: revoked / 网页修复授权已撤销')
    report.record('done', '后台一键 IP 修复已撤销 / web IP repair revoked')
    return True


if __name__ == '__main__':
    sys.exit(main())
