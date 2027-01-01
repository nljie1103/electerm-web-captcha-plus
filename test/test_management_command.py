"""The electerm-captcha management command: launcher, records and subcommands."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'test'))
sys.path.insert(0, str(ROOT / 'scripts'))

import install  # noqa: E402
import manage_cli  # noqa: E402
import menu_state  # noqa: E402
import tui  # noqa: E402
from manager import command, common, limits_status, release, report  # noqa: E402


class Home(unittest.TestCase):
    """A private state directory and bin directory for each test."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / 'bin'
        for target, name, value in (
            (command, 'STATE', self.root / 'state'),
            (tui, 'STATE', self.root / 'state'),
            (tui, 'CONFIG', self.root / 'config'),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(command, 'bin_dir', lambda: self.bin)
        p.start()
        self.addCleanup(p.stop)

    def copy(self, name, version='0.10.0'):
        """A minimal installed copy whose CLI prints its arguments."""
        d = self.root / name
        (d / 'scripts' / 'manager').mkdir(parents=True)
        (d / 'scripts' / 'manage_cli.py').write_text(
            'import sys\nprint("ran", sys.argv[0].split("/")[-3], *sys.argv[1:])\n'
        )
        (d / 'install.sh').write_text('#!/bin/sh\n')
        (d / 'package.json').write_text(json.dumps({'version': version}))
        for path in [d, d / 'scripts', d / 'scripts' / 'manager']:
            path.chmod(0o755)
        for path in [d / 'scripts' / 'manage_cli.py', d / 'install.sh', d / 'package.json']:
            path.chmod(0o644)
        return d

    def record(self, name, version='0.10.0', kind='docker'):
        d = self.copy(name, version)
        return command.entry(kind, self.root / (name + '.yaml'), d, service='electerm-web')


class Launcher(Home):
    def run_launcher(self, *args):
        return subprocess.run(
            ['sh', str(self.bin / 'electerm-captcha'), *args],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_install_writes_a_launcher_that_runs_the_installed_copy(self):
        path, reason = command.register(self.record('a'))
        self.assertIsNone(reason)
        self.assertEqual(path, self.bin / 'electerm-captcha')
        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        self.assertEqual((command.registry_path().stat().st_mode & 0o777), 0o600)
        result = self.run_launcher('status', '--lang', 'en')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'ran a status --lang en')

    def test_newest_copy_first_and_last_uninstall_removes_the_launcher(self):
        old, new = self.record('old', '0.9.9'), self.record('new', '0.10.1')
        command.register(old)
        command.register(new)
        self.assertEqual(self.run_launcher().stdout.strip(), 'ran new')
        self.assertEqual(command.unregister(new), 'kept')
        self.assertEqual(self.run_launcher().stdout.strip(), 'ran old')
        self.assertEqual(command.unregister(old), 'removed')
        self.assertFalse((self.bin / 'electerm-captcha').exists())
        self.assertEqual(command.load(), [])
        self.assertEqual(command.unregister(old), 'absent')

    def test_copies_others_can_modify_are_refused(self):
        command.register(self.record('a'))
        (self.root / 'a' / 'scripts' / 'manager').chmod(0o775)
        result = self.run_launcher('help')
        self.assertEqual(result.returncode, 1)
        self.assertIn('skipping', result.stderr)
        self.assertIn('no intact installed copy', result.stderr)
        self.assertNotIn('ran', result.stdout)

    def test_a_foreign_file_is_never_replaced_or_removed(self):
        self.bin.mkdir()
        foreign = self.bin / 'electerm-captcha'
        foreign.write_text('#!/bin/sh\necho mine\n')
        record = self.record('a')
        path, reason = command.register(record)
        self.assertIsNone(path)
        self.assertIn('different file', reason)
        self.assertEqual(command.unregister(record), 'absent')
        self.assertEqual(foreign.read_text(), '#!/bin/sh\necho mine\n')

    def test_registry_ignores_malformed_records(self):
        command.registry_path().parent.mkdir(parents=True)
        command.registry_path().write_text(
            json.dumps(
                {
                    'installations': [
                        {'kind': 'docker', 'path': 'relative', 'destination': '/x'},
                        {'kind': 'other', 'path': '/a', 'destination': '/x'},
                        'text',
                        {'kind': 'source', 'path': '/h', 'destination': '/e', 'unit': 'x.service'},
                    ]
                }
            )
        )
        self.assertEqual([e['path'] for e in command.load()], ['/h'])

    def test_launcher_paths_are_quoted(self):
        text = command.launcher_text(["/tmp/a b/it's"])
        self.assertIn("'/tmp/a b/it'\"'\"'s'", text)
        self.assertIn('exec python3 -I "$cli" "$@"', text)


class InstallerIntegration(Home):
    def test_success_message_and_result_line(self):
        report.reset()
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': 'en', 'PATH': str(self.bin)}):
            install.install_command(self.record('a'), first=True)
            text = report.render()
        self.assertIn('Electerm Web CAPTCHA Plus installed successfully.', text)
        self.assertIn('Open the management menu at any time: electerm-captcha', text)
        self.assertIn('For available commands: electerm-captcha help', text)
        self.assertNotIn('not on PATH', text)
        report.reset()
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': 'zh', 'PATH': '/usr/bin'}):
            install.install_command(self.record('b'), first=True)
            text = report.render()
        self.assertIn('Electerm Web CAPTCHA Plus 安装成功。', text)
        self.assertIn('随时打开管理菜单：electerm-captcha', text)
        self.assertIn('不在 PATH 中', text)
        report.reset()

    def test_a_failed_launcher_does_not_fail_the_installation(self):
        report.reset()
        with patch.object(command, 'register', side_effect=OSError('read-only')):
            install.install_command(self.record('a'))
        self.assertIn('[failed', report.render().lower().replace('失败 / failed', 'failed'))
        report.reset()

    def test_unattended_runs_leave_the_command_alone(self):
        with patch.dict(os.environ, {install.UNATTENDED: '1'}):
            self.assertFalse(install.interactive())
        with patch.dict(os.environ, {install.UNATTENDED: ''}):
            self.assertTrue(install.interactive())


class FakeTarget:
    kind = 'docker'
    unit = None
    standalone = False
    service = 'electerm-web'

    def __init__(self, path, installed='0.10.0', components=None):
        self.path = Path(path)
        self._installed = installed
        self._components = components or {'tianai': True, 'online_update': False, 'nginx': False}

    def installed(self):
        return self._installed

    def state(self):
        return 'running'

    def components(self):
        return dict(self._components)

    def base(self, action):
        return ['docker', action, '--compose-file', str(self.path), '--service', self.service]

    def compose_cmd(self):
        return ['docker', 'compose', '-f', str(self.path)]

    def deployment(self):
        raise common.InstallError('not used')

    @property
    def destination(self):
        return Path('/nonexistent')


def entry(path):
    return manage_cli.inventory.Entry('docker', Path(path), None, 'electerm-web', True)


class Commands(Home):
    def cli(self, *argv, items=None, tty=False, stdin=''):
        items = items if items is not None else [entry('/srv/a.yaml')]
        runs = []
        out = io.StringIO()
        target = FakeTarget('/srv/a.yaml')
        state = menu_state.installed(version='0.10.0')

        def fake_run(menu, args, title, tag=None):
            runs.append((args, tag))
            return True

        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(manage_cli.inventory, 'listed', lambda: (items, [])))
        stack.enter_context(patch.object(manage_cli.inventory, 'installed', lambda entry: True))
        stack.enter_context(patch.object(manage_cli, 'target_of', lambda item: target))
        stack.enter_context(patch.object(tui.Menu, 'run', fake_run))
        stack.enter_context(patch.object(sys, 'stdout', out))
        stack.enter_context(patch.object(sys, 'stdin', io.StringIO(stdin)))
        stack.enter_context(patch.object(sys.stdin, 'isatty', lambda: tty, create=True))
        stack.enter_context(patch.object(tui.status, 'collect', lambda target: state))
        # The command chooses its language for this run only.
        stack.enter_context(patch.dict(os.environ))
        with stack:
            code = manage_cli.main(list(argv))
        return code, out.getvalue(), runs

    def test_help_in_both_languages(self):
        code, text, runs = self.cli('help', '--lang', 'en')
        self.assertEqual(code, 0)
        for name in (
            'status',
            'doctor',
            'limits',
            'repair',
            'restart',
            'logs',
            'config',
            'update',
            'uninstall',
        ):
            self.assertIn(name, text)
        code, text, _ = self.cli('--lang', 'zh', 'help')
        self.assertIn('用法：electerm-captcha', text)
        self.assertEqual(runs, [])

    def test_limits_reads_the_status_file_only(self):
        status = {
            'version': 1,
            'writtenAt': '2026-12-23T10:00:00.000Z',
            'enabled': True,
            'utilization': {'issue': {'lastMinute': 3, 'perMinute': 60}},
            'tracked': {'clients': 2, 'capacity': {'clients': 8192}},
            'stats': {'rejected': {'ip': {'lastMinute': 1, 'lastHour': 4, 'last24h': 9}}},
        }
        with patch.object(limits_status, 'read', lambda target: status), patch.object(
            release, 'latest_tag', side_effect=AssertionError('network')
        ):
            code, text, runs = self.cli('limits', '--lang', 'en')
        self.assertEqual(code, 0, text)
        self.assertEqual(runs, [])
        self.assertIn('Rate limiting: on', text)
        self.assertIn('per-IP limit: 1 / 4 / 9', text)
        self.assertIn('Challenge issuance: 0/- · 3/60', text)
        with patch.object(limits_status, 'read', lambda target: None):
            code, text, _ = self.cli('limits', 'status', '--lang', 'en')
        self.assertEqual(code, 1)
        self.assertIn('No status file', text)
        code, text, _ = self.cli('limits', 'reset', '--lang', 'en')
        self.assertEqual(code, 2)

    def test_limits_status_of_a_source_deployment(self):
        host = self.root / 'host'
        settings = host / 'data' / 'captcha-plus'
        settings.mkdir(parents=True)
        (host / '.env').write_text('DB_PATH=data\n')
        (settings / limits_status.FILE).write_text(json.dumps({'enabled': False}))
        with patch.object(
            common,
            'run',
            lambda *a, capture=False: json.dumps({'DB_PATH': 'data'}),
        ):
            got = limits_status.read(tui.Target('source', host))
        self.assertEqual(got, {'enabled': False})
        self.assertIsNone(limits_status.age({'writtenAt': 'x'}))
        self.assertEqual(
            limits_status.age({'writtenAt': '2026-12-23T10:00:00Z'}, now=1798020060.0), 60
        )

    def test_unknown_command(self):
        code, text, _ = self.cli('frobnicate', '--lang', 'en')
        self.assertEqual(code, 2)
        self.assertIn('Unknown command', text)

    def test_read_only_commands_run_no_installer_and_no_network(self):
        with patch.object(release, 'latest_tag', side_effect=AssertionError('network')):
            for argv in (('version',), ('status',), ('config',)):
                code, text, runs = self.cli(*argv, '--lang', 'en')
                self.assertEqual(code, 0, text)
                self.assertEqual(runs, [])
        code, text, _ = self.cli('version', '--lang', 'en')
        self.assertIn('Docker Compose /srv/a.yaml · electerm-web: v0.10.0', text)

    def test_update_leaves_components_and_permissions_to_the_installer(self):
        with patch.object(release, 'latest_tag', return_value='v0.10.2'):
            code, text, runs = self.cli('update', '--lang', 'en')
        self.assertEqual(code, 0, text)
        args, tag = runs[0]
        self.assertEqual(tag, 'v0.10.2')
        self.assertEqual(args[:2], ['docker', 'upgrade'])
        # An upgrade asks for nothing: the installer keeps what is there.
        for option in ('--tianai', '--online-update', '--web-repair', '--yes'):
            self.assertNotIn(option, args)
        self.assertEqual(args[-2:], ['--version', 'v0.10.2'])
        with patch.object(release, 'latest_tag', return_value='v0.10.0'):
            code, text, runs = self.cli('update', '--lang', 'en')
        self.assertEqual((code, runs), (0, []))
        self.assertIn('Already up to date', text)
        code, text, runs = self.cli('update', 'v0.10.1', '--yes', '--lang', 'en')
        self.assertEqual(runs[0][1], 'v0.10.1')
        self.assertIn('--yes', runs[0][0])

    def test_repair_reinstalls_the_installed_release(self):
        code, text, runs = self.cli('repair', '--lang', 'en')
        self.assertEqual(code, 0)
        self.assertEqual(runs[0][1], 'v0.10.0')
        self.assertEqual(runs[0][0][-2:], ['--version', 'v0.10.0'])

    def test_uninstall_and_restart_need_confirmation(self):
        # uninstall: install.py's plan and its one confirmation, nothing more.
        code, text, runs = self.cli('uninstall', '--lang', 'en')
        self.assertEqual(code, 0)
        self.assertEqual(
            runs[0][0],
            ['docker', 'uninstall', '--compose-file', '/srv/a.yaml', '--service', 'electerm-web'],
        )
        code, text, runs = self.cli('uninstall', '--yes', '--lang', 'en')
        self.assertEqual(runs[0][0][-1], '--yes')
        # restart: refused without a terminal or --yes; then install.py's own
        # restart, which checks that CAPTCHA Plus loads again.
        code, text, runs = self.cli('restart', '--lang', 'en')
        self.assertEqual((code, runs), (1, []))
        self.assertIn('Confirmation needed', text)
        code, text, runs = self.cli('restart', '--yes', '--lang', 'en')
        self.assertEqual(code, 0)
        base = ['--compose-file', '/srv/a.yaml', '--service', 'electerm-web']
        self.assertEqual(runs[0][0], ['docker', 'restart', *base, '--yes'])

    def test_recover_captcha_is_the_installers_plan_for_one_deployment(self):
        base = ['--compose-file', '/srv/a.yaml', '--service', 'electerm-web']
        code, text, runs = self.cli('recover-captcha', '--lang', 'en')
        self.assertEqual((code, runs[0][0]), (0, ['docker', 'recover-captcha', *base]))
        code, text, runs = self.cli('recover-captcha', 'turnstile', '--lang', 'en')
        self.assertEqual(runs[0][0], ['docker', 'recover-captcha', *base, '--replace', 'turnstile'])
        code, text, runs = self.cli('recover-captcha', 'none', '--lang', 'en')
        self.assertEqual((code, runs), (2, []))

    def test_several_deployments_need_a_choice_for_changes(self):
        items = [entry('/srv/a.yaml'), entry('/srv/b.yaml')]
        code, text, runs = self.cli('repair', '--lang', 'en', items=items)
        self.assertEqual((code, runs), (1, []))
        self.assertIn('--deployment', text)
        code, text, runs = self.cli('repair', '--deployment', '2', '--lang', 'en', items=items)
        self.assertEqual(code, 0)
        code, text, runs = self.cli('status', '--lang', 'en', items=items)
        self.assertEqual(code, 0)
        self.assertIn('1. Docker Compose /srv/a.yaml', text)
        self.assertIn('2. Docker Compose /srv/b.yaml', text)

    def test_config_language(self):
        code, _, _ = self.cli('config', 'language', 'zh')
        self.assertEqual(code, 0)
        self.assertEqual(tui.load_config()['lang'], 'zh')
        code, _, _ = self.cli('config', 'language', 'xx')
        self.assertEqual(code, 2)


