"""One execution plan and one confirmation per installer run (install.py)."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import install as m  # noqa: E402
import provision_updater as p  # noqa: E402
from manager import command, common, consent, preflight, source_install  # noqa: E402
from proxy_repair import terminal_setup  # noqa: E402

HOST = Path('/srv/electerm-web')
DEST = Path('/srv/electerm-web-captcha-plus-installed')


class Terminal(io.StringIO):
    """A /dev/tty stand-in that keeps what was written after the caller closes it."""

    def close(self):
        pass


class Session:
    """Patches a source upgrade whose plan holds a new updater grant and a new web repair."""

    def __init__(
        self, answer, updater_state='missing', repair_kind='authorize', env=None, install=None
    ):
        self.answer = answer
        self.install = install or (lambda args: self.calls.append(('extension',)))
        self.calls = []
        self.updater_state = updater_state
        self.repair_kind = repair_kind
        self.env = env or {}
        self.reader = Terminal(answer)
        self.writer = Terminal()
        self.prompts = 0

    def repair(self, *args, **kwargs):
        found = {
            'kind': self.repair_kind,
            'domain': 'electerm.example',
            'config': Path('/etc/nginx/sites-enabled/site0'),
            'layout': 'system',
            'nginx': Path('/usr/sbin/nginx'),
            'port': 5577,
            'unit': 'electerm-web.service',
            'helper': Path('/usr/local/libexec/captcha-plus/x/proxy-root'),
            'web': True,
            'explicit': False,
            'stale': False,
            'planfile': Path('/srv/settings/proxy-repair.json'),
            'reason': 'fixture reason',
        }
        self.calls.append(('repair-assess', found['kind']))
        return found

    def updater(self, args, plan, update=True, repair=False):
        self.planned = {'update': update, 'repair': repair}
        ctl = SimpleNamespace(unit='electerm-web.service', binary='/usr/bin/systemctl')
        if self.updater_state == 'missing':
            p.describe_grant(plan, ctl.unit, 'deployer')
        return {'state': self.updater_state, 'ctl': ctl, 'user': 'deployer', 'settings': None}

    def terminal(self):
        self.prompts += 1
        return self.reader, self.writer

    def run(self, *argv):
        def plan_source(args, plan):
            args.host = str(HOST)
            args.systemd = 'electerm-web.service'
            plan.need('extension', {'version': 'v0.8.0'}, 'upgrade', 'CAPTCHA Plus v0.8.0')
            return HOST, DEST, '0.7.9'

        def apply(found):
            self.calls.append(('repair-apply', found['kind']))
            return True

        # The management command goes to a private directory, never the real one.
        home = tempfile.TemporaryDirectory()
        self.command_home = Path(home.name)
        self.registered = []
        patches = [
            patch.object(command, 'STATE', self.command_home / 'state'),
            patch.object(command, 'bin_dir', lambda: self.command_home / 'bin'),
            patch.object(sys, 'argv', ['install.py', *argv]),
            patch.dict(os.environ, self.env),
            patch.object(preflight, 'source', side_effect=plan_source),
            patch.object(preflight, 'target_version', return_value='v0.8.0'),
            patch.object(p, 'assess', side_effect=self.updater),
            patch.object(
                p, 'install_rule', side_effect=lambda *a: self.calls.append(('grant', a[1]))
            ),
            patch.object(
                p, 'remove_rule', side_effect=lambda *a: self.calls.append(('ungrant', a[0]))
            ),
            patch.object(
                p,
                'provision',
                side_effect=lambda args, **caps: self.calls.append(('updater',)) or HOST,
            ),
            # This host has no service that could see it (test_permissions.py).
            patch.object(
                p, 'repair_seen', side_effect=lambda settings: self.calls.append(('seen',)) or True
            ),
            patch.object(source_install, 'source', side_effect=lambda args: self.install(args)),
            patch.object(terminal_setup, 'assess', side_effect=self.repair),
            patch.object(terminal_setup, 'apply', side_effect=apply),
            patch.object(consent, 'terminal', side_effect=self.terminal),
        ]
        for item in patches:
            item.start()
        try:
            out = io.StringIO()
            with patch('sys.stdout', out), patch('sys.stderr', out):
                status = m.main()
            self.registered = command.load()
            self.launcher = (self.command_home / 'bin' / 'electerm-captcha').is_file()
        finally:
            for item in reversed(patches):
                item.stop()
            home.cleanup()
        self.output = out.getvalue()
        self.shown = self.writer.getvalue()
        return status


UPGRADE = ('source', 'upgrade', '--online-update', '--web-repair')


class SinglePlanTests(unittest.TestCase):
    def test_everything_is_confirmed_once_and_runs_in_order(self):
        s = Session('y\n')
        self.assertEqual(s.run(*UPGRADE), 0)
        self.assertEqual(s.prompts, 1)
        self.assertEqual(s.shown.count('(y/N)'), 1)
        for text in ('CAPTCHA Plus v0.8.0', 'systemctl stop|start', 'root-owned helper'):
            self.assertIn(text, s.shown)
        # The new stop/start rule goes in before the extension's restart proves it.
        self.assertEqual(
            [c for c in s.calls if c[0] != 'repair-assess'],
            [
                ('grant', 'deployer'),
                ('extension',),
                ('updater',),
                ('repair-apply', 'authorize'),
                # Done only when the service itself reports the permission.
                ('seen',),
            ],
        )
        self.assertIn('== 结果 / Result ==', s.output)
        # The management command is part of the same plan and confirmation.
        self.assertIn('management command electerm-captcha', s.shown)
        self.assertTrue(s.launcher)
        self.assertEqual(
            [(e['kind'], e['path'], e['unit']) for e in s.registered],
            [('source', str(HOST), 'electerm-web.service')],
        )
        self.assertIn('Open the management menu at any time: electerm-captcha', s.output)

    def test_any_other_answer_or_closed_input_changes_nothing(self):
        for answer in ('n\n', '\n', 'yes please\n', ''):
            with self.subTest(answer=answer):
                s = Session(answer)
                self.assertEqual(s.run(*UPGRADE), 1)
                self.assertEqual(s.prompts, 1)
                self.assertEqual([c for c in s.calls if c[0] != 'repair-assess'], [])
                self.assertIn('nothing was changed', s.output)

    def test_without_a_terminal_nothing_is_changed(self):
        s = Session('y\n')
        s.terminal = lambda: None
        self.assertEqual(s.run(*UPGRADE), 1)
        self.assertEqual([c for c in s.calls if c[0] != 'repair-assess'], [])
        self.assertIn('No terminal to confirm on', s.output)
        self.assertFalse(s.launcher)
        self.assertEqual(s.registered, [])

    def test_yes_flag_accepts_the_displayed_plan(self):
        s = Session('')
        self.assertEqual(s.run(*UPGRADE, '--yes'), 0)
        self.assertEqual(s.prompts, 0)
        self.assertIn('Accepted with --yes', s.output)
        self.assertIn(('grant', 'deployer'), s.calls)

    def test_reused_permissions_still_confirm_the_upgrade_once(self):
        s = Session('y\n', updater_state='present', repair_kind='reuse')
        self.assertEqual(s.run(*UPGRADE), 0)
        self.assertEqual(s.prompts, 1)
        self.assertNotIn(('grant', 'deployer'), s.calls)
        self.assertIn('沿用已有授权 / Existing permissions reused', s.shown)

    def test_unattended_update_asks_nothing_and_grants_nothing(self):
        s = Session('', env={'CAPTCHA_PLUS_NONINTERACTIVE': '1'})
        self.assertEqual(s.run(*UPGRADE), 0)
        self.assertEqual(s.prompts, 0)
        self.assertNotIn(('grant', 'deployer'), s.calls)
        self.assertNotIn(('repair-apply', 'authorize'), s.calls)
        self.assertIn(('extension',), s.calls)
        # The update worker never installs the management command.
        self.assertFalse(s.launcher)
        self.assertNotIn('management command', s.output)

    def test_a_host_that_changed_after_the_plan_stops_the_run(self):
        s = Session('y\n')
        kinds = iter(('authorize', 'migrate'))
        original = s.repair

        def drifting(*args, **kwargs):
            s.repair_kind = next(kinds)
            return original(*args, **kwargs)

        s.repair = drifting
        self.assertEqual(s.run(*UPGRADE), 1)
        self.assertIn('The host changed after the plan was accepted', s.output)
        self.assertNotIn(('repair-apply', 'migrate'), s.calls)

    def test_a_failed_install_removes_the_new_grant(self):
        def fail(args):
            raise common.InstallError('fixture', 'health-check-failed')

        s = Session('y\n', install=fail)
        self.assertEqual(s.run(*UPGRADE), 4)
        self.assertEqual(s.calls[-1], ('ungrant', 'deployer'))
        self.assertIn('removed again because the installation failed', s.output)

    def test_no_web_repair_leaves_repair_out_of_the_plan(self):
        s = Session('y\n')
        self.assertEqual(s.run(*UPGRADE, '--no-web-repair'), 0)
        self.assertNotIn('root-owned helper', s.shown)
        self.assertFalse([c for c in s.calls if c[0].startswith('repair')])

    def test_status_never_asks(self):
        s = Session('')
        self.assertEqual(s.run('source', 'status'), 0)
        self.assertEqual(s.calls, [('extension',)])
        self.assertEqual(s.prompts, 0)


class ApprovedTests(unittest.TestCase):
    def setUp(self):
        consent.reset()

    def tearDown(self):
        consent.reset()

    def test_operation_outside_the_accepted_plan_is_not_performed(self):
        plan = consent.Plan('t')
        plan.need('a', {'x': 1}, 'install', 'a')
        with patch('sys.stdout', io.StringIO()):
            consent.accept(plan, assume_yes=True)
        self.assertTrue(consent.approved('a', {'x': 1}, lambda plan: None))
        self.assertFalse(consent.approved('b', {'x': 1}, lambda plan: None))

    def test_changed_facts_raise(self):
        plan = consent.Plan('t')
        plan.need('a', {'x': 1}, 'install', 'a')
        with patch('sys.stdout', io.StringIO()):
            consent.accept(plan, assume_yes=True)
        with self.assertRaises(consent.PlanChanged):
            consent.approved('a', {'x': 2}, lambda plan: None)

    def test_plan_without_changes_is_shown_without_a_question(self):
        plan = consent.Plan('t')
        plan.note('reuse', 'kept')
        with patch.object(consent, 'terminal') as terminal, patch('sys.stdout', io.StringIO()):
            self.assertTrue(consent.accept(plan))
        terminal.assert_not_called()


if __name__ == '__main__':
    unittest.main()
