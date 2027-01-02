"""--captcha-status, --enable-captcha, --disable-captcha [--temporary] and
--restore-captcha: the real command, installer, scripts and settings stores, for
a Docker and a source deployment on the host of fake_host.py.
"""

import datetime
import json
import signal
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from fake_host import KEYS, Host, store  # noqa: E402
from manager import login_captcha  # noqa: E402

RUNTIME = Path(__file__).resolve().parents[1] / '.runtime' / 'jre'
SECRETS = [v for k, v in KEYS.items() if k.endswith(('SECRET_KEY', '_KEY')) and 'SITE' not in k]


class Parameters(unittest.TestCase):
    def setUp(self):
        self.host = Host(self)
        self.path, settings = self.host.compose('one', ['web'], origin='one.example.com')
        self.docker = settings['web']
        self.source_path, self.source = self.host.source('src/electerm-web', 'electerm-web.service')
        self.host.record('docker', self.path, 'web')
        self.host.record('source', self.source_path, unit='electerm-web.service')
        self.host.calls()

    def run_at(self, number, *args, lang='en', code=0):
        got, text = self.host.run(*args, '--deployment', str(number), '--lang', lang)
        self.assertEqual(got, code, text)
        for secret in SECRETS:
            self.assertNotIn(secret, text)
        return text

    def types(self, settings=None):
        return store(settings or self.docker)['value']['CAPTCHA_TYPE']

    def rest(self, settings=None):
        value = store(settings or self.docker)['value']
        return {k: v for k, v in value.items() if k != 'CAPTCHA_TYPE'}

    def test_off_on_and_back_on_both_kinds_of_deployment(self):
        for number, settings, name in ((1, self.docker, 'one-web-1'), (2, self.source, 'electerm-web.service')):  # fmt: skip
            other = self.source if number == 1 else self.docker
            rest, untouched = self.rest(settings), store(other)
            text = self.run_at(number, '--disable-captcha', 'turnstile', '--yes')
            self.assertEqual((self.types(settings), self.host.loaded(name)), ('hcaptcha', 'hcaptcha'))  # fmt: skip
            self.assertIn('Sign-in CAPTCHA now: Cloudflare Turnstile, hCaptcha', text)
            self.assertIn('the sign-in CAPTCHA becomes: hCaptcha', text)
            self.assertIn('Cloudflare Turnstile: no longer asked for at sign-in; the saved keys stay', text)  # fmt: skip
            self.assertIn('[Done] Check of the sign-in page: it asks for exactly these', text)
            self.assertEqual(self.host.calls(), ['start ' + name])
            # The order of the original choice, not of the changes.
            self.run_at(number, '--restore-captcha', '--yes')
            self.assertEqual(self.types(settings), 'turnstile,hcaptcha')
            self.run_at(number, '--enable-captcha', 'geetest', '--yes')
            self.assertEqual(self.host.loaded(name), 'turnstile,hcaptcha,geetest')
            self.assertEqual(self.host.calls(), ['start ' + name] * 2)
            # What is already so is said, without a question and a restart.
            for args, reason in (
                (('--enable-captcha', 'geetest'), 'it is already switched on; there is nothing to change'),
                (('--disable-captcha', 'image'), 'it is not switched on; there is nothing to change'),
            ):  # fmt: skip
                self.assertIn(reason, self.run_at(number, *args))
            self.run_at(number, '--restore-captcha', '--yes')
            text = self.run_at(number, '--restore-captcha')
            self.assertIn('has already been taken back; there is nothing to change', text)
            self.assertEqual(self.host.calls(), ['start ' + name])
            self.assertEqual(self.types(settings), 'turnstile,hcaptcha')
            self.assertEqual(self.rest(settings), rest)
            self.assertEqual(store(other), untouched)
        events = store(self.docker)['events']
        for event in ('captcha-host-disabled:turnstile', 'captcha-host-enabled:geetest', 'captcha-host-restored'):  # fmt: skip
            self.assertIn(event, events)

    def test_a_temporary_plan_for_several_with_one_confirmation(self):
        store(self.docker, {'CAPTCHA_TYPE': 'altcha,turnstile,image,hcaptcha'})
        code, text = self.host.terminal(
            '--disable-captcha', 'hcaptcha', '--disable-captcha', 'altcha', '--temporary', '45',
            '--lang', 'zh', answers=['1', 'y'],
        )  # fmt: skip
        self.assertEqual((code, self.types()), (0, 'turnstile,image'), text)
        self.assertEqual(text.count('输入 y 确认'), 1)
        self.assertIn('临时更改，45 分钟', text)
        self.assertRegex(text, r'临时更改：\S+ \S+ 自动恢复为 ALTCHA 工作量证明、Cloudflare Turnstile、字符验证码、hCaptcha')  # fmt: skip
        change = store(self.docker)['change']
        self.assertEqual((change['minutes'], change['expiresAt'] - change['at']), (45, 45 * 60000))
        self.assertEqual(change['providers'], ['hcaptcha', 'altcha'])
        self.assertRegex(change['by'], r'^[\w./-]+$')
        self.assertIsNone(store(self.source)['change'])
        status = self.run_at(1, '--captcha-status')
        self.assertRegex(
            status, r'Temporary change: .* switched off hCaptcha, ALTCHA proof of work'
        )
        self.assertRegex(status, r'ends at \S+ \S+ \(4\d min left\) and goes back to ALTCHA')
        self.assertRegex(status, r'hCaptcha \[hcaptcha\] +off for a limited time, completely')
        # Nothing on top of it; asking again for the same is no change.
        self.host.calls()
        for args in (('--enable-captcha', 'geetest'), ('--disable-captcha', 'image'), ('--disable-captcha', 'image', '--temporary', '5')):  # fmt: skip
            text = self.run_at(1, *args, '--yes', code=1)
            self.assertIn('A temporary CAPTCHA change is already in force', text)
        self.assertIn('Temporary change: ends by itself at', self.run_at(1, '--disable-captcha', 'altcha'))  # fmt: skip
        self.assertEqual(self.host.calls(), [])
        # The other deployment is independent of it.
        self.run_at(2, '--disable-captcha', 'turnstile', '--temporary', '5', '--yes')
        self.run_at(1, '--restore-captcha', '--yes')
        self.assertEqual(self.types(), 'altcha,turnstile,image,hcaptcha')
        self.assertEqual(self.types(self.source), 'hcaptcha')
        self.assertEqual(store(self.source)['change']['state'], 'active')

    def test_requests_that_make_no_sense_are_refused_before_anything_is_read(self):
        with self.host.changed() as world:
            world['compose'], world['units'] = {}, {}
        low, high = login_captcha.MINUTES
        for args, reason in (
            (('--disable-captcha', 'nobody'), 'Unknown CAPTCHA provider: nobody'),
            (('--enable-captcha', 'none'), 'Unknown CAPTCHA provider: none'),
            (('--disable-captcha', 'hcaptcha', '--disable-captcha', 'hcaptcha', '--temporary', '9'), 'given twice: hcaptcha'),
            (('--disable-captcha', 'hcaptcha', '--disable-captcha', 'turnstile'), 'add --temporary MINUTES'),
            (('--enable-captcha', 'image', '--enable-captcha', 'altcha'), 'One provider can be switched on at a time'),
            (('--enable-captcha', 'image', '--disable-captcha', 'altcha'), 'One operation at a time'),
            (('--captcha-status', '--restore-captcha'), 'One operation at a time'),
            (('restart', '--restore-captcha'), 'One operation at a time: --restore-captcha, restart'),
            (('--enable-captcha', 'image', '--temporary', '9'), 'with --disable-captcha only'),
            (('--temporary', '9'), 'with --disable-captcha only'),
            *((('--disable-captcha', 'image', '--temporary', m), f'from {low} to {high}') for m in ('0', str(low - 1), str(high + 1), '-5', '1.5', 'x', '')),
            (('--restore',), 'Usage: electerm-captcha'),
            (('--disable',), 'Usage: electerm-captcha'),
            (('enable-captcha',), 'Unknown command'),
        ):  # fmt: skip
            code, text = self.host.run(*args, '--lang', 'en', '--yes')
            self.assertEqual(code, 2, (args, text))
            self.assertIn(reason, text, args)
        self.assertEqual(self.host.calls(), [])
        # The bounds in the help are those the extension itself enforces.
        source = (Path(__file__).parents[1] / 'settings/captcha-change.js').read_text()
        self.assertIn(f'{{ min: {low}, max: {high} }}', source)
        code, text = self.host.run('help', '--lang', 'en')
        self.assertIn(f'off for {low} to {high} minutes', text)

    def test_what_cannot_work_is_refused_with_the_reason(self):
        before = store(self.docker)
        for args, reason in (
            (('--enable-captcha', 'recaptcha'), 'Google reCAPTCHA cannot be switched on: no credentials are saved. Enter and test it'),
            # (a checkout after `npm run setup` has the runtime)
            *([] if RUNTIME.exists() else [(('--enable-captcha', 'tianai'), 'Tianai CAPTCHA cannot be switched on: its runtime is not installed')]),
            (('--disable-captcha', 'turnstile', '--disable-captcha', 'hcaptcha', '--temporary', '5'), 'That would switch the last CAPTCHA of the sign-in off'),
        ):  # fmt: skip
            self.assertIn(reason, self.run_at(1, *args, '--yes', code=1))
        self.assertIn('no change from the terminal to take back', self.run_at(1, '--restore-captcha', '--yes'))  # fmt: skip
        store(self.docker, {'GEETEST_KEY': ''})
        text = self.run_at(1, '--enable-captcha', 'geetest', '--yes', code=1)
        self.assertIn('GEETEST_KEY missing', text)
        # Nobody confirmed it: without a terminal, and with "n".
        text = self.run_at(1, '--disable-captcha', 'turnstile', code=1)
        self.assertIn('No terminal to confirm on; nothing was changed', text)
        code, text = self.host.terminal('--disable-captcha', 'turnstile', '--lang', 'en', answers=['1', 'n'])  # fmt: skip
        self.assertEqual(code, 1)
        self.assertIn('Cancelled; nothing was changed', text)
        self.assertEqual(self.types(), before['value']['CAPTCHA_TYPE'])
        self.assertEqual(self.host.calls(), [])
        # A newer choice in the console is not replaced.
        self.run_at(1, '--disable-captcha', 'turnstile', '--yes')
        store(self.docker, {'CAPTCHA_TYPE': 'altcha'})
        text = self.run_at(1, '--restore-captcha', '--yes', code=1)
        self.assertIn('the newer choice stands and nothing was restored', text)
        self.assertEqual(self.types(), 'altcha')

    def test_settings_saved_while_the_question_is_open_win(self):
        def save(left):
            if left == 1:
                store(self.docker, {'ENABLE_LOGIN_IP_BAN': '1'})

        code, text = self.host.terminal(
            '--disable-captcha', 'turnstile', '--lang', 'en', answers=['1', 'y'], before=save
        )
        self.assertEqual(code, 1)
        self.assertIn('The security settings changed meanwhile; run this again', text)
        self.assertEqual((self.types(), self.host.calls()), ('turnstile,hcaptcha', []))

    def test_a_failure_puts_everything_back_and_says_what_was_checked(self):
        before = store(self.docker)['value']
        ask = ('--disable-captcha', 'turnstile', '--yes')
        # The service does not start with it, then does without it.
        self.host.fail('restart:1')
        text = self.run_at(1, *ask, code=1)
        self.assertIn('[Done] The previous sign-in CAPTCHAs are in force again: Cloudflare Turnstile, hCaptcha', text)  # fmt: skip
        self.assertIn('Rollback status: Verified: the previous deployment is back', text)
        self.assertEqual((store(self.docker)['value'], self.host.loaded('one-web-1')), (before, 'turnstile,hcaptcha'))  # fmt: skip
        self.assertEqual(store(self.docker)['change'], None)
        # The page asks for something else, or cannot be asked at all.
        self.host.fail(page='image')
        self.assertIn('does not offer the new CAPTCHA', self.run_at(1, *ask, code=1))
        self.host.fail('page')
        text = self.run_at(1, *ask, code=1)
        self.assertIn('could not be checked after the change', text)
        self.assertIn('not confirmed to be in force; run electerm-captcha --captcha-status', text)
        self.assertEqual(store(self.docker)['value'], before)
        # No backup, no change.
        self.host.calls()
        self.host.fail('check')
        self.run_at(1, *ask, code=1)
        self.assertEqual((store(self.docker)['value'], self.host.calls()), (before, []))
        # A container that no longer runs any script: the backup of a moment ago.
        self.host.fail('restart:1', 'script-undo')
        text = self.run_at(1, *ask, code=1)
        self.assertEqual((store(self.docker)['value'], self.host.loaded('one-web-1')), (before, 'turnstile,hcaptcha'))  # fmt: skip
        self.assertIn('are in force again', text)
        # Not even that: said, and never called a success.
        self.host.fail('restart')
        text = self.run_at(1, *ask, code=1)
        self.assertIn('Rollback status: Failed', text)
        self.assertNotIn('[Done] Sign-in CAPTCHA', text)
        self.assertEqual(store(self.docker)['value'], before)
        self.host.fail()
        self.run_at(1, *ask)
        self.assertEqual(self.host.loaded('one-web-1'), 'hcaptcha')

    def test_cut_off_after_writing_nothing_is_left_half_done(self):
        # The script's answer is lost: whether it wrote is looked up.
        self.host.fail('script-change:2')
        text = self.run_at(1, '--disable-captcha', 'turnstile', '--yes', code=1)
        self.assertIn('could not be read', text)
        self.assertEqual((self.types(), self.host.loaded('one-web-1')), ('turnstile,hcaptcha',) * 2)

    def test_emergency_recovery_ends_a_temporary_change(self):
        store(self.docker, {'CAPTCHA_TYPE': 'geetest,turnstile,hcaptcha'})
        self.run_at(1, '--disable-captcha', 'geetest', '--temporary', '30', '--yes')
        text = self.run_at(1, 'recover-captcha', 'hcaptcha', '--yes')
        self.assertIn('the temporary change in force ends with this: GeeTest GT4 will not come back', text)  # fmt: skip
        self.assertEqual(self.types(), 'turnstile,altcha')
        status = self.run_at(1, '--captcha-status')
        self.assertRegex(
            status, r'Last change from the terminal: .* replaced in an emergency hCaptcha'
        )

    def test_an_uninstallation_stops_when_a_temporary_change_does_not_end(self):
        self.run_at(1, '--disable-captcha', 'hcaptcha', '--temporary', '30', '--yes')
        self.run_at(2, '--disable-captcha', 'turnstile', '--temporary', '30', '--yes')
        other, compose = store(self.source), self.path.read_text()
        self.host.calls()
        for steps, words in (
            (['script-restore'], 'did not end'),
            (['script-restore:2'], 'did not end'),
            # Neither the script nor a copy can say what is in force.
            (['script-restore', 'script-inspect', 'summary:3', 'check'], 'cannot be read back'),
        ):
            self.host.fail(*steps)
            text = self.run_at(1, 'uninstall', '--yes', code=1)
            self.assertIn('[Failed] The operation did not complete', text)
            self.assertIn(words, text)
            self.assertIn('nothing was uninstalled', text)
            for wrong in ('All requested operations completed', 'Not done', 'unregistered', 'before anybody can'):  # fmt: skip
                self.assertNotIn(wrong, text)
            now = store(self.docker)
            self.assertEqual((now['value']['CAPTCHA_TYPE'], now['change']['state']), ('turnstile', 'active'))  # fmt: skip
            self.assertEqual(self.path.read_text(), compose)
        self.host.fail()
        # Nothing was restarted, and the other deployment is as it was.
        self.assertEqual((self.host.calls(), store(self.source)), ([], other))
        text = self.run_at(1, '--captcha-status')
        self.assertIn('Temporary', text)
        # Taken back first, as the message says.
        self.run_at(1, '--restore-captcha', '--yes')
        self.assertEqual(self.types(), 'turnstile,hcaptcha')
        self.assertEqual(self.types(self.source), 'hcaptcha')

    def test_status_tells_settings_service_and_evidence_apart(self):
        for args in ((), ('--deployment', '2')):
            code, text = self.host.run('--captcha-status', *args, '--lang', 'en')
            self.assertEqual(code, 0, text)
            self.assertEqual(text.count('Sign-in CAPTCHAs: '), 1 if args else 2)
        for line in (
            r'Cloudflare Turnstile \[turnstile\] +on, completely configured; monitor: not probed',
            r'Google reCAPTCHA \[recaptcha\] +not configured',
            r'GeeTest GT4 \[geetest\] +off, completely configured',
            r'Running service: not known',
            r'Changes from the terminal: none',
            r'Really passed: no completed sign-in on record',
        ):
            self.assertRegex(text, line)
        # The service's own report: what it enforces, and what it has probed.
        now = datetime.datetime.now(datetime.timezone.utc)
        status = {'writtenAt': now.isoformat(), 'signIn': {'revision': 1, 'captcha': ['turnstile', 'hcaptcha']}, 'providers': {'turnstile': {'state': 'HEALTHY'}, 'hcaptcha': {'state': 'UNAVAILABLE'}}}  # fmt: skip
        file = self.docker / 'limits-status.json'
        file.write_text(json.dumps(status))
        text = self.run_at(1, '--captcha-status')
        self.assertIn('Running service: the same as saved', text)
        self.assertRegex(text, r'hCaptcha \[hcaptcha\] +on, completely configured; monitor: unavailable')  # fmt: skip
        # Five facts and one next step for each, as the service reports them.
        at = now.timestamp() * 1000
        status['commercial'] = {
            'turnstile': {'browser': {'state': 'answered', 'at': at}, 'server': {'state': 'reached', 'at': at}, 'interface': {'state': 'answers', 'at': at}, 'verified': {'state': 'yes', 'at': at}, 'fallback': {'state': 'waiting'}, 'advice': 'none'},
            'hcaptcha': {'browser': {'state': 'no-answer-yet', 'at': at}, 'server': {'state': 'service-error', 'at': at}, 'interface': {'state': 'service-error', 'at': at}, 'verified': {'state': 'not-seen'}, 'fallback': {'state': 'no-hostname'}, 'advice': 'vendor'},
        }  # fmt: skip
        file.write_text(json.dumps(status))
        text = ' '.join(self.run_at(1, '--captcha-status', lang='zh').split())
        for words in (
            r'浏览器组件：已加载并交回结果 \([\d: -]+\)；服务器连接平台：可连接 \([\d: -]+\)；核验接口：有响应',
            '核验接口：返回服务错误',
            '真实通过：启动以来没有；备用验证：不可用：未设置登录域名 建议：平台返回服务错误',
        ):
            self.assertRegex(text, words)
        # An old report says nothing about now.
        status['writtenAt'] = (now - datetime.timedelta(minutes=5)).isoformat()
        file.write_text(json.dumps(status))
        self.assertNotIn('Next:', self.run_at(1, '--captcha-status'))
        status['writtenAt'] = now.isoformat()
        file.write_text(json.dumps(status))
        store(self.docker, {'CAPTCHA_TYPE': 'altcha', 'TURNSTILE_SECRET_KEY': '', 'GEETEST_KEY': '', 'GEETEST_ID': ''})  # fmt: skip
        text = self.run_at(1, '--captcha-status', lang='zh')
        self.assertIn('运行中的服务：与已保存的不同，当前为：Cloudflare Turnstile、hCaptcha', text)
        self.assertRegex(text, r'\[turnstile\] +未启用，缺少 TURNSTILE_SECRET_KEY')
        self.assertRegex(text, r'\[geetest\] +未配置')
        self.assertEqual(self.host.calls(), [])
        # The last one the monitor says works is not switched off.
        store(self.docker, {'CAPTCHA_TYPE': 'altcha,hcaptcha'})
        text = self.run_at(1, '--disable-captcha', 'altcha', '--yes', code=1)
        self.assertIn('No working CAPTCHA would be left (hCaptcha: unavailable)', text)
        # A deployment that cannot be read does not hide the others.
        with self.host.changed() as world:
            world['compose'][str(self.path)]['services']['web']['state'] = 'exited'
        # Whoever answers at its address then is somebody else.
        code, text = self.host.run('--captcha-status', '--lang', 'en')
        self.assertEqual(code, 0)
        self.assertRegex(text, r'the service is not running,\s+and another program listens there\)')
        for server in self.host.servers.values():
            if server.key != 'electerm-web.service':
                server.shutdown()
                server.server_close()
        code, text = self.host.run('--captcha-status', '--lang', 'en')
        self.assertEqual(code, 0)
        self.assertIn('Sign-in CAPTCHAs: unknown.', text)
        self.assertIn('(configured; the service is not running)', text)
        self.assertRegex(text, r'Sign-in CAPTCHAs: Cloudflare Turnstile, hCaptcha')

    def test_an_earlier_release_is_told_to_upgrade_and_keeps_its_recovery(self):
        script = self.path.parent / '.captcha-plus-web/extension/scripts/login-captcha.js'
        script.write_text('// v0.16.0\n')
        text = self.run_at(1, '--disable-captcha', 'turnstile', '--yes', code=1)
        self.assertIn('upgrade CAPTCHA Plus first', text)
        text = self.run_at(1, '--captcha-status')
        self.assertIn('is older than v0.16.1', text)
        self.assertIn('Sign-in CAPTCHAs: Cloudflare Turnstile, hCaptcha', text)
        self.assertIn('Running service: not known (releases before v0.16.1 do not report it)', text)
        # What it does not know is said in words.
        self.assertRegex(text, r"ALTCHA proof of work \[altcha\] +off, this server's own")
        store(self.docker, {'CAPTCHA_TYPE': 'image,tianai'})
        text = self.run_at(1, '--captcha-status')
        self.assertRegex(text, r"Character CAPTCHA \[image\] +on, this server's own")
        self.assertRegex(text, r'Tianai CAPTCHA \[tianai\] +on, not known whether it can be used')

    def test_a_closed_terminal_does_not_stop_it_halfway(self):
        # The signal arrives and the output is gone while the service restarts.
        program = """
import os, sys
sys.path.insert(0, {scripts!r})
import install
from manager import login_captcha
real = login_captcha.restart
def restart(target):
    os.kill(os.getpid(), {number})
    os.close(1)
    real(target)
login_captcha.restart = restart
sys.argv = ['install.py', 'docker', 'disable-captcha', '--compose-file', {path!r}, '--service', 'web',
            '--project-name', 'one', '--provider', 'turnstile', '--yes']
sys.exit(install.main())
"""
        file = self.host.root / 'run.py'
        scripts = str(Path(__file__).resolve().parents[1] / 'scripts')
        # Hung up: the change is completed. Told to end: it is taken back.
        for number, left in ((signal.SIGHUP, 'hcaptcha'), (signal.SIGTERM, 'turnstile,hcaptcha')):
            store(self.docker, {'CAPTCHA_TYPE': 'turnstile,hcaptcha'})
            file.write_text(
                program.format(scripts=scripts, number=int(number), path=str(self.path))
            )
            self.host.run(program=file)
            self.assertEqual((self.types(), self.host.loaded('one-web-1')), (left, left), number)


if __name__ == '__main__':
    unittest.main()
