"""One verified result per operation, and what counts as a verified rollback."""

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import install  # noqa: E402
from manager import (  # noqa: E402
    backups,
    common,
    consent,
    lang,
    messages,
    preflight,
    report,
    results,
)


class Deployment:
    """A deployment whose state a test sets."""

    kind, unit, service, path = 'source', 'x.service', None, Path('/srv/h')

    def __init__(self, version='0.14.1', answers='loaded', registered=True):
        self.version, self.answer, self.known = version, answers, registered

    def installed(self):
        return self.version

    def registered(self):
        return self.known

    def answers(self, listener=None):
        return self.answer

    def state(self):
        return 'active' if self.answer != 'unreachable' else 'failed'


class Clean(unittest.TestCase):
    def setUp(self):
        for module in (report, consent):
            module.reset()
            self.addCleanup(module.reset)
        p = patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'})
        p.start()
        self.addCleanup(p.stop)


class Outcomes(Clean):
    def test_success_partial_failure_and_cancelled(self):
        report.record('done', '核心 / Core')
        self.assertEqual(report.status(), 'success')
        self.assertIn('[Success] All requested operations completed', report.render())
        report.record('failed', 'Nginx 修复授权 / Nginx repair permission', '没有站点 / no site')
        text = report.render()
        self.assertIn('[Partial Success]', text)
        self.assertIn('[Failed] Nginx repair permission: no site', text)
        report.stage('verify')
        report.fail('it broke', 'verified', 'v0.14.1', 'Running')
        text = report.render()
        for line in (
            '[Failed] The operation did not complete',
            'Failure stage: Service startup verification',
            'Reason: it broke',
            'Rollback status: Verified: the previous deployment is back',
            'Current running version: v0.14.1',
            'Current service state: Running',
        ):
            self.assertIn(line, text)
        report.reset()
        report.cancel()
        self.assertEqual(report.status(), 'cancelled')

    def test_the_menu_gets_the_same_result(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'result'
            report.record('failed', '甲 / A', '乙 / B')
            report.write(path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            data = json.loads(path.read_text())
        self.assertEqual(data['status'], 'partial')
        self.assertEqual(data['entries'], [{'outcome': 'failed', 'text': 'A', 'reason': 'B'}])

    def test_chinese_results_have_no_english_labels(self):
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'zh'}):
            report.record('done', '核心扩展 / Core extension')
            report.stage('switch')
            report.fail('原因', 'failed', None, None)
            text = report.render()
        for word in ('Result', 'Failed', 'Done', 'Reason', 'Rollback', 'Core'):
            self.assertNotIn(word, text)


class Rollback(Clean):
    def fail(self, target, before, touched=True):
        report.stage('verify')
        with self.assertRaises(common.InstallError), results.watched(target, before):
            if touched:
                report.touched()
            raise common.InstallError('broken', 'health-check-failed')
        return report._state['rollback']

    def test_verified_only_when_the_earlier_state_is_found_again(self):
        target = Deployment()
        before = results.snapshot(target)
        self.assertEqual(self.fail(target, before), 'verified')
        for change in (
            {'version': '0.14.2'},
            {'known': False},
            {'answer': 'not-loaded'},
            {'answer': 'unreachable'},
        ):
            broken = Deployment()
            for name, value in change.items():
                setattr(broken, name, value)
            with patch.object(results, 'WAIT_SECONDS', 0), patch.object(
                results, 'settled', lambda t, wanted, seconds=0: t.answers()
            ):
                self.assertEqual(self.fail(broken, before), 'failed', change)

    def test_nothing_touched_is_not_a_rollback(self):
        target = Deployment()
        self.assertEqual(
            self.fail(target, results.snapshot(target), touched=False), 'not-applicable'
        )

    def test_a_service_that_needs_a_moment_is_waited_for(self):
        target = Deployment()
        answers = iter(['unreachable', 'unreachable', 'loaded'])
        target.answers = lambda listener=None: next(answers)
        with patch.object(results.time, 'sleep', lambda s: None):
            self.assertEqual(results.settled(target, 'loaded', 30), 'loaded')

    def test_the_running_version_and_state_are_the_detected_ones(self):
        target = Deployment()
        before = results.snapshot(target)
        target.version = '0.14.0'
        target.answer = 'unreachable'
        with patch.object(results, 'settled', lambda t, wanted, seconds=0: t.answers()):
            self.fail(target, before)
        self.assertEqual(report._state['version'], 'v0.14.0')
        self.assertIn('Failed', report._state['service'])


