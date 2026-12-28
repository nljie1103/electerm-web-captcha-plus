"""Another sign-in CAPTCHA from the host terminal: plan, backup, switch, rollback."""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import host_actions  # noqa: E402
import install  # noqa: E402
from manager import backups, command, common, consent, login_captcha, report, results  # noqa: E402
from manager.target import Target  # noqa: E402

SAVE = """
const { openSecurityStore } = await import(process.argv[1])
const store = openSecurityStore(process.argv[2])
if (process.argv[3]) store.save(store.read().revision, JSON.parse(process.argv[3]))
const { value, revision } = store.read()
console.log(JSON.stringify({ revision, value, events: store.listAudit().map(e => e.event) }))
store.close()
"""


class Recovery(unittest.TestCase):
    """The real settings store and the real script; only the service is not real."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.host = self.work / 'electerm-web'
        self.host.mkdir()
        self.settings = self.work / 'data' / 'captcha-plus'
        (self.host / '.env').write_text(f'DB_PATH={self.work}/data\n')
        self.target = Target('source', self.host, 'electerm-web.service')
        # The installed copy is this checkout.
        self.target.extension_dir = ROOT
        self.target.installed = lambda: '0.16.0'
        self.target.registered = lambda: True
        self.target.answers = lambda: 'loaded'
        self.target.listener = lambda: ('127.0.0.1', 5577, '')
        self.target.state = lambda: 'active'
        self.offered = None
        self.restarts = 0
        self.broken = ()

    def store(self, patch_=None):
        done = subprocess.run(
            ['node', '--input-type=module', '-e', SAVE, str(ROOT / 'settings/store.js'),
             str(self.settings), json.dumps(patch_) if patch_ else ''],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return json.loads(done.stdout)

    def restart(self, target):
        self.restarts += 1
        if self.restarts in self.broken:
            raise common.InstallError('fixture', 'health-check-failed')
        self.loaded = self.store()['value'].get('CAPTCHA_TYPE')

    def main(self, *options, answer='y', offered=None):
        argv = ['install.py', 'source', 'recover-captcha', '--host', str(self.host), *options]
        out = io.StringIO()

        class Tty(io.StringIO):
            def readline(self):
                return answer + '\n'

            def close(self):
                pass

        self.asked = Tty()
        report.reset()
        consent.reset()
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (command, 'STATE', self.work / 'state'),
                (host_actions, 'located', lambda args: self.target),
                (login_captcha, 'restart', self.restart),
                (login_captcha, 'served', lambda target: offered or self.loaded.split(',')),
                (results, 'WAIT_SECONDS', 0),
                (consent, 'terminal', lambda: (self.asked, self.asked)),
                (sys, 'argv', argv),
            ):
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(out))
            code = install.main()
        self.output = self.asked.getvalue() + out.getvalue()
        return code

    KEYS = {'TURNSTILE_SITE_KEY': 'unusable-fixture-key', 'TURNSTILE_SECRET_KEY': 'never-shown-fixture'}  # fmt: skip

    def test_only_the_captcha_changes_after_one_confirmation_and_a_backup(self):
        before = self.store({'CAPTCHA_TYPE': 'turnstile', 'ENABLE_LOGIN_IP_BAN': '1', **self.KEYS})
        self.assertEqual(self.main(), 0, self.output)
        after = self.store()
        self.assertEqual(after['value'], {**before['value'], 'CAPTCHA_TYPE': 'altcha'})
        self.assertEqual(after['events'][:2], ['captcha-host-recovery', 'settings-save'])
        self.assertEqual((self.restarts, self.loaded), (1, 'altcha'))
        for text in (
            'Sign-in CAPTCHA now: Cloudflare Turnstile',
            'the sign-in CAPTCHA becomes: ALTCHA proof of work (passed its test)',
            'Cloudflare Turnstile: no longer asked for at sign-in; the saved keys stay',
            'the password, the second factor, recovery codes',
            'electerm-web.service · restarted once',
            '[Done] Sign-in CAPTCHA: ALTCHA proof of work',
            str(self.host),
        ):
            self.assertIn(text, self.output)
        self.assertNotIn('never-shown-fixture', self.output)
        # The backup holds the settings before the change and can be restored.
        with patch.object(command, 'STATE', self.work / 'state'):
            (entry,) = backups.entries(self.target)
            self.assertEqual(entry['reason'], 'before-captcha-recovery')
            self.assertEqual((entry['type'], backups.integrity(entry)), ('automatic', 'ok'))
            self.assertEqual(backups.compatibility(self.target, entry), (True, ''))
            folder = backups.settings_folder(entry)
        self.settings = folder
        self.assertEqual(self.store()['value'], before['value'])

    def test_declined_or_impossible_nothing_changes(self):
        before = self.store({'CAPTCHA_TYPE': 'geetest'})
        self.assertEqual(self.main(answer='n'), 1)
        self.assertIn('Cancelled; nothing was changed', self.output)
        for options, reason in (
            (('--replace', 'turnstile'), 'Not a CAPTCHA of the sign-in of this deployment'),
        ):
            self.assertEqual(self.main(*options), 1)
            self.assertIn(reason, self.output)
        works = {'revision': 1, 'types': ['geetest'], 'works': {'altcha': False}}
        with patch.object(login_captcha, 'call', return_value=works):
            self.assertEqual(self.main(), 1)
        self.assertIn('did not pass its own test; nothing was changed', self.output)
        self.assertEqual((self.store(), self.restarts), (before, 0))
        self.store({'CAPTCHA_TYPE': 'none'})
        self.assertEqual(self.main(), 1)
        self.assertIn('there is nothing to replace', self.output)

    def test_what_this_server_makes_itself_stays(self):
        works = {'altcha': True, 'image': True, 'slider': True}
        for types, unusable, after, gone in (
            (['turnstile'], None, ['altcha'], ['turnstile']),
            (['turnstile', 'image'], None, ['image', 'altcha'], ['turnstile']),
            (['tianai', 'altcha'], None, ['altcha'], ['tianai']),
            (['turnstile', 'hcaptcha'], ['hcaptcha'], ['turnstile', 'altcha'], ['hcaptcha']),
            (['image', 'altcha'], None, ['image', 'altcha'], []),
            (['image'], None, ['image'], []),
            ([], None, ['altcha'], []),
        ):
            with self.subTest(types=types):
                found = login_captcha.replacement(types, works, unusable)
                self.assertEqual(found, (after, gone))
        # One of its own that does not work goes too.
        found = login_captcha.replacement(['image', 'turnstile'], {**works, 'image': False})
        self.assertEqual(found, (['altcha'], ['image', 'turnstile']))
        self.store({'CAPTCHA_TYPE': 'image'})
        self.assertEqual(self.main(), 0)
        self.assertIn('there is nothing to replace', self.output)
        self.assertEqual(self.restarts, 0)

    def test_a_failure_puts_the_previous_captcha_back(self):
        before = self.store({'CAPTCHA_TYPE': 'turnstile', **self.KEYS})
        # The service does not come up with the new setting, then does again.
        self.broken = (1,)
        self.assertEqual(self.main(), 4)
        self.assertEqual(self.store()['value'], before['value'])
        self.assertEqual((self.restarts, self.loaded), (2, 'turnstile'))
        self.assertIn('Rollback status: Verified: the previous deployment is back', self.output)
        # The sign-in page offers something else than what was switched to.
        self.assertEqual(self.main(offered=['turnstile']), 1)
        self.assertEqual(self.store()['value'], before['value'])
        self.assertIn('does not offer the new CAPTCHA', self.output)

    def test_the_running_page_is_asked_as_a_browser_would(self):
        import http.server
        import threading

        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                seen.append((self.path, self.headers['Origin'], self.headers['Host'], body))
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        target = SimpleNamespace(listener=lambda: ('127.0.0.1', port, '/x'))
        status, answer = 200, {'challenges': [{'type': 'image'}, {'type': 'altcha'}]}
        with patch.object(results, 'public_origin', return_value=None):
            self.assertEqual(login_captcha.served(target), ['image', 'altcha'])
        with patch.object(results, 'public_origin', return_value='https://a.example'):
            answer = {'type': 'altcha', 'id': 'x'}
            self.assertEqual(login_captcha.served(target), ['altcha'])
            status = 429
            self.assertIsNone(login_captcha.served(target))
        self.assertEqual(seen[0][:2], ('/x/api/login/challenge', f'http://127.0.0.1:{port}'))
        self.assertEqual(seen[1][1], 'https://a.example')
        self.assertIsNone(login_captcha.served(SimpleNamespace(listener=lambda: None)))


if __name__ == '__main__':
    unittest.main()
