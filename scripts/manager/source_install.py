"""Install, upgrade and remove the extension on a source host."""

import os
import re
import shutil
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

from . import common, deploy, host_env, persistence, systemd


def source(args):
    host_env.check_node()
    host = host_env.detect_host(args.host)
    destination = (
        Path(os.path.abspath(Path(args.extension_dir).expanduser()))
        if args.extension_dir
        else host.parent / 'electerm-web-captcha-plus-installed'
    )
    if args.action == 'status':
        return source_locked(args, host, destination)
    with common.operation_lock(host / '.captcha-plus-install.lock'):
        return source_locked(args, host, destination)


def source_locked(args, host, destination):
    common.require(
        destination != host and host not in destination.parents and destination not in host.parents,
        'Extension must be in a separate directory outside the host.',
    )
    common.require(not destination.is_symlink(), 'Refusing a symlink installation path.')

    def register(action):
        return common.run('node', destination / 'scripts/manage-host.js', action, host)

    if args.action == 'status':
        print('Host:', host)
        if deploy.managed(destination):
            print('Extension version:', deploy.version(destination))
            register('status')
            if args.systemd:
                print('Startup guard:', persistence.state(args.systemd, host, destination))
        else:
            print('No installer-managed extension.')
        return
    common.require(
        args.systemd or args.stopped,
        'Stop the host first and pass --stopped, or specify --systemd UNIT.',
    )
    if args.systemd:
        common.require(
            re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', args.systemd)
            and not args.systemd.startswith('-'),
            'Specify a systemd .service unit name.',
        )
    if args.action == 'uninstall':
        common.require(deploy.managed(destination), 'No installer-managed extension to unregister.')
        control = systemd.SystemdControl(args.systemd) if args.systemd else None
        if control:
            control.command('stop')
        try:
            register('uninstall')
            # Before the start: the guard would register CAPTCHA Plus again.
            if args.systemd:
                persistence.remove(args.systemd)
        finally:
            if control:
                control.command('start')
        print('Code and security database retained.')
        return
    host_env.check_source_auth(host, args.auth_configured)
    common.require(args.action != 'upgrade' or deploy.managed(destination), 'Install first.')
    common.require(
        not destination.exists() or deploy.managed(destination),
        'Installation directory exists and is not managed.',
    )
    if (host / 'config.js').exists() or (host / 'config.js').is_symlink():
        common.require(
            deploy.managed(destination) and not (host / 'config.js').is_symlink(),
            'Existing custom config.js preserved; merge the extension manually.',
        )
        state = common.run(
            'node', destination / 'scripts/manage-host.js', 'status', host, capture=True
        )
        common.require(
            'registration: managed' in state,
            'Existing custom config.js preserved; merge the extension manually.',
        )
    keep = deploy.keep_backups(getattr(args, 'keep_backups', None))
    noninteractive = os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1'
    probe = None
    if args.systemd:
        try:
            probe = systemd.source_probe_config(host, args.systemd)
        except common.InstallError:
            # Unattended upgrades need the probe; interactive installs proceed
            # without one and simply keep every backup.
            if noninteractive:
                raise
    stage = deploy.stage_release(
        destination,
        deploy.ref_for(args.version),
        tianai=args.tianai,
        previous=destination if deploy.managed(destination) else None,
    )
    backup = None
    swapped = False
    stopped = False
    control = None
    guard = None
    try:
        if args.systemd:
            control = systemd.SystemdControl(args.systemd)
            control.command('stop')
            stopped = True
        backup = deploy.activate(stage, destination)
        swapped = True
        register('install')
        if args.systemd:
            guard = startup_guard(args.systemd, host, destination, noninteractive)
        healthy = False
        if control:
            try:
                control.command('start')
            except subprocess.CalledProcessError as exc:
                # The startup guard stops a start in which CAPTCHA Plus does not answer.
                raise common.InstallError(
                    'The service did not start with CAPTCHA Plus', 'health-check-failed'
                ) from exc
            if noninteractive:
                systemd.check_source_http(args.systemd, probe)
                healthy = True
    except BaseException:
        if swapped:
            if control and stopped:
                try:
                    control.command('stop')
                except subprocess.CalledProcessError:
                    print(
                        'Rollback could not stop the candidate service; inspect host before retrying.',
                        file=sys.stderr,
                    )
                    raise
            if not backup:
                with suppress(Exception):
                    register('uninstall')
            if guard:
                persistence.undo(args.systemd, guard)
            deploy.restore(destination, backup)
        if stopped:
            control.command('start')
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    if control and probe and not healthy:
        # Interactive installs keep their previous behaviour on a failed probe
        # (no automatic rollback) but never prune backups without one.
        try:
            systemd.check_source_http(args.systemd, probe)
            healthy = True
        except common.InstallError:
            print(
                'Warning: the service did not pass the HTTP health check; all backups are kept.',
                file=sys.stderr,
            )
    print('Installed:', deploy.version(destination), 'at', destination)
    if backup:
        print('Previous extension retained at:', backup)
    if healthy:
        deploy.mark_healthy(destination)
        deploy.prune_extension_backups(destination, keep)
    if not args.systemd:
        print('Restart the existing Electerm Web service to activate the extension.')


def startup_guard(unit, host, destination, noninteractive):
    """Install the systemd startup guard (persistence); unattended upgrades cannot
    get root for it and only warn when it is missing."""
    if noninteractive and persistence.state(unit, host, destination) != 'current':
        print(
            'Warning: the startup guard '
            + str(persistence.path(unit))
            + ' is missing or outdated; run the installer once in a terminal to install it.',
            file=sys.stderr,
        )
        return None
    return persistence.ensure(unit, host, destination)
