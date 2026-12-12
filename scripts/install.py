#!/usr/bin/env python3
"""Install without modifying Electerm Web source or replacing its official image."""

import argparse
import subprocess
import sys
from pathlib import Path

# Sibling modules resolve the same way when run as a script or loaded by path.
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_errors import EXIT_HEALTH_CHECK, EXIT_INSTALLER_BUSY
from manager import common, deploy, docker_install, host_env, source_install, systemd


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
    args = parser.parse_args()
    try:
        if args.action == 'revoke-repair':
            common.require(args.mode == 'source', 'Web repair exists only for source deployments')
            from proxy_repair import web_job
            from quick_install import systemd_candidates

            args.host = str(host_env.detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                common.require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            if web_job.revoke(args):
                control = systemd.SystemdControl(args.systemd)
                control.command('stop')
                control.command('start')
                systemd.check_source_http(
                    args.systemd, systemd.source_probe_config(Path(args.host), args.systemd)
                )
            print('Web proxy repair: revoked / 网页修复授权已撤销')
            return 0
        if args.action == 'authorize-repair':
            common.require(args.mode == 'source', 'Web repair exists only for source deployments')
            from provision_updater import provision
            from proxy_repair import terminal_setup
            from quick_install import systemd_candidates

            args.host = str(host_env.detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                common.require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            destination = (
                Path(args.extension_dir).expanduser().absolute()
                if args.extension_dir
                else Path(args.host).parent / 'electerm-web-captcha-plus-installed'
            )
            common.require(
                deploy.managed(destination)
                and tuple(map(int, deploy.version(destination).split('.'))) >= (0, 6, 6),
                'Upgrade the installed extension to v0.6.6 or later first',
            )
            settings = provision(args)
            common.require(
                terminal_setup.configure(args, settings, args.domain), 'Web repair not authorized'
            )
            return 0
        if args.action == 'repair-ip':
            common.require(
                args.mode == 'source',
                'Automatic proxy repair currently supports source deployment only',
            )
            from proxy_repair import terminal_setup
            from quick_install import systemd_candidates

            args.host = str(host_env.detect_host(args.host))
            if not args.systemd:
                units = systemd_candidates(Path(args.host))
                common.require(len(units) == 1, 'Specify --systemd for the exact source service')
                args.systemd = units[0]
            terminal_setup.terminal_repair(args)
            return 0
        (source_install.source if args.mode == 'source' else docker_install.docker)(args)
        if args.action == 'uninstall':
            try:
                from provision_updater import disable

                disable(args)
            except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                print(
                    'Online update: could not disable updater; check host service: ' + str(exc),
                    file=sys.stderr,
                )
            if args.mode == 'source':
                try:
                    from proxy_repair import web_job

                    web_job.revoke(args)
                except (
                    common.InstallError,
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                ) as exc:
                    print(
                        'Web proxy repair: not fully revoked; rerun "install.sh source revoke-repair": '
                        + str(exc),
                        file=sys.stderr,
                    )
        if args.online_update and args.action in ('install', 'upgrade'):
            try:
                from provision_updater import provision

                settings = provision(args)
            except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
                print('Online update: not enabled; ' + str(exc), file=sys.stderr)
                print(
                    'Extension installation succeeded. Terminal upgrades remain available.',
                    file=sys.stderr,
                )
            else:
                if args.mode == 'source':
                    try:
                        from proxy_repair import terminal_setup

                        terminal_setup.configure(args, settings, args.domain)
                    except (
                        common.InstallError,
                        OSError,
                        subprocess.SubprocessError,
                        ValueError,
                    ) as exc:
                        print('Web proxy repair: not authorized; ' + str(exc), file=sys.stderr)
    except (common.InstallError, OSError, subprocess.CalledProcessError, ValueError) as exc:
        print('Installation manager:', str(exc), file=sys.stderr)
        code = getattr(exc, 'code', None)
        return (
            EXIT_INSTALLER_BUSY
            if code == 'installer-busy'
            else EXIT_HEALTH_CHECK
            if code == 'health-check-failed'
            else 1
        )
    return 0


if __name__ == '__main__':
    sys.exit(main())