class Setup(Clean):
    """install.apply_setup: backup, permissions, switch, result."""

    def apply(self, fail=None, installed='0.14.1', reason='before-upgrade'):
        calls = []

        class Permissions:
            def before(self):
                calls.append('grant')

            def undo(self):
                calls.append('ungrant')

            def apply(self):
                calls.append('permissions')

        def switch(args):
            calls.append('switch')
            report.touched()
            if fail:
                raise fail
            args.retired, args.healthy = Path('/srv/retired'), True

        args = SimpleNamespace(mode='source', action='upgrade', version='v0.14.2')
        target = Deployment()
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (install.source_install, 'source', switch),
                (backups, 'create', lambda t, r, copy_extension: calls.append('backup ' + r) or {'id': 'b1'}),
                (backups, 'retire', lambda t, i, path: calls.append(f'retire {i} {path}')),
                (backups, 'discard', lambda t, i: calls.append('discard ' + i)),
                (backups, 'prune', lambda t, keep=None: calls.append('prune')),
                (results, 'deployment_facts', lambda t: calls.append('facts')),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            try:
                install.apply_setup(
                    args, target, installed, None, Permissions(), reason,
                    {'version': '0.14.1', 'registered': True, 'answers': 'loaded'},
                )  # fmt: skip
            except common.InstallError:
                calls.append('raised')
        return calls

    def test_the_backup_comes_first_and_is_completed_by_the_replaced_copy(self):
        self.assertEqual(
            self.apply(),
            [
                'backup before-upgrade', 'grant', 'switch', 'retire b1 /srv/retired', 'prune',
                'permissions', 'facts',
            ],
        )  # fmt: skip
        self.assertEqual(report.status(), 'success')
        self.assertIn('upgraded from v0.14.1', report.render())

    def test_a_failed_switch_withdraws_what_the_run_granted(self):
        calls = self.apply(common.InstallError('no', 'health-check-failed'))
        self.assertEqual(
            calls, ['backup before-upgrade', 'grant', 'switch', 'ungrant', 'discard b1', 'raised']
        )
        self.assertEqual(report.status(), 'failed')
        self.assertEqual(report._state['rollback'], 'verified')

    def test_a_backup_that_fails_stops_before_any_change(self):
        with patch.object(backups, 'create', side_effect=common.InstallError('disk full')):
            args = SimpleNamespace(mode='source', action='upgrade', version='v0.14.2')
            permissions = SimpleNamespace(before=lambda: self.fail('granted'))
            with self.assertRaises(common.InstallError):
                install.apply_setup(
                    args, Deployment(), '0.14.1', None, permissions, 'before-upgrade',
                    results.snapshot(Deployment()),
                )  # fmt: skip
        self.assertEqual(report._state['rollback'], 'not-applicable')
        self.assertEqual(report._state['stage'], 'backup')

    def test_a_repaired_site_keeps_every_remark(self):
        # One site can have both: neither replaces the other.
        from proxy_repair import terminal_setup

        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}):
            terminal_setup.record_result(
                {
                    'untrusted': ['a.example'],
                    'ignored': [
                        ('a.example', '/etc/nginx/b.conf:1'),
                        ('a.example', '/etc/nginx/c.conf:2'),
                    ],
                    'verified': ['a.example'],
                    'refused': [('b.example', 'proxy-proof-failed')],
                }
            )
            shown = report.render()
        for text in ('not one this host trusts', 'b.conf:1', 'c.conf:2', 'Verified over HTTPS'):
            self.assertIn(text, shown)
        self.assertEqual(report.status(), 'partial')

    def test_a_reason_is_shown_in_the_chosen_language(self):
        report.record('failed', '宿主任务服务 / Host task service', 'Install first.')
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'zh'}):
            shown = report.render()
        self.assertIn(messages.text('Install first.', 'zh'), shown)
        self.assertNotIn('Install first.', shown)
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}):
            self.assertIn('Host task service: Install first.', report.render())

    def test_plan_titles_name_the_operation(self):
        args = SimpleNamespace(mode='docker', action='upgrade', version='v0.14.1')
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': ''}):
            self.assertIn('rollback', install.plan_title(args, '0.14.2'))
            self.assertIn('回滚计划', install.plan_title(args, '0.14.2'))
            self.assertIn('升级计划', install.plan_title(args, '0.14.0'))
            self.assertIn('完整安装计划', install.plan_title(args, None))
        self.assertFalse(preflight.downgrade(args, None))


