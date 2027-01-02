"""The line a confirmation is typed on: the question stands there, the cursor
after it, and nothing else arrives until the answer.

An installer run is started by a menu, or through another program, which reads
its standard output and passes it on, while the question goes to the terminal
itself. In v0.16.0 the last line of the check before it ("done in 0 s") could
arrive after the question and stand where the answer was typed. The real
install.py runs here on the host of fake_host.py, behind a program that passes
every line on late.
"""

import fcntl
import os
import pty
import re
import select
import struct
import sys
import termios
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'test'))

from fake_host import Host, store  # noqa: E402

LATE = 0.5
# What stands between the installer and the terminal, and is slow. Ctrl+C
# reaches both; it reads on, as the menu does (tui.Menu.follow).
MENU = f"""import subprocess, sys, time
p = subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
while True:
    try:
        line = p.stdout.readline()
        if not line:
            break
        time.sleep({LATE})
        sys.stdout.buffer.write(line)
        sys.stdout.flush()
    except KeyboardInterrupt:
        pass
sys.exit(p.wait())
"""
QUESTION = {
    'zh': '执行以上全部操作？输入 y 确认，其他任意输入取消。(y/N): ',
    'en': 'Apply everything above? Type y to continue; anything else cancels. (y/N): ',
}
WORD = {'zh': '确认执行以上全部操作，请输入 UNINSTALL；其他任意输入取消：'}


def exit_code(status):
    """os.waitstatus_to_exitcode() of Python 3.9; the installer also runs on 3.8."""
    return os.WEXITSTATUS(status) if os.WIFEXITED(status) else -os.WTERMSIG(status)


