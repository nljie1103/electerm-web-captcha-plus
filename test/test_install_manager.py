"""Installer safety regression tests; Docker subprocesses are mocked here."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from manager import (
    common,
    compose_registration,
    consent,
    deploy,
    docker_install,
    host_env,
    preflight,
    source_install,
    systemd,
)

# `sudo -n -ll` as printed by sudo.ws 1.9.13 (Debian 12) and sudo-rs 0.2.13
# (Ubuntu 26.04) for an administrator with the installer's stop/start grant.
SUDO_WS_LISTING = """Matching Defaults entries for deployer on host:
    env_reset, mail_badpass, secure_path=/usr/local/sbin\\:/usr/local/bin\\:/usr/sbin\\:/usr/bin\\:/sbin\\:/bin, use_pty

User deployer may run the following commands on host:

Sudoers entry:
    RunAsUsers: ALL
    RunAsGroups: ALL
    Commands:
\tALL

Sudoers entry:
    RunAsUsers: root
    Options: !authenticate
    Commands:
\t/usr/bin/systemctl stop electerm-web.service
\t/usr/bin/systemctl start electerm-web.service
"""
SUDO_RS_LISTING = """User deployer may run the following commands on host:

Sudoers entry:
    RunAsUsers: ALL
    RunAsGroups: ALL
    Commands:
\tALL

Sudoers entry:
    RunAsUsers: root
    Options: !authenticate
    Commands:
\t/usr/bin/systemctl stop electerm-web.service
\t/usr/bin/systemctl start electerm-web.service
"""
ADMIN_ENTRY = """
Sudoers entry:
    RunAsUsers: ALL
    RunAsGroups: ALL
    Commands:
\tALL
"""
# A cloud image's default rule for its first user (NOPASSWD: ALL).
UNRESTRICTED_ENTRY = """User deployer may run the following commands on host:

Sudoers entry:
    RunAsUsers: ALL
    Options: !authenticate
    Commands:
\tALL
"""


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.host = self.root / 'electerm-web'
        (self.host / 'src/app/lib').mkdir(parents=True)
        (self.host / 'package.json').write_text('{"name":"electerm-web"}')
        (self.host / 'src/app/lib/browser-auth.js').touch()
        (self.host / 'src/app/lib/extensions.js').write_text(
            'export function getLoginExtension(){}'
        )
        self.dest = self.root / 'installed'

    def candidate(self, version):
        p = Path(tempfile.mkdtemp(dir=self.root))
        (p / deploy.MARKER).write_text('managed')
        (p / 'package.json').write_text(json.dumps({'version': version}))
        return p

    def test_detect_host(self):
        self.assertEqual(host_env.detect_host(str(self.host)), self.host)
        with self.assertRaises(common.InstallError):
            host_env.detect_host(str(self.root))

    def test_activate_and_restore(self):
        first = self.candidate('1.0.0')
        self.assertIsNone(deploy.activate(first, self.dest))
        backup = deploy.activate(self.candidate('2.0.0'), self.dest)
        self.assertEqual(deploy.version(self.dest), '2.0.0')
        self.assertEqual(deploy.version(backup), '1.0.0')
        deploy.restore(self.dest, backup)
        self.assertEqual(deploy.version(self.dest), '1.0.0')

    def test_unmanaged_path_preserved(self):
        self.dest.mkdir()
        (self.dest / 'user-file').write_text('keep')
        with self.assertRaises(common.InstallError):
            deploy.activate(self.candidate('2.0.0'), self.dest)
        self.assertEqual((self.dest / 'user-file').read_text(), 'keep')

    def test_source_custom_config_preserved(self):
        (self.host / 'config.js').write_text('// custom')
        args = SimpleNamespace(
            action='install',
            systemd=None,
            stopped=True,
            auth_configured=True,
            version=None,
            tianai=False,
        )
        with patch.object(deploy, 'stage_release') as stage:
            with self.assertRaises(common.InstallError):
                source_install.source_locked(args, self.host, self.dest)
            stage.assert_not_called()
        self.assertEqual((self.host / 'config.js').read_text(), '// custom')

    def test_source_requires_stop(self):
        args = SimpleNamespace(action='install', systemd=None, stopped=False)
        with self.assertRaises(common.InstallError):
            source_install.source_locked(args, self.host, self.dest)

    def test_lock_excludes_parallel_operations(self):
        lock = self.root / 'lock'
        with common.operation_lock(lock):
            with self.assertRaises(common.InstallError):
                with common.operation_lock(lock):
                    pass

    def test_systemd_single_authorization(self):
        with patch.object(common.os, 'geteuid', return_value=1000), patch.object(
            host_env.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(common, 'run') as run, patch.object(
            common.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='')
        ):
            ctl = systemd.SystemdControl('electerm-web.service')
            ctl.command('stop')
            ctl.command('start')
            commands = [call.args for call in run.call_args_list]
            self.assertEqual(commands.count(('/usr/bin/sudo', '-v')), 1)
            self.assertIn(
                ('/usr/bin/sudo', '-n', '--', '/usr/bin/systemctl', 'stop', 'electerm-web.service'),
                commands,
            )
            self.assertIn(
                (
                    '/usr/bin/sudo',
                    '-n',
                    '--',
                    '/usr/bin/systemctl',
                    'start',
                    'electerm-web.service',
                ),
                commands,
            )

    def test_systemd_passwordless_policy_skips_validation(self):
        listing = SUDO_RS_LISTING
        with patch.object(common.os, 'geteuid', return_value=1000), patch.object(
            host_env.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(common, 'run') as run, patch.object(
            common.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=listing)
        ):
            ctl = systemd.SystemdControl('electerm-web.service')
            ctl.command('stop')
            ctl.command('start')
            self.assertTrue(ctl.passwordless)
            self.assertNotIn(('/usr/bin/sudo', '-v'), [call.args for call in run.call_args_list])

    def test_one_slow_stop_is_announced_only_when_it_will_happen(self):
        for text, seconds in (
            ('1min 30s', 90), ('10s', 10), ('5min', 300), ('1h 2min', 3720),
            ('infinity', None), ('', None), ('soon', None),
        ):  # fmt: skip
            self.assertEqual(systemd.span(text), seconds, text)
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            for state, limit, seconds in (
                ('active', '1min 30s', 90),
                ('active', '10s', None),
                ('active', 'infinity', None),
                ('inactive', '1min 30s', None),
            ):
                shown = f'ActiveState={state}\nTimeoutStopUSec={limit}\n'
                with patch.object(common, 'run', return_value=shown):
                    self.assertEqual(systemd.slow_stop('h.service', destination), seconds)
            (destination / 'runtime').mkdir()
            (destination / 'runtime/graceful-stop.js').touch()
            with patch.object(common, 'run', side_effect=AssertionError('asked')):
                self.assertIsNone(systemd.slow_stop('h.service', destination))

    def test_sudo_listing_decides_like_sudoers(self):
        stop = '/usr/bin/systemctl stop electerm-web.service'
        start = '/usr/bin/systemctl start electerm-web.service'
        for name, listing in (('sudo.ws', SUDO_WS_LISTING), ('sudo-rs', SUDO_RS_LISTING)):
            with self.subTest(sudo=name):
                self.assertTrue(systemd.sudo_listing_allows(listing, stop))
                self.assertTrue(systemd.sudo_listing_allows(listing, start))
                self.assertFalse(
                    systemd.sudo_listing_allows(
                        listing, '/usr/bin/systemctl restart electerm-web.service'
                    )
                )
                self.assertFalse(systemd.sudo_listing_allows(listing, '/usr/bin/true'))
        # The last matching entry decides: a later password rule for ALL wins.
        self.assertFalse(systemd.sudo_listing_allows(SUDO_RS_LISTING + ADMIN_ENTRY, stop))
        self.assertTrue(
            systemd.sudo_listing_allows(
                ADMIN_ENTRY + SUDO_RS_LISTING.split('User deployer', 1)[1], stop
            )
        )
        negated = SUDO_RS_LISTING.replace('\t' + stop, '\t!' + stop)
        self.assertFalse(systemd.sudo_listing_allows(negated, stop))
        other_user = SUDO_RS_LISTING.replace('RunAsUsers: root', 'RunAsUsers: www-data')
        self.assertFalse(systemd.sudo_listing_allows(other_user, stop))
        wildcard = SUDO_RS_LISTING.replace('\t' + stop, '\t/usr/bin/systemctl *')
        self.assertFalse(systemd.sudo_listing_allows(wildcard, stop))
        self.assertFalse(systemd.sudo_listing_allows('', stop))

    def test_unrestricted_passwordless_sudo_is_detected(self):
        cases = (
            ('passwordless ALL', 0, UNRESTRICTED_ENTRY, True),
            ('passwordless ALL, later password rule', 0, UNRESTRICTED_ENTRY + ADMIN_ENTRY, False),
            ('narrow grants only, sudo.ws', 0, SUDO_WS_LISTING, False),
            ('narrow grants only, sudo-rs', 0, SUDO_RS_LISTING, False),
            ('listing needs a password', 1, '', False),
        )
        for name, code, listing, expected in cases:
            with self.subTest(name), patch.object(
                systemd.os, 'geteuid', return_value=1000
            ), patch.object(systemd.shutil, 'which', return_value='/usr/bin/sudo'), patch.object(
                systemd.subprocess,
                'run',
                return_value=SimpleNamespace(returncode=code, stdout=listing),
            ):
                self.assertIs(systemd.unrestricted_sudo(), expected)
        with patch.object(systemd.os, 'geteuid', return_value=0):
            self.assertFalse(systemd.unrestricted_sudo())

    def test_plan_states_unrestricted_sudo_without_asking_for_it(self):
        for found in (True, False):
            with self.subTest(found=found):
                plan = consent.Plan('t')
                with patch.object(systemd, 'unrestricted_sudo', return_value=found):
                    preflight.privilege_caution(plan)
                self.assertEqual(len(plan.lines['caution']), int(found))
                self.assertFalse(plan.changes())
                if found:
                    self.assertIn('add no isolation', plan.render())

    def test_systemd_root_no_sudo(self):
        with patch.object(common.os, 'geteuid', return_value=0), patch.object(
            host_env.shutil, 'which', return_value='/usr/bin/systemctl'
        ), patch.object(common, 'run') as run:
            ctl = systemd.SystemdControl('electerm-web.service')
            ctl.command('stop')
            run.assert_called_once_with('/usr/bin/systemctl', 'stop', 'electerm-web.service')

    def test_systemd_rejects_option_as_unit(self):
        with self.assertRaises(common.InstallError):
            systemd.SystemdControl('--bad.service')

    def service(self):
        return {
            'image': 'zxdong262/electerm-web:6.3.6',
            'environment': {
                'ENABLE_AUTH': '1',
                'SERVER_PASS': 'fixture-only',
                'DB_PATH': docker_install.DATA,
            },
            'volumes': [{'type': 'volume', 'source': 'data', 'target': docker_install.DATA}],
        }

    def test_docker_refuses_missing_auth_data_or_conflicting_mount(self):
        for change in ('auth', 'data', 'anonymous', 'mount', 'custom', 'secret', 'origin'):
            service = self.service()
            if change == 'auth':
                service['environment']['ENABLE_AUTH'] = '0'
            if change == 'data':
                service['volumes'] = []
            if change == 'anonymous':
                service['volumes'][0].pop('source')
            if change == 'mount':
                service['volumes'].append(
                    {'target': docker_install.DOCKER_HOST + '/config.js', 'source': 'custom'}
                )
            if change == 'custom':
                service['command'] = ['other']
            if change == 'secret':
                service['secrets'] = ['existing']
            if change == 'origin':
                service['environment']['PUBLIC_ORIGIN'] = 'http://127.0.0.1:8082'
            with self.subTest(change=change), patch.object(common, 'run') as runner:
                with self.assertRaises(common.InstallError):
                    docker_install.docker_preflight(
                        ['docker', 'compose'],
                        'web',
                        service,
                        self.root / 'compose.yml',
                        self.root / 'home',
                    )
                runner.assert_not_called()

    def test_docker_rejects_different_compose_files(self):
        with patch.object(common, 'run', side_effect=['container-id', '/other/compose.yml']):
            with self.assertRaises(common.InstallError):
                docker_install.docker_preflight(
                    ['docker', 'compose'],
                    'web',
                    self.service(),
                    self.root / 'compose.yml',
                    self.root / 'home',
                )

    def test_docker_rejects_changed_compose_configuration(self):
        path = self.root / 'compose.yml'
        with patch.object(
            common, 'run', side_effect=['container-id', str(path), 'web new-hash', 'old-hash']
        ):
            with self.assertRaisesRegex(common.InstallError, 'configuration differs'):
                docker_install.docker_preflight(
                    ['docker', 'compose'], 'web', self.service(), path, self.root / 'home'
                )

    def test_registration_mounts_carry_no_secrets_or_host_data(self):
        home = self.root / 'docker'
        for v in compose_registration.model(home):
            self.assertEqual(set(v) - {'read_only'}, {'type', 'source', 'target', 'bind'})
            self.assertTrue(v['source'].startswith(str(home) + '/'))
            self.assertNotEqual(v['target'], docker_install.DATA)

    def test_docker_rollback_restores_previous_install(self):
        home = self.root / 'docker'
        home.mkdir(mode=0o700)
        destination = home / 'extension'
        deploy.activate(self.candidate('1.0.0'), destination)
        path = self.root / 'compose.yml'
        original = (
            'services:\n  web:\n    image: zxdong262/electerm-web\n'
            '    volumes:\n      - ./data:/home/electerm/data\n'
        )
        path.write_text(original)
        args = SimpleNamespace(action='upgrade', version=None, tianai=False, project_name='p')
        commands = []

        def runner(*cmd, **kwargs):
            commands.append(cmd)
            if '--quiet' in cmd:
                raise RuntimeError('fixture failed config check')

        with patch.object(
            docker_install, 'docker_preflight', return_value=('image', 'compose', (0, 0))
        ), patch.object(
            deploy, 'stage_release', side_effect=lambda *a, **k: self.candidate('2.0.0')
        ), patch.object(compose_registration, 'check'), patch.object(
            common, 'run', side_effect=runner
        ):
            with self.assertRaises(RuntimeError):
                docker_install.docker_locked(
                    args, path, ['docker', 'compose'], 'web', self.service(), home
                )
        self.assertEqual(deploy.version(destination), '1.0.0')
        self.assertEqual(path.read_text(), original)
        self.assertFalse((home / compose_registration.STATE).exists())
        self.assertTrue(any('up' in cmd and '--force-recreate' in cmd for cmd in commands))
        self.assertFalse(any('compose.override.json' in ' '.join(map(str, c)) for c in commands))

    def test_source_online_health_failure_restores_previous_version(self):
        import os

        self.dest = self.candidate('0.6.1')
        stage = self.candidate('0.6.2')
        args = SimpleNamespace(
            action='upgrade',
            systemd='host.service',
            stopped=False,
            auth_configured=True,
            version=None,
            tianai=False,
        )
        with patch.dict(os.environ, {'CAPTCHA_PLUS_NONINTERACTIVE': '1'}), patch.object(
            host_env, 'check_source_auth'
        ), patch.object(
            systemd, 'source_probe_config', return_value=('127.0.0.1', 5577, '')
        ), patch.object(deploy, 'stage_release', return_value=stage), patch.object(
            systemd, 'SystemdControl'
        ) as ctl, patch.object(common, 'run'), patch.object(
            systemd, 'check_source_http', side_effect=common.InstallError('startup failed')
        ):
            with self.assertRaises(common.InstallError):
                source_install.source_locked(args, self.host, self.dest)
            self.assertEqual(deploy.version(self.dest), '0.6.1')
            self.assertEqual(
                [call.args[0] for call in ctl.return_value.command.call_args_list],
                ['stop', 'start', 'stop', 'start'],
            )

    def test_worker_executes_exact_fresh_sudo_without_listing(self):
        with patch.dict(common.os.environ, {'CAPTCHA_PLUS_NONINTERACTIVE': '1'}), patch.object(
            common.os, 'geteuid', return_value=1000
        ), patch.object(
            host_env.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(common, 'run') as run, patch.object(
            systemd.SystemdControl, 'no_password'
        ) as listing:
            ctl = systemd.SystemdControl('electerm-web.service')
            ctl.command('stop')
            ctl.command('start')
            listing.assert_not_called()
            self.assertEqual(
                [c.args for c in run.call_args_list],
                [
                    (
                        '/usr/bin/sudo',
                        '-k',
                        '-n',
                        '--',
                        '/usr/bin/systemctl',
                        action,
                        'electerm-web.service',
                    )
                    for action in ('stop', 'start')
                ],
            )


if __name__ == '__main__':
    unittest.main()


class StartupGuard(unittest.TestCase):
    """The source deployment's systemd drop-in (persistence)."""

    def test_drop_in_runs_ensure_before_and_verify_after_each_start(self):
        from manager import persistence

        text = persistence.render(
            Path('/srv/electerm web'), Path('/srv/ext'), Path('/usr/bin/node')
        )
        self.assertTrue(text.startswith(persistence.MARK + '\n[Service]\n'))
        self.assertIn(
            'ExecStartPre="/usr/bin/node" "/srv/ext/scripts/manage-host.js" ensure "/srv/electerm web"\n',
            text,
        )
        self.assertIn(
            'ExecStartPost="/usr/bin/node" "/srv/ext/scripts/manage-host.js" verify "/srv/electerm web"\n',
            text,
        )
        self.assertEqual(
            persistence.path('electerm-web.service'),
            Path('/etc/systemd/system/electerm-web.service.d/50-captcha-plus.conf'),
        )

    def test_online_updates_can_be_enabled_later_with_only_our_own_drop_in(self):
        import provision_updater
        from manager import persistence

        with tempfile.TemporaryDirectory() as work:
            unit = Path(work) / 'electerm-web.service'
            unit.write_text('[Service]\nExecStart=/usr/bin/node src/app/app.js\n')
            ours = Path(work) / persistence.NAME
            other = Path(work) / 'override.conf'
            other.write_text('[Service]\nExecStopPost=+/root/hook\n')
            text = persistence.render('/srv/web', '/srv/ext', Path('/usr/bin/node'))
            # systemctl show lists the commands of the guard with the unit.
            info = {'LoadState': 'loaded', 'FragmentPath': str(unit), 'ExecStartPre': '{ x }'}

            def check(*drop_ins, trusted=True, **more):
                with patch.object(provision_updater, 'root_only', return_value=trusted):
                    provision_updater.validate_service_for_grant(
                        {**info, 'DropInPaths': ' '.join(map(str, drop_ins)), **more}
                    )

            ours.write_text(text)
            check(ours)
            for changed in (
                text.replace('ExecStartPre="', 'ExecStartPre=+"'),
                text + 'ExecStop=/bin/true\n',
                text.replace('manage-host.js', 'other.js'),
            ):
                ours.write_text(changed)
                with self.assertRaisesRegex(common.InstallError, 'custom drop-ins'):
                    check(ours)
            ours.write_text(text)
            for args, more in (
                ((ours, other), {}),
                ((other,), {}),
                ((ours,), {'trusted': False}),
                ((ours,), {'ExecStopPost': '{ x }'}),
                ((), {}),
            ):
                with self.assertRaises(common.InstallError):
                    check(*args, **more)
            unit.write_text('[Service]\nExecStartPre=/srv/hook\n')
            with self.assertRaisesRegex(common.InstallError, 'hooks'):
                check(ours)

    def test_unattended_runs_do_not_install_it(self):
        import os

        from manager import persistence

        with patch.object(persistence, 'current', return_value=None), patch.dict(
            os.environ, {'CAPTCHA_PLUS_NONINTERACTIVE': '1'}
        ), patch.object(persistence, 'install') as install:
            with self.assertRaises(common.InstallError):
                persistence.ensure('h.service', '/h', '/e')
            install.assert_not_called()

    def test_rollback_restores_what_was_there(self):
        from manager import persistence

        with patch.object(persistence, 'current', return_value=None), patch.object(
            persistence, 'install'
        ), patch.object(persistence, 'node', return_value=Path('/usr/bin/node')):
            step = persistence.ensure('h.service', '/h', '/e')
        self.assertEqual(step, ('remove', None))
        with patch.object(persistence, 'remove') as remove, patch.object(
            persistence, 'install'
        ) as install:
            persistence.undo('h.service', step)
            persistence.undo('h.service', ('restore', 'old'))
            persistence.undo('h.service', ('keep', None))
        remove.assert_called_once_with('h.service')
        install.assert_called_once_with('h.service', 'old')

    def test_older_release_cannot_replace_a_guarded_install(self):
        self.assertTrue(preflight.predates_persistence('v0.8.2'))
        self.assertFalse(preflight.predates_persistence('v0.9.0'))
        self.assertFalse(preflight.predates_persistence('v1.0.0'))


class LockWait(unittest.TestCase):
    def test_a_docker_operation_waits_for_the_guard(self):
        import tempfile
        import threading
        import time

        with tempfile.TemporaryDirectory() as work:
            lock = Path(work) / 'install.lock'
            held = threading.Event()

            def guard():
                with common.operation_lock(lock):
                    held.set()
                    time.sleep(1.5)

            thread = threading.Thread(target=guard)
            thread.start()
            held.wait()
            with common.operation_lock(lock, 10):
                pass
            thread.join()
