"""Installer safety regression tests; Docker subprocesses are mocked here."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'installer', Path(__file__).resolve().parents[1] / 'scripts/install.py'
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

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
        (p / m.MARKER).write_text('managed')
        (p / 'package.json').write_text(json.dumps({'version': version}))
        return p

    def test_detect_host(self):
        self.assertEqual(m.detect_host(str(self.host)), self.host)
        with self.assertRaises(m.InstallError):
            m.detect_host(str(self.root))

    def test_activate_and_restore(self):
        first = self.candidate('1.0.0')
        self.assertIsNone(m.activate(first, self.dest))
        backup = m.activate(self.candidate('2.0.0'), self.dest)
        self.assertEqual(m.version(self.dest), '2.0.0')
        self.assertEqual(m.version(backup), '1.0.0')
        m.restore(self.dest, backup)
        self.assertEqual(m.version(self.dest), '1.0.0')

    def test_unmanaged_path_preserved(self):
        self.dest.mkdir()
        (self.dest / 'user-file').write_text('keep')
        with self.assertRaises(m.InstallError):
            m.activate(self.candidate('2.0.0'), self.dest)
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
        with patch.object(m, 'stage_release') as stage:
            with self.assertRaises(m.InstallError):
                m.source_locked(args, self.host, self.dest)
            stage.assert_not_called()
        self.assertEqual((self.host / 'config.js').read_text(), '// custom')

    def test_source_requires_stop(self):
        args = SimpleNamespace(action='install', systemd=None, stopped=False)
        with self.assertRaises(m.InstallError):
            m.source_locked(args, self.host, self.dest)

    def test_lock_excludes_parallel_operations(self):
        lock = self.root / 'lock'
        with m.operation_lock(lock):
            with self.assertRaises(m.InstallError):
                with m.operation_lock(lock):
                    pass

    def test_systemd_single_authorization(self):
        with patch.object(m.os, 'geteuid', return_value=1000), patch.object(
            m.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(m, 'run') as run, patch.object(
            m.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='')
        ):
            ctl = m.SystemdControl('electerm-web.service')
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
        with patch.object(m.os, 'geteuid', return_value=1000), patch.object(
            m.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(m, 'run') as run, patch.object(
            m.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout=listing)
        ):
            ctl = m.SystemdControl('electerm-web.service')
            ctl.command('stop')
            ctl.command('start')
            self.assertTrue(ctl.passwordless)
            self.assertNotIn(('/usr/bin/sudo', '-v'), [call.args for call in run.call_args_list])

    def test_sudo_listing_decides_like_sudoers(self):
        stop = '/usr/bin/systemctl stop electerm-web.service'
        start = '/usr/bin/systemctl start electerm-web.service'
        for name, listing in (('sudo.ws', SUDO_WS_LISTING), ('sudo-rs', SUDO_RS_LISTING)):
            with self.subTest(sudo=name):
                self.assertTrue(m.sudo_listing_allows(listing, stop))
                self.assertTrue(m.sudo_listing_allows(listing, start))
                self.assertFalse(
                    m.sudo_listing_allows(
                        listing, '/usr/bin/systemctl restart electerm-web.service'
                    )
                )
                self.assertFalse(m.sudo_listing_allows(listing, '/usr/bin/true'))
        # The last matching entry decides: a later password rule for ALL wins.
        self.assertFalse(m.sudo_listing_allows(SUDO_RS_LISTING + ADMIN_ENTRY, stop))
        self.assertTrue(
            m.sudo_listing_allows(ADMIN_ENTRY + SUDO_RS_LISTING.split('User deployer', 1)[1], stop)
        )
        negated = SUDO_RS_LISTING.replace('\t' + stop, '\t!' + stop)
        self.assertFalse(m.sudo_listing_allows(negated, stop))
        other_user = SUDO_RS_LISTING.replace('RunAsUsers: root', 'RunAsUsers: www-data')
        self.assertFalse(m.sudo_listing_allows(other_user, stop))
        wildcard = SUDO_RS_LISTING.replace('\t' + stop, '\t/usr/bin/systemctl *')
        self.assertFalse(m.sudo_listing_allows(wildcard, stop))
        self.assertFalse(m.sudo_listing_allows('', stop))

    def test_systemd_root_no_sudo(self):
        with patch.object(m.os, 'geteuid', return_value=0), patch.object(
            m.shutil, 'which', return_value='/usr/bin/systemctl'
        ), patch.object(m, 'run') as run:
            ctl = m.SystemdControl('electerm-web.service')
            ctl.command('stop')
            run.assert_called_once_with('/usr/bin/systemctl', 'stop', 'electerm-web.service')

    def test_systemd_rejects_option_as_unit(self):
        with self.assertRaises(m.InstallError):
            m.SystemdControl('--bad.service')

    def service(self):
        return {
            'image': 'zxdong262/electerm-web:6.3.6',
            'environment': {'ENABLE_AUTH': '1', 'SERVER_PASS': 'fixture-only', 'DB_PATH': m.DATA},
            'volumes': [{'type': 'volume', 'source': 'data', 'target': m.DATA}],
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
                    {'target': m.DOCKER_HOST + '/config.js', 'source': 'custom'}
                )
            if change == 'custom':
                service['command'] = ['other']
            if change == 'secret':
                service['secrets'] = ['existing']
            if change == 'origin':
                service['environment']['PUBLIC_ORIGIN'] = 'http://127.0.0.1:8082'
            with self.subTest(change=change), patch.object(m, 'run') as runner:
                with self.assertRaises(m.InstallError):
                    m.docker_preflight(
                        ['docker', 'compose'],
                        'web',
                        service,
                        self.root / 'compose.yml',
                        self.root / 'override.json',
                    )
                runner.assert_not_called()

    def test_docker_rejects_different_compose_files(self):
        with patch.object(m, 'run', side_effect=['container-id', '/other/compose.yml']):
            with self.assertRaises(m.InstallError):
                m.docker_preflight(
                    ['docker', 'compose'],
                    'web',
                    self.service(),
                    self.root / 'compose.yml',
                    self.root / 'override.json',
                )

    def test_docker_rejects_changed_compose_configuration(self):
        path = self.root / 'compose.yml'
        with patch.object(
            m, 'run', side_effect=['container-id', str(path), 'web new-hash', 'old-hash']
        ):
            with self.assertRaisesRegex(m.InstallError, 'configuration differs'):
                m.docker_preflight(
                    ['docker', 'compose'], 'web', self.service(), path, self.root / 'override.json'
                )

    def test_override_has_no_secrets_or_host_data_changes(self):
        override = m.compose_override(self.dest, 'web')['services']['web']
        self.assertEqual(list(override), ['volumes'])
        self.assertEqual(
            {v['target'] for v in override['volumes']}, {m.MOUNT, m.DOCKER_HOST + '/config.js'}
        )
        self.assertTrue(
            all(v['read_only'] and not v['bind']['create_host_path'] for v in override['volumes'])
        )

    def test_docker_rollback_restores_previous_install(self):
        home = self.root / 'docker'
        home.mkdir()
        destination = home / 'extension'
        m.activate(self.candidate('1.0.0'), destination)
        override = home / 'compose.override.json'
        original = json.dumps(m.compose_override(destination, 'web'))
        override.write_text(original)
        args = SimpleNamespace(action='upgrade', version=None, tianai=False)
        commands = []

        def runner(*cmd, **kwargs):
            commands.append(cmd)
            if 'config' in cmd:
                raise RuntimeError('fixture failed config check')

        with patch.object(m, 'docker_preflight', return_value=('image', 'extension')), patch.object(
            m, 'stage_release', side_effect=lambda *a, **k: self.candidate('2.0.0')
        ), patch.object(m, 'run', side_effect=runner):
            with self.assertRaises(RuntimeError):
                m.docker_locked(
                    args,
                    self.root / 'compose.yml',
                    ['docker', 'compose'],
                    'web',
                    self.service(),
                    home,
                )
        self.assertEqual(m.version(destination), '1.0.0')
        self.assertEqual(override.read_text(), original)
        self.assertTrue(any('up' in cmd and str(override) in cmd for cmd in commands))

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
            m, 'check_source_auth'
        ), patch.object(
            m, 'source_probe_config', return_value=('127.0.0.1', 5577, '')
        ), patch.object(m, 'stage_release', return_value=stage), patch.object(
            m, 'SystemdControl'
        ) as ctl, patch.object(m, 'run'), patch.object(
            m, 'check_source_http', side_effect=m.InstallError('startup failed')
        ):
            with self.assertRaises(m.InstallError):
                m.source_locked(args, self.host, self.dest)
            self.assertEqual(m.version(self.dest), '0.6.1')
            self.assertEqual(
                [call.args[0] for call in ctl.return_value.command.call_args_list],
                ['stop', 'start', 'stop', 'start'],
            )

    def test_worker_executes_exact_fresh_sudo_without_listing(self):
        with patch.dict(m.os.environ, {'CAPTCHA_PLUS_NONINTERACTIVE': '1'}), patch.object(
            m.os, 'geteuid', return_value=1000
        ), patch.object(
            m.shutil, 'which', side_effect=lambda name: '/usr/bin/' + name
        ), patch.object(m, 'run') as run, patch.object(m.SystemdControl, 'no_password') as listing:
            ctl = m.SystemdControl('electerm-web.service')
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
