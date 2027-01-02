"""An installer run on the terminal: stages and results; the rest in the log."""

import contextlib
import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import install  # noqa: E402
from manager import common, consent, progress, report  # noqa: E402

# As npm, the build, visudo, systemd and Docker write.
NOISE = """printf 'npm notice New major version\\nadded 164 packages\\n> build\\n'
printf '/etc/sudoers.d/x: parsed OK\\n'; printf 'Created symlink /etc/x\\n Container web Recreated\\n' >&2"""
FOREIGN = re.compile(r'npm |^> |parsed OK|Created symlink|Container|added \d+', re.M)


class Run(unittest.TestCase):
    def main(self, action, *options, env=None):
        """(exit status, what the terminal shows, the operation log) of a run."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        argv = ['install.py', 'source', 'upgrade', '--host', '/srv/h', *options]
        out = io.StringIO()
        env = {'CAPTCHA_PLUS_LANG': 'en', **(env or {})}
        with patch.object(install, 'handler', lambda args: action), patch.object(
            install.command, 'STATE', self.state
        ), patch.object(sys, 'argv', argv), patch.dict('os.environ', env):
            for name in ('CAPTCHA_PLUS_VERBOSE', 'CAPTCHA_PLUS_NONINTERACTIVE'):
                if name not in env:
                    os.environ.pop(name, None)
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = install.main()
        logs = sorted((self.state / 'logs').glob('*')) if (self.state / 'logs').is_dir() else []
        for log in logs:
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertFalse(progress.active())
        return code, out.getvalue(), ''.join(log.read_text() for log in logs)

    def test_each_language_has_its_own_duration(self):
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': ''}):
            self.assertEqual(
                progress.lasting('用时 ', 'done in ', 125), '用时 2 分 5 秒 / done in 2 min 5 s'
            )
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': 'zh'}):
            self.assertEqual(progress.lasting('用时 ', 'done in ', 5), '用时 5 秒')

    def test_a_normal_run_shows_stages_and_the_result_only(self):
        def action(args):
            report.stage('requirements')
            self.assertEqual(common.run('echo', 'data', capture=True), 'data\n')
            report.stage('prepare')
            common.run('sh', '-c', NOISE)
            report.stage('prepare')
            report.stage('switch')
            self.assertTrue(common.succeeds('sh', '-c', NOISE))
            report.record('done', '核心 / Core')

        code, shown, log = self.main(action)
        self.assertEqual(code, 0)
        self.assertIsNone(FOREIGN.search(shown), shown)
        self.assertEqual(shown.count('==> '), 3)
        self.assertEqual(shown.count('done in 0 s'), 3)
        self.assertIn('==> Downloading, verifying and building the release', shown)
        self.assertIn('[Success]', shown)
        self.assertIn('Total time: 0 s', shown)
        self.assertIn(f'Operation log: {self.state}/logs/', shown)
        # Everything is in the log, also what the terminal showed.
        for text in ('added 164 packages', 'Created symlink', '==> Switching', '[Success]'):
            self.assertIn(text, log)
        self.assertEqual(log.count('\nadded 164 packages\n'), 2)

    def test_a_failure_shows_its_stage_and_the_last_lines_without_secrets(self):
        def action(args):
            report.stage('prepare')
            common.succeeds('sh', '-c', 'echo tolerated >&2; exit 3')
            common.run(
                'sh',
                '-c',
                "seq 40 | sed s/^/line-/; echo SERVER_PASS=hunter2; echo 'npm error missing' >&2; exit 7",
            )

        code, shown, log = self.main(action)
        self.assertEqual(code, 1)
        self.assertIn('not completed, after 0 s', shown)
        self.assertIn('Failure stage: Downloading, verifying and building the release', shown)
        self.assertIn('Reason: seq failed (exit status 7)', shown)
        self.assertIn('    | npm error missing', shown)
        self.assertIn('    | line-40', shown)
        self.assertNotIn('line-20\n', shown)
        self.assertNotIn('tolerated', shown)
        for text in (shown, log):
            self.assertNotIn('hunter2', text)
        self.assertIn('line-20\n', log)

        def another(args):
            report.stage('prepare')
            common.succeeds('sh', '-c', 'echo tolerated >&2; exit 3')
            raise common.InstallError('Install first.')

        code, shown, _ = self.main(another)
        self.assertNotIn('Last output', shown)
        self.assertNotIn('tolerated', shown)

    def test_captured_data_is_never_logged(self):
        def action(args):
            report.stage('requirements')
            text = common.run(
                'sh', '-c', 'echo plain-container-value; echo warned >&2', capture=True
            )
            self.assertEqual(text, 'plain-container-value\n')

        _, shown, log = self.main(action)
        self.assertNotIn('warned', shown)
        self.assertIn('\nwarned\n', log)
        self.assertNotIn('\nplain-container-value\n', log)

    def test_verbose_and_unattended_runs_write_where_they_did(self):
        def action(args):
            report.stage('prepare')
            self.assertFalse(progress.quiet())
            subprocess_run.append(common.run('true'))

        subprocess_run = []
        _, shown, _ = self.main(action, '--verbose')
        self.assertIn('+ true', shown)
        self.assertIn('==> Downloading', shown)
        _, shown, log = self.main(action, env={'CAPTCHA_PLUS_NONINTERACTIVE': '1'})
        self.assertNotIn('==>', shown)
        self.assertEqual((log, len(subprocess_run)), ('', 2))

    def test_a_long_wait_says_that_it_goes_on_and_a_question_is_not_counted(self):
        clock = [1000.0]

        def action(args):
            report.stage('switch')
            for passed in (5, 6, 25, 30, 61):
                clock[0] += passed
                progress.tick()
            plan = consent.Plan('x')
            plan.need('k', {}, 'install', 'a')

            class Tty(io.StringIO):
                def readline(self):
                    clock[0] += 500
                    self.asked = progress.quiet()
                    return 'y\n'

            tty = self.tty = Tty()
            self.assertTrue(consent.accept(plan, tty=tty))
            self.assertFalse(tty.asked)
            self.assertTrue(progress.quiet())
            report.stage('verify')
            progress.tick()
            report.record('done', '核心 / Core')

        with patch.object(progress.time, 'monotonic', lambda: clock[0]):
            code, shown, _ = self.main(action)
        self.assertEqual(code, 0, shown)
        self.assertEqual(
            re.findall(r'still working, (.*)', shown), ['11 s', '36 s', '1 min 6 s', '2 min 7 s']
        )
        # Before the question, on the terminal itself: through the menu this
        # line would come after it.
        self.assertIn('done in 2 min 7 s\n\n== x ==', self.tty.getvalue())
        self.assertIn('Total time: 2 min 7 s', shown)

    def test_ctrl_c_ends_the_program_and_is_reported(self):
        def action(args):
            report.stage('prepare')
            subprocess.Popen(['sh', '-c', f'sleep 0.3; kill -INT {os.getpid()}'])
            common.run('sleep', '30')

        before = signal.getsignal(signal.SIGINT)
        code, shown, _ = self.main(action)
        self.assertEqual(code, install.EXIT_INTERRUPTED)
        self.assertIn('not completed, after', shown)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)
        self.assertEqual(subprocess.run(['pgrep', '-P', str(os.getpid()), 'sleep']).returncode, 1)

    def test_a_cancelled_run_leaves_no_log_and_no_directory(self):
        def cancel(args):
            report.stage('requirements')
            common.run('echo', 'a check')
            return False

        def interrupt(args):
            report.stage('requirements')
            os.kill(os.getpid(), signal.SIGINT)

        for action, expected in ((cancel, 1), (interrupt, install.EXIT_INTERRUPTED)):
            code, shown, log = self.main(action)
            self.assertEqual((code, log), (expected, ''))
            self.assertEqual(list(self.state.iterdir()), [])
            self.assertNotIn('Operation log', shown)

    def test_a_cancelled_run_keeps_earlier_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            logs = Path(folder) / 'logs'
            logs.mkdir()
            (logs / 'earlier.log').write_text('x')
            progress.start(logs, 'upgrade')
            progress.discard()
            progress.stop()
            self.assertEqual([p.name for p in logs.iterdir()], ['earlier.log'])

    def test_the_menu_and_its_installer_share_one_log(self):
        def action(args):
            report.stage('prepare')
            common.run('echo', 'from the program')
            report.record('done', '核心 / Core')

        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'menu.log'
            with open(log, 'a', buffering=1) as menu:
                menu.write('$ install.sh source upgrade\n')
                env = {'CAPTCHA_PLUS_LOG': str(log), 'CAPTCHA_PLUS_LOG_APPEND': '1'}
                _, shown, own = self.main(action, env=env)
                menu.write('exit 0\n')
            text = log.read_text()
        self.assertEqual(own, '')
        self.assertTrue(text.startswith('$ install.sh source upgrade\n'))
        self.assertIn('from the program\n', text)
        self.assertTrue(text.endswith('exit 0\n'))
        self.assertIn('Operation log: ' + str(log), shown)
        # A menu of an earlier release does not append: the run keeps its own.
        _, shown, own = self.main(action, env={'CAPTCHA_PLUS_LOG': str(log)})
        self.assertIn('from the program', own)


class BeforeAQuestion(unittest.TestCase):
    """progress.drained: a question that goes to the terminal itself does not
    overtake a line that is still in a pipe."""

    def pipe(self, reads):
        seen = []
        out, into = os.pipe()

        def reader():
            for wait in reads:
                time.sleep(wait)
                data = os.read(out, 65536)
                if not data:
                    return
                seen.append((data, time.monotonic()))

        thread = threading.Thread(target=reader, daemon=True)
        with os.fdopen(into, 'w') as stream, patch.object(progress.sys, 'stdout', stream):
            thread.start()
            print('a late line')
            progress.drained(limit=1)
            after = time.monotonic()
        thread.join(3)
        os.close(out)
        return seen, after

    def test_it_waits_for_the_reader(self):
        ((data, at), *_), after = self.pipe([0.4, 0])
        self.assertEqual(data, b'a late line\n')
        self.assertLess(at, after)

    def test_and_not_for_ever(self):
        begin = time.monotonic()
        _, after = self.pipe([2.5, 0])
        self.assertLess(after - begin, 2)


if __name__ == '__main__':
    unittest.main()