class Releases(Home):
    def test_latest_tag_is_the_highest_release(self):
        out = '\n'.join(
            f'{"0" * 40}\trefs/tags/{t}'
            for t in ('v0.9.1', 'v0.10.0', 'v0.10.0-rc1', 'v0.2.9', 'latest')
        )
        with patch.object(
            release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, out, '')
        ):
            self.assertEqual(release.latest_tag(), 'v0.10.0')
        self.assertTrue(release.newer('v0.10.0', 'v0.9.9'))
        self.assertFalse(release.newer('v0.10.0', 'v0.10.0'))

    def test_offline_is_a_clear_error(self):
        with patch.object(
            release.subprocess, 'run', side_effect=subprocess.TimeoutExpired('git', 1)
        ):
            with self.assertRaises(common.InstallError) as ctx:
                release.latest_tag()
        self.assertEqual(ctx.exception.code, 'release-unreachable')

    def test_menu_from_an_installed_copy_runs_a_downloaded_release(self):
        ui = tui.UI(io.StringIO(), 'en', False)
        menu = tui.Menu(ui, type('O', (), {'verbose': False, 'debug': False})())
        menu.target = FakeTarget('/srv/a.yaml', installed='0.10.0')
        roots = []

        @contextlib.contextmanager
        def checkout(tag):
            roots.append(tag)
            yield Path('/tmp/release-' + tag)

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(release, 'checkout_available', return_value=False))
            stack.enter_context(patch.object(release, 'checkout', checkout))
            stack.enter_context(patch.object(release, 'latest_tag', return_value='v0.10.3'))
            stack.enter_context(
                patch.object(
                    tui.Menu,
                    'run_installer',
                    lambda self, root, args, title: roots.append(str(root)) or True,
                )
            )
            menu.run(['docker', 'upgrade', '--tianai'], 'Components')
            menu.run(['docker', 'upgrade'], 'Install', 'latest')
            menu.run(['docker', 'upgrade', '--version', 'v0.9.1'], 'Rollback')
            # A rollback is carried out by the installed release's installer.
            menu.run(['docker', 'upgrade', '--version', 'v0.9.1'], 'Rollback', 'v0.10.0')
            menu.run(['docker', 'status'], 'Status')
        self.assertEqual(
            roots,
            [
                'v0.10.0',
                '/tmp/release-v0.10.0',
                'v0.10.3',
                '/tmp/release-v0.10.3',
                'v0.9.1',
                '/tmp/release-v0.9.1',
                'v0.10.0',
                '/tmp/release-v0.10.0',
                str(common.ROOT),
            ],
        )


if __name__ == '__main__':
    unittest.main()