class Interruption(Clean):
    """Ctrl+C rolls back like any failure, and is not reported as anything else."""

    def main(self, action):
        out = io.StringIO()
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        with patch.object(install, 'handler', lambda args: action), patch.object(
            install.command, 'STATE', Path(state.name)
        ), patch.object(
            sys, 'argv', ['install.py', 'source', 'upgrade', '--host', '/srv/h']
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return install.main(), out.getvalue()

    def test_a_changed_deployment_is_rolled_back_and_verified(self):
        target = Deployment()
        rolled = []

        def action(args):
            with results.watched(target, results.snapshot(target)):
                report.touched()
                try:
                    os.kill(os.getpid(), signal.SIGINT)
                    self.fail('not interrupted')
                finally:
                    # A second Ctrl+C must not stop the rollback, nor its programs.
                    os.kill(os.getpid(), signal.SIGINT)
                    subprocess.run(['sh', '-c', 'kill -INT $$; true'], check=True)
                    rolled.append(True)

        code, text = self.main(action)
        self.assertEqual((code, rolled), (130, [True]))
        self.assertIn('[Failed] The operation did not complete', text)
        self.assertIn('Interrupted with Ctrl+C', text)
        self.assertIn('Verified: the previous deployment is back', text)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_nothing_changed_is_cancelled(self):
        def action(args):
            raise KeyboardInterrupt

        self.assertEqual(self.main(action)[0], 130)
        self.assertEqual(report.status(), 'cancelled')


class Words(Clean):
    def answer(self, text, word):
        class Tty:
            def __init__(self):
                self.out = io.StringIO()
                self.write, self.flush = self.out.write, self.out.flush

            def readline(self):
                return text

        plan = consent.Plan('t')
        plan.need('a', {}, 'remove', 'x')
        tty = Tty()
        with contextlib.redirect_stdout(io.StringIO()):
            return consent.accept(plan, tty=tty, word=word), tty.out.getvalue()

    def test_removals_need_their_exact_word_once(self):
        for word in ('UNINSTALL', 'PURGE'):
            accepted, shown = self.answer(word + '\n', word)
            self.assertTrue(accepted)
            self.assertEqual(shown.count(f'type {word}'), 1)
            self.assertNotIn('(y/N)', shown)
            for other in ('y\n', 'yes\n', word.lower() + '\n', '\n', ''):
                self.assertFalse(self.answer(other, word)[0], other)

    def test_plain_plans_still_need_an_explicit_y(self):
        self.assertTrue(self.answer('y\n', None)[0])
        self.assertFalse(self.answer('\n', None)[0])


class Languages(Clean):
    def test_unset_language_keeps_both(self):
        with patch.dict('os.environ', clear=True):
            self.assertEqual(lang.t('甲', 'A'), '甲 / A')
            report.record('done', '甲 / A')
            self.assertIn('甲 / A', report.render())


if __name__ == '__main__':
    unittest.main()
