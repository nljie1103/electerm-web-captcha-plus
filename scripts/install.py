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
    common,
    consent,
    docker_install,
    host_env,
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
            return 0
        common.require(
            args.mode == 'source'
            or args.action not in ('repair-ip', 'authorize-repair', 'revoke-repair'),
            'Web proxy repair exists only for source deployments',
        )
        run = {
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


def accept(args, plan):
    """The run's single confirmation; unattended runs (the update worker) change only what needs no consent."""
    if os.environ.get(UNATTENDED) == '1':
        print(plan.render(), end='')
        consent.unattended()
        return True
    return consent.accept(plan, args.yes)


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
    else:
        _, _, installed = preflight.docker(args, plan)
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


def run_uninstall(args):
    from provision_updater import disable
    from proxy_repair import web_job

    plan = consent.Plan('卸载计划 / Execution plan: ' + args.mode + ' uninstall')
    if args.mode == 'source':
        host, destination, installed = preflight.source(args, plan)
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
        preflight.docker(args, plan)
        plan.note('remove', '在线更新服务（如有） / the online update worker, if any')
    if not accept(args, plan):
        return False
    (source_install.source if args.mode == 'source' else docker_install.docker)(args)
    report.record('done', 'CAPTCHA Plus 已注销 / unregistered')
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