class ConfirmationLine(unittest.TestCase):
    def setUp(self):
        # What arrives late, and when, is what is tested here.
        self.host = Host(self, quick=False)
        self.path, settings = self.host.compose('one', ['web'])
        self.settings = settings['web']
        self.source, _ = self.host.source('src/electerm-web', 'electerm-web.service')
        runtime = self.path.parent / '.captcha-plus-web/extension/.runtime'
        runtime.mkdir()
        (runtime / 'tianai-enabled').touch()
        self.host.calls()

    def docker(self, action, *more):
        return ['docker', action, '--compose-file', str(self.path), '--service', 'web', '--project-name', 'one', *more]  # fmt: skip

    def of_source(self, action, *more):
        return ['source', action, '--host', str(self.source), '--systemd', 'electerm-web.service', *more]  # fmt: skip

    def ask(
        self, args, answer, lang='zh', question=None, slowly=True, columns=80, late=True, early=b''
    ):
        """(exit code, transcript). The answer is typed at once, or after a
        silence in which everything that was still on its way has arrived."""
        question = question or QUESTION[lang]
        command = [sys.executable, str(ROOT / 'scripts/install.py'), *args]
        if late:
            command = [sys.executable, '-c', MENU, *command]
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.host.root)
            os.execvpe(command[0], command, {**self.host.env, 'CAPTCHA_PLUS_LANG': lang})
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 24, columns, 0, 0))
        os.write(fd, early)
        text, asked, deadline = '', None, time.monotonic() + 60
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                text += data.decode('utf8', 'replace')
            if asked is None and question in text:
                asked = time.monotonic()
            if asked and time.monotonic() - asked > (4 * LATE if slowly else 0):
                # Everything the terminal was sent ends with the question.
                self.assertTrue(text.endswith(question), text[-300:])
                asked = 0
                os.write(fd, answer)
        os.close(fd)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(asked, 0, text)
        self.assertEqual(text.count(question), 1)
        return exit_code(status), text.replace('\r\n', '\n')

    def test_every_answer_is_typed_right_after_the_question(self):
        for lang in ('zh', 'en'):
            for typed, accepted in (
                (b'y\n', True),
                (b'Y\n', True),
                (b'n\n', False),
                (b'N\n', False),
                (b'\n', False),
                (b'x\n', False),
            ):
                with self.subTest(lang=lang, typed=typed):
                    code, text = self.ask(self.docker('restart'), typed, lang)
                    self.assertIn(QUESTION[lang] + typed.decode(), text)
                    self.assertEqual((code, len(self.host.calls())), (0, 1) if accepted else (1, 0))
        # Answered at once, and again and again.
        for _ in range(3):
            _, text = self.ask(self.docker('restart'), b'n\n', slowly=False)
            self.assertIn(QUESTION['zh'] + 'n\n', text)
        self.assertEqual(self.host.calls(), [])

    def test_the_check_is_over_and_said_to_be_before_the_plan(self):
        _, text = self.ask(self.docker('restart'), b'n\n')
        before = text.split(QUESTION['zh'])[0]
        self.assertRegex(
            before, r'==> 条件检查\n    条件检查完成，用时 \d+ 秒\n\n== 执行计划：重启 ==\n'
        )
        after = text.split(QUESTION['zh'])[1]
        self.assertNotIn('条件检查', after)
        self.assertNotIn('用时', after.split('== ')[0])

    def test_upgrade_component_authorization_and_removal(self):
        for args, question in (
            (self.docker('upgrade'), None),
            (self.docker('remove-tianai'), None),
            (self.docker('restart'), None),
            (self.of_source('upgrade'), None),
            (self.docker('authorize-update'), None),
            (self.of_source('restart'), None),
            (self.docker('uninstall'), WORD['zh']),
        ):
            with self.subTest(args=args[:2]):
                before = store(self.settings)
                code, text = self.ask(args, b'n\n', question=question)
                self.assertEqual(code, 1, text)
                self.assertIn('已取消，未做任何更改', text)
                self.assertEqual((self.host.calls(), store(self.settings)), ([], before))

    def test_keys_pressed_while_it_works_do_not_answer(self):
        # Before the plan was there nobody can have accepted it, and an Enter
        # out of impatience does not cancel it either.
        for early in (b'y\n', b'\n\n'):
            _, text = self.ask(self.docker('restart'), b'n\n', early=early)
            self.assertIn(QUESTION['zh'] + 'n\n', text)
            self.assertEqual(self.host.calls(), [])
        code, _ = self.ask(self.docker('restart'), b'y\n', early=b'n\n')
        self.assertEqual((code, len(self.host.calls())), (0, 1))

    def test_output_that_goes_to_a_file(self):
        for redirect in ('> out.txt 2>&1', '2>&1 | tee out.txt > /dev/null'):
            command = ' '.join(
                [sys.executable, str(ROOT / 'scripts/install.py'), *self.docker('restart')]
            )
            pid, fd = pty.fork()
            if pid == 0:
                os.chdir(self.host.root)
                env = {**self.host.env, 'CAPTCHA_PLUS_LANG': 'zh'}
                os.execvpe('bash', ['bash', '-o', 'pipefail', '-c', f'{command} {redirect}'], env)
            text, answered = '', False
            while True:
                try:
                    text += os.read(fd, 65536).decode('utf8', 'replace')
                except OSError:
                    break
                if QUESTION['zh'] in text and not answered:
                    answered = True
                    os.write(fd, b'y\n')
            os.close(fd)
            self.assertEqual(exit_code(os.waitpid(pid, 0)[1]), 0, text)
            self.assertIn(QUESTION['zh'] + 'y', text)
            self.assertEqual(len(self.host.calls()), 1)
            self.assertNotIn(QUESTION['zh'], (self.host.root / 'out.txt').read_text())

    def test_a_narrow_terminal(self):
        for columns in (40, 24):
            _, text = self.ask(self.docker('restart'), b'n\n', columns=columns)
            self.assertIn(QUESTION['zh'] + 'n\n', text)

    def test_nothing_happens_without_an_answer(self):
        # Closed input, and Ctrl+C at the question.
        for typed, code in ((b'\x04', 1), (b'\x03', 130)):
            got, text = self.ask(self.docker('restart'), typed)
            self.assertEqual(got, code, text)
            self.assertIn('未做任何更改', text)
        self.assertEqual(self.host.calls(), [])
        # Nobody can be asked: the plan is shown, and that is all.
        code, text = self.host.run(*self.docker('restart'), program='scripts/install.py')
        self.assertEqual((code, self.host.calls()), (1, []))
        self.assertTrue(re.search(r'No terminal to confirm on; nothing was changed', text), text)

    def test_started_from_a_terminal_directly(self):
        _, text = self.ask(self.docker('restart'), b'n\n', late=False)
        self.assertEqual(text.count('==> 条件检查'), 1)
        self.assertIn(QUESTION['zh'] + 'n\n', text)

    def test_the_operation_log_keeps_every_line(self):
        _, text = self.ask(self.docker('restart'), b'y\n')
        (log,) = (self.host.root / 'home/.local/state/electerm-captcha-plus/logs').glob('*-restart.log')  # fmt: skip
        for line in ('==> 条件检查\n', '==> 切换扩展并重启服务\n'):
            self.assertEqual(log.read_text().count(line), 1)
            self.assertEqual(text.count(line), 1)


if __name__ == '__main__':
    unittest.main()
