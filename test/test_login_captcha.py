"""Another sign-in CAPTCHA from the host terminal: plan, backup, switch, rollback."""

import contextlib
import io
import json
import re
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
from manager import (  # noqa: E402
    backups,
    command,
    common,
    consent,
    login_captcha,
    report,
    restore,
    results,
)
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
        self.target.installed = lambda: '0.16.1'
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
                (login_captcha, 'served', lambda target, item: offered or self.loaded.split(',')),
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

    KEYS = {
        'TURNSTILE_SITE_KEY': 'unusable-fixture-key',
        'TURNSTILE_SECRET_KEY': 'never-shown-fixture',
        'TURNSTILE_HOSTNAME': 'login.example.com',
        'GEETEST_ID': 'fixture',
        'GEETEST_KEY': 'never-shown-fixture',
    }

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
        refused = common.InstallError(
            login_captcha.explain({'error': 'self-test-failed', 'provider': 'altcha'})
        )
        with patch.object(login_captcha, 'call', side_effect=refused):
            self.assertEqual(self.main(), 1)
        self.assertIn('did not pass its own test; nothing was changed', self.output)
        self.assertEqual((self.store(), self.restarts), (before, 0))
        self.store({'CAPTCHA_TYPE': 'none'})
        self.assertEqual(self.main(), 1)
        self.assertIn('there is nothing to replace', self.output)

    def test_only_the_named_one_is_replaced(self):
        # v0.16.0 planned this and its own script refused it: "Request refused".
        self.store({'CAPTCHA_TYPE': 'geetest,image,turnstile', **self.KEYS})
        self.assertEqual(self.main('--replace', 'geetest'), 0, self.output)
        self.assertEqual(self.store()['value']['CAPTCHA_TYPE'], 'image,turnstile,altcha')
        self.assertIn('the sign-in CAPTCHA becomes: Character CAPTCHA, Cloudflare Turnstile, ALTCHA proof of work', self.output)  # fmt: skip
        self.assertNotIn('Cloudflare Turnstile: no longer', self.output)
        # Another one in the way is said, and never replaced along with it.
        before = self.store({'CAPTCHA_TYPE': 'geetest,turnstile', 'TURNSTILE_SECRET_KEY': ''})
        self.assertEqual(self.main('--replace', 'geetest'), 1)
        self.assertIn('Cloudflare Turnstile: TURNSTILE_SECRET_KEY missing', self.output)
        self.assertIn('without a provider to replace everything that depends', self.output)
        self.assertEqual((self.store(), self.restarts), (before, 1))
        self.store({'CAPTCHA_TYPE': 'image'})
        self.assertEqual(self.main(), 0)
        self.assertIn('there is nothing to replace', self.output)
        self.assertEqual(self.restarts, 1)

    def test_a_release_before_this_one_keeps_the_recovery_it_can_carry_out(self):
        works = {'altcha': True, 'image': True, 'slider': True}
        for types, asked, after, gone in (
            (['turnstile'], [], ['altcha'], ['turnstile']),
            (['turnstile', 'image'], [], ['image', 'altcha'], ['turnstile']),
            (['altcha', 'tianai'], [], ['altcha'], ['tianai']),
            (['altcha', 'hcaptcha', 'image'], ['hcaptcha'], ['altcha', 'image'], ['hcaptcha']),
            (None, [], ['altcha'], []),
            # What its own script would refuse is said before anything changes.
            (['turnstile', 'hcaptcha'], ['hcaptcha'], None, None),
        ):
            answer = {'revision': 3, 'types': types, 'works': works}
            request = ['recover', *(x for t in asked for x in ('--remove', t))]
            with self.subTest(types=types), patch.object(login_captcha, 'call', return_value=answer) as call:  # fmt: skip
                if after is None:
                    with self.assertRaisesRegex(common.InstallError, 'upgrade CAPTCHA Plus first'):
                        login_captcha.Earlier.plan(None, request)
                    continue
                planned = login_captcha.Earlier.plan(None, request)
                self.assertEqual((planned['after'], planned['removed']), (after, gone))
                self.assertNotIn('nothing', planned)
                login_captcha.Earlier.confirm(None, request, planned)
                self.assertEqual(call.call_args[0][1:], ('switch', '--revision', '3', '--types', ','.join(after)))  # fmt: skip
        with patch.object(login_captcha, 'call', return_value={**answer, 'types': ['image']}):
            planned = login_captcha.Earlier.plan(None, ['recover'])
        self.assertEqual(planned['nothing'], 'nothing-to-replace')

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

    def temporary(self):
        self.store({'CAPTCHA_TYPE': 'geetest,turnstile', **self.KEYS})
        request = ['change', '--disable', 'geetest', '--minutes', '30']
        login_captcha.confirm(self.target, request, login_captcha.call(self.target, *request))
        self.assertEqual(self.store()['value']['CAPTCHA_TYPE'], 'turnstile')
        return login_captcha.temporary(self.target)

    def test_no_release_that_would_never_end_a_temporary_change_takes_over(self):
        self.assertIsNone(login_captcha.temporary(self.target))
        change = self.temporary()
        self.assertEqual((change['providers'], change['due']), (['geetest'], False))
        plan = consent.Plan('fixture')
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}):
            login_captcha.keep_enforced(plan, 'v0.16.1', lambda: change)
            self.assertIn('the temporary CAPTCHA change in force; it still ends at', plan.render())
            login_captcha.keep_enforced(plan, 'v0.16.0', lambda: None)
            with self.assertRaisesRegex(common.InstallError, 'v0.16.0 would never end it; stopped'):
                login_captcha.keep_enforced(plan, 'v0.16.0', lambda: change)
            # A backup of such a release: refused, unless it brings settings
            # of its own that hold no temporary change.
            entry = {'extension': {'version': '0.16.0'}, 'id': 'x'}
            for summary, refused in ((None, True), ({'paired': True}, False)):
                folder = self.settings if summary else None
                with contextlib.ExitStack() as stack:
                    for name, value in (
                        ('compatibility', lambda *args: (True, '')),
                        ('integrity', lambda entry: 'ok'),
                        ('settings_folder', lambda entry: folder),  # noqa: B023
                        ('ensure_store', lambda target: self.work),
                        ('snapshot_settings', lambda *args: None),
                        ('check_pair', lambda *args: summary),  # noqa: B023
                    ):
                        stack.enter_context(patch.object(backups, name, value))
                    if refused:
                        with self.assertRaisesRegex(common.InstallError, 'would never end it'):
                            restore.verify(self.target, entry)
                    else:
                        self.assertEqual(restore.verify(self.target, entry), 'ok')

    # A standard uninstallation while a temporary change is in force.

    def lose(self, *steps):
        """The extension's script, whose answers to these calls are lost: 'plan'
        and 'write' before anything happens, 'answer' after it was written."""
        real = login_captcha.call

        def call(target, *args):
            step = 'read' if args[0] == 'inspect' else 'write' if '--revision' in args else 'plan'
            if step in steps:
                raise login_captcha.NoAnswer('fixture unavailable')
            answer = real(target, *args)
            if step == 'write' and 'answer' in steps:
                raise login_captcha.NoAnswer('fixture unavailable')
            return answer

        return patch.object(login_captcha, 'call', call)

    @contextlib.contextmanager
    def uninstalling(self, planned=None):
        """What install.py does around the unregistration."""
        self.process, self.removed = ['first'], False
        report.reset()
        change = planned if planned is not None else login_captcha.before_uninstall(self.target)

        def restart(target):
            self.process = ['second']
            self.restart(target)

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(login_captcha, 'instance', lambda t: self.process))
            stack.enter_context(patch.object(login_captcha, 'restart', restart))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}))
            stack.enter_context(login_captcha.ended_for_uninstall(self.target, change))
            yield
            self.removed = True

    def state(self):
        now = login_captcha.call(self.target, 'inspect')
        return now['types'], (now['change'] or {}).get('state')

    def test_a_standard_uninstall_leaves_the_original_choice_behind(self):
        change = self.temporary()
        plan = consent.Plan('fixture')
        login_captcha.plan_uninstall(plan, None)
        self.assertFalse(plan.changes())
        login_captcha.plan_uninstall(plan, change)
        self.assertIn('the settings that are kept hold the original', plan.render())
        with self.uninstalling():
            # Proved before anything is removed.
            self.assertEqual(self.state(), (['geetest', 'turnstile'], 'restored'))
        self.assertTrue(self.removed)
        text = report.render()
        self.assertIn('All requested operations completed', text)
        self.assertIn('Temporary CAPTCHA change: ended, and read back', text)
        self.assertEqual(self.restarts, 0, 'the unregistration restarts the service')
        self.assertIn('captcha-host-restored', self.store()['events'])
        # Installed again, before or after the time it would have ended.
        self.assertIsNone(login_captcha.temporary(self.target))
        # Without one nothing is asked or said.
        with self.uninstalling():
            pass
        self.assertEqual((self.removed, report.render()), (True, ''))

    def test_what_did_not_end_stops_the_uninstallation(self):
        self.temporary()
        during = self.store()
        for steps, words in (
            (('plan',), 'did not end (fixture unavailable); stopped, nothing was uninstalled'),
            (('write',), 'did not end (fixture unavailable); stopped, nothing was uninstalled'),
        ):
            with self.lose(*steps), self.assertRaisesRegex(common.InstallError, re.escape(words)):
                with self.uninstalling():
                    self.fail('uninstalled')
            self.assertFalse(self.removed)
            self.assertEqual(self.store(), during)
            self.assertNotIn('completed', report.render())
            self.assertNotIn('sign in', report.render())
        # Again, with the script working: the retry needs nothing else.
        with self.uninstalling():
            pass
        self.assertEqual(self.state(), (['geetest', 'turnstile'], 'restored'))

    def test_a_write_the_database_refuses_stops_it_too(self):
        self.temporary()
        real = login_captcha.call

        def call(target, *args):
            if '--revision' in args:
                raise common.InstallError(login_captcha.ERRORS['not-written'])
            return real(target, *args)

        with patch.object(login_captcha, 'call', call), self.assertRaisesRegex(
            common.InstallError, 'could not be saved'
        ):
            with self.uninstalling():
                self.fail('uninstalled')
        self.assertEqual(self.state()[1], 'active')

    def test_an_answer_that_was_lost_after_the_write_is_found_out(self):
        self.temporary()
        with self.lose('answer'), self.uninstalling():
            self.assertEqual(self.state(), (['geetest', 'turnstile'], 'restored'))
        self.assertIn('ended, and read back', report.render())
        # Nor can the script be asked again: a copy of the settings tells.
        self.temporary()
        with self.lose('answer', 'read'), self.uninstalling():
            pass
        self.assertEqual(self.state()[1], 'restored')
        self.temporary()
        with self.lose('answer', 'read'), patch.object(
            backups, 'look', side_effect=OSError('gone')
        ), patch.object(self.target, 'settings_summary', lambda: None):
            with self.assertRaisesRegex(common.InstallError, 'cannot be found out|cannot be read'):
                with self.uninstalling(planned={'providers': ['geetest'], 'expiresAt': 1}):
                    self.fail('uninstalled')

    def test_settings_nobody_can_read_are_not_taken_for_no_change(self):
        self.temporary()
        self.assertEqual(login_captcha.temporary(self.target)['providers'], ['geetest'])
        # The container does not run: a copy is as good.
        with patch.object(self.target, 'settings_summary', lambda: None):
            self.assertEqual(login_captcha.temporary(self.target)['providers'], ['geetest'])
        (self.settings / 'settings.key').write_bytes(b'x' * 32)
        for action in (
            lambda: login_captcha.before_uninstall(self.target),
            lambda: login_captcha.keep_enforced(
                None, 'v0.16.0', lambda: login_captcha.temporary(self.target)
            ),
        ):
            with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}), self.assertRaisesRegex(
                common.InstallError, 'cannot be found out .*stopped, nothing was'
            ):
                action()
        # A release that ends them by itself is not kept from being installed.
        login_captcha.keep_enforced(None, 'v0.16.1', lambda: login_captcha.temporary(self.target))
        # Of an earlier release there is none, and none is looked for.
        self.target.installed = lambda: '0.16.0'
        self.assertIsNone(login_captcha.before_uninstall(self.target))

    def test_an_administrators_newer_choice_and_keys_stay(self):
        self.temporary()
        real = login_captcha.call

        def saving(patch_):
            def call(target, *args):
                if '--revision' in args and self.pending:
                    self.pending = False
                    self.store(patch_)
                return real(target, *args)

            return patch.object(login_captcha, 'call', call)

        # New keys, saved between the question and the write.
        self.pending = True
        with saving({'TURNSTILE_SECRET_KEY': 'rotated-fixture'}), self.uninstalling():
            pass
        value = self.store()['value']
        self.assertEqual(value['TURNSTILE_SECRET_KEY'], 'rotated-fixture')
        self.assertEqual(value['CAPTCHA_TYPE'], 'geetest,turnstile')
        # Another choice of CAPTCHAs.
        self.temporary()
        self.pending = True
        with saving({'CAPTCHA_TYPE': 'altcha,image'}), self.uninstalling():
            pass
        self.assertEqual(self.store()['value']['CAPTCHA_TYPE'], 'altcha,image')
        self.assertIn('replaced by a newer choice, which stays', report.render())
        # A temporary change made while the question was open was not agreed to.
        self.temporary()
        with self.assertRaisesRegex(consent.PlanChanged, 'after the plan was shown'):
            with self.uninstalling(planned=False):
                self.fail('uninstalled')
        self.assertEqual(self.state()[1], 'active')

    def test_a_failure_after_it_ended_leaves_the_service_with_the_original(self):
        for restarted, count in ((False, 1), (True, 0)):
            self.temporary()
            self.restarts = 0
            with self.assertRaisesRegex(common.InstallError, 'fixture'):
                with self.uninstalling():
                    if restarted:
                        self.process = ['by the rollback']
                    raise common.InstallError('fixture')
            self.assertEqual((self.restarts, self.state()[1]), (count, 'restored'))
            self.assertNotIn('Failed', report.render())
        self.assertEqual(self.loaded, 'geetest,turnstile')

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
            # A stand-in for a provider that is down, and two kinds of Tianai.
            answer = {'challenges': [{'type': 'image', 'original': 'hcaptcha'}, {'type': 'tianai'}, {'type': 'tianai'}]}  # fmt: skip
            self.assertEqual(login_captcha.served(target), ['hcaptcha', 'tianai'])
            # An allowlisted address is asked for nothing: no evidence.
            answer = {'type': 'none', 'ipWhitelisted': True}
            self.assertIsNone(login_captcha.served(target))
            status = 429
            self.assertIsNone(login_captcha.served(target))
        self.assertEqual(seen[0][:2], ('/x/api/login/challenge', f'http://127.0.0.1:{port}'))
        self.assertEqual(seen[1][1], 'https://a.example')
        self.assertIsNone(login_captcha.served(SimpleNamespace(listener=lambda: None)))
        # Without PUBLIC_ORIGIN: as a visitor of the site in front of it, since
        # a provider may be refused on any other hostname; else from here.
        seen.clear()
        status, answer = 403, {}
        item = {'domains': ['a.example', 'b.example']}
        with patch.object(results, 'public_origin', return_value=None):
            self.assertIsNone(login_captcha.served(target, item))
        self.assertEqual(
            [(origin, host) for _, origin, host, _ in seen],
            [('https://a.example', 'a.example'), ('https://b.example', 'b.example'), (f'http://127.0.0.1:{port}', f'127.0.0.1:{port}')],
        )  # fmt: skip


if __name__ == '__main__':
    unittest.main()
