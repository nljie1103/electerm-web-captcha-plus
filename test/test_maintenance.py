"""Logs, redaction, the health check, Detect and Verify, and Tianai's removal."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'test'))
sys.path.insert(0, str(ROOT / 'scripts'))

import docker_cli  # noqa: E402
import menu_state  # noqa: E402
import tui  # noqa: E402
from manager import (  # noqa: E402
    backups,
    command,
    common,
    components,
    consent,
    docker_host,
    health,
    logs,
    report,
    status,
)
from manager.redaction import redact  # noqa: E402
from manager.target import Target  # noqa: E402
from proxy_repair import (  # noqa: E402
    diagnosis,
    docker_job,
    nginx_route,
    root_helper,
    terminal_setup,
    verification,
)

SECRETS = {
    'administrator password': ('SERVER_PASS=hunter2 with spaces', 'hunter2', 'spaces'),
    'password in YAML': ('      SERVER_PASS: "hun ter2"', 'hun', 'ter2'),
    'CAPTCHA secret in JSON': ('{"TURNSTILE_SECRET_KEY":"0xAA\\"B","a":1}', '0xAA'),
    'TOTP secret': ('TOTP_SECRET=JBSWY3DPEHPK3PXP', 'JBSWY3DPEHPK3PXP'),
    'TOTP address': ('scan otpauth://totp/a?secret=JBSWY3DP&issuer=x now', 'JBSWY3DP'),
    'SMTP login in a URL': ('connect smtp://mail:letmein@smtp.example.com:587', 'letmein'),
    'SMTP password': ("smtp_password: 'letmein'", 'letmein'),
    'proxy token header': ('X-Electerm-Proxy-Token: ' + 'ab' * 32, 'abab'),
    'proxy token': ('PLUS_TRUSTED_PROXY_TOKEN=' + 'cd' * 32, 'cdcd'),
    'bearer token': ('Authorization: Bearer abc.def-123456', 'abc.def', '123456'),
    'session cookie': ('Set-Cookie: electerm=s3ss10n; Path=/; HttpOnly', 's3ss10n'),
    'query token': ('GET /ws?token=t0ken&x=1 HTTP/1.1', 't0ken'),
    'JWT': ('user eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln ok', 'eyJhbGci'),
    'encryption key': ('loaded ' + 'ef' * 32, 'efef'),
    'random base64': ('value qN3vX8rT2mK7pL5wZ9yB4cD6fG1hJ0sAeRtYuIoP12', 'qN3vX8'),
}


class Redaction(unittest.TestCase):
    def test_every_kind_of_secret_is_removed(self):
        for what, (line, *hidden) in SECRETS.items():
            shown = redact(line + '\n')
            self.assertIn('[redacted]', shown, what)
            for value in hidden:
                self.assertNotIn(value, shown, what)

    def test_ordinary_lines_stay_readable(self):
        for line in (
            'HTTP startup probe passed.',
            '[Success] All requested operations completed.',
            'CAPTCHA Plus v0.14.2 → /srv/electerm-web-captcha-plus-installed-backup-k3x9a_bc',
            'zxdong262/electerm-web@sha256:' + '0a' * 32,
            'password-only sign-in',
            '{"ENABLE_TOTP_KEY": true}',
        ):
            self.assertEqual(redact(line), line)


class Following(unittest.TestCase):
    def view(self, script, keep=None, lines=None, follow=False):
        out = []
        shown, code = logs.view(out.append, ['sh', '-c', script], keep, lines, follow)
        return shown, code, ''.join(out)

    def test_every_line_is_redacted(self):
        shown, code, text = self.view('echo SERVER_PASS=hunter2; echo plain')
        self.assertEqual((shown, code, text), (2, 0, 'SERVER_PASS=[redacted]\nplain\n'))

    def test_a_followed_log_is_redacted_as_it_arrives(self):
        out, seen = [], threading.Event()

        def write(line):
            out.append(line)
            seen.set()

        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / 'log'
            path.write_text('first\n')

            def later():
                seen.wait(5)
                with open(path, 'a') as f:
                    f.write('TOTP_SECRET=JBSWY3DPEHPK3PXP\n')
                deadline = time.monotonic() + 10
                while len(out) < 2 and time.monotonic() < deadline:
                    time.sleep(0.05)
                os.kill(os.getpid(), signal.SIGINT)

            thread = threading.Thread(target=later)
            thread.start()
            # Ctrl+C returns normally, and the reading process is gone.
            shown, code = logs.view(write, logs.tail(path, 50, True), follow=True)
            thread.join()
        self.assertEqual((shown, code), (2, 0))
        self.assertEqual(out, ['first\n', 'TOTP_SECRET=[redacted]\n'])

    def test_a_filter_keeps_the_last_matching_lines(self):
        script = 'for i in 1 2 3 4 5; do echo "tianai $i"; echo "other $i"; done'
        shown, _, text = self.view(script, logs.TIANAI.search, lines=2)
        self.assertEqual((shown, text), (2, 'tianai 4\ntianai 5\n'))

    def test_a_missing_program_is_a_clear_error(self):
        with self.assertRaises(common.InstallError):
            logs.view(lambda line: None, ['/nonexistent/program'])


class Sources(unittest.TestCase):
    JOURNAL = [
        'Persistence guard: ok',
        '[job] update start v0.14.3',
        'npm ci',
        '[job] update end succeeded',
        '[job] repair-ip start',
        'Repair check failed: x',
        '[job] repair-ip end failed',
        'Persistence guard: ok',
    ]

    def test_update_and_repair_never_show_each_other(self):
        keep = logs.JobLines('update')
        self.assertEqual([x for x in self.JOURNAL if keep(x)], self.JOURNAL[1:4])
        keep = logs.JobLines('repair')
        self.assertEqual([x for x in self.JOURNAL if keep(x)], self.JOURNAL[4:7])

    def test_lines_of_earlier_releases_are_still_found(self):
        self.assertTrue(logs.JobLines('update')('Online update failed: download-failed X'))
        self.assertTrue(logs.JobLines('repair')('Host job failed: proxy-proof-failed X'))
        self.assertFalse(logs.JobLines('update')('Host job failed: repair-expired X'))

    def test_missing_sources_are_none(self):
        with tempfile.TemporaryDirectory() as work, patch.object(command, 'STATE', Path(work)):
            target = SimpleNamespace(kind='source', unit=None, path=Path('/srv/x'), service=None)
            for name in logs.SOURCES:
                self.assertIsNone(logs.source(target, name, 50, False), name)

    def test_repair_logs_include_terminal_repairs(self):
        with tempfile.TemporaryDirectory() as work, patch.object(command, 'STATE', Path(work)):
            folder = Path(work) / 'logs'
            folder.mkdir()
            (folder / '20261225-010101-repair-ip.log').write_text('x')
            (folder / '20261225-010102-upgrade.log').write_text('x')
            target = SimpleNamespace(kind='source', unit=None, path=Path('/srv/x'), service=None)
            cmd, keep = logs.source(target, 'repair', 50, False)
            self.assertTrue(cmd[-1].endswith('-repair-ip.log'))
            cmd, keep = logs.source(target, 'installer', 50, False)
            self.assertTrue(cmd[-1].endswith('-upgrade.log'))


SUMMARY = {
    'present': True, 'paired': True, 'revision': 3, 'hasPrevious': True,
    'captcha': {'types': [], 'saved': True},
    'providers': {'turnstile': 'configured', 'hcaptcha': 'incomplete', 'geetest': 'none'},
    'failover': False, 'monitor': True,
    'tianai': {'external': False, 'sleep': True, 'idleMinutes': 15},
    'mfa': {'mode': 'all', 'email': False, 'emailReady': True, 'totp': True, 'totpReady': True,
            'recoveryCodes': 0},
    'guard': {'ipBan': True, 'globalPause': False}, 'whitelist': False,
    'login': None, 'loginFailure': None,
}  # fmt: skip


class HealthCheck(unittest.TestCase):
    def rows(self, summary=None, state=None, live=None, env=None, lang='en'):
        ui = tui.UI(SimpleNamespace(write=lambda s: None, flush=lambda: None), lang, False)
        target = SimpleNamespace(
            kind='source', path=Path('/srv/h'), unit='x.service', destination=Path('/srv/d'),
            service=None, settings_summary=lambda: summary, home=None,
        )  # fmt: skip
        with patch.object(
            health.status, 'collect', return_value=state or menu_state.installed()
        ), patch.object(health.Check, 'limits_file', lambda self: live), patch.object(
            health.Check,
            'environment',
            lambda self: env or {'ENABLE_AUTH': '1', 'SERVER_PASS': 'hunter2', 'HOST': '127.0.0.1'},
        ), patch.object(health.components, 'runtime_state', return_value='installed'):
            rows = health.Check(ui, target).run()
        self.assertNotIn('hunter2', str(rows))
        return rows

    def find(self, rows, words):
        found = [(level, text) for _, level, text in rows if words in text]
        self.assertEqual(len(found), 1, (words, [t for _, _, t in rows]))
        return found[0]

    def test_no_login_captcha_is_a_warning(self):
        level, text = self.find(self.rows(SUMMARY), 'no required sign-in CAPTCHA')
        self.assertEqual(level, 'warn')
        rows = self.rows({**SUMMARY, 'captcha': {'types': ['image'], 'saved': True}})
        self.assertFalse([t for _, _, t in rows if 'no required sign-in CAPTCHA' in t])

    def test_a_healthy_probe_is_never_called_a_verification(self):
        summary = {**SUMMARY, 'captcha': {'types': ['turnstile'], 'saved': True}}
        live = {'providers': {'turnstile': {'state': 'HEALTHY'}}}
        level, text = self.find(self.rows(summary, live=live), 'Cloudflare Turnstile')
        self.assertEqual(level, 'warn')
        self.assertIn('probe healthy (not a real verification)', text)
        self.assertIn('not tested by a real sign-in', text)
        summary = {**summary, 'login': {'at': 1, 'current': True}}
        level, text = self.find(self.rows(summary, live=live), 'Cloudflare Turnstile')
        self.assertEqual(level, 'ok')
        self.assertIn('passed in a real sign-in under the current settings', text)
        # A sign-in under other settings proves nothing about these.
        summary = {**summary, 'login': {'at': 1, 'current': False}}
        _, text = self.find(self.rows(summary, live=live), 'Cloudflare Turnstile')
        self.assertIn('not tested', text)

    def test_provider_states_are_told_apart(self):
        rows = self.rows(SUMMARY)
        self.assertIn('configured, disabled', self.find(rows, 'Cloudflare Turnstile')[1])
        self.assertIn('incomplete, disabled', self.find(rows, 'hCaptcha')[1])
        self.assertFalse([t for _, _, t in rows if 'GeeTest' in t])
        for state, level, words in (
            ('UNAVAILABLE', 'error', 'provider unavailable'),
            ('CONFIG_ERROR', 'error', 'refused by the provider'),
            ('UNKNOWN', 'warn', 'not probed yet'),
        ):
            summary = {**SUMMARY, 'captcha': {'types': ['turnstile'], 'saved': True}}
            found = self.find(
                self.rows(summary, live={'providers': {'turnstile': {'state': state}}}),
                'Cloudflare Turnstile',
            )
            self.assertEqual(found[0], level)
            self.assertIn(words, found[1])

    def test_a_diagnosis_names_the_next_step(self):
        for advice, level, words in (
            ('network', 'error', 'this server gets no answer'),
            ('browser', 'warn', 'shown several times but never answered'),
            ('bypass', 'warn', 'GeeTest is in its emergency mode'),
            ('none', 'ok', 'passed in a real sign-in'),
        ):
            summary = {
                **SUMMARY,
                'captcha': {'types': ['turnstile'], 'saved': True},
                'login': {'at': 1, 'current': True},
            }
            live = {
                'providers': {'turnstile': {'state': 'UNKNOWN'}},
                'commercial': {'turnstile': {'advice': advice}},
            }
            found = self.find(self.rows(summary, live=live), 'Cloudflare Turnstile')
            self.assertEqual(found[0], level, advice)
            self.assertIn(words, found[1])

    def test_several_processes_and_sessions_that_did_not_end_are_named(self):
        rows = self.rows(SUMMARY, live={'severalProcesses': True, 'sessions': {'notEnded': 2}})
        self.assertEqual(self.find(rows, 'Several Electerm Web processes')[0], 'error')
        self.assertEqual(
            self.find(rows, '2 signed-in browser(s) do not meet the policy')[0], 'warn'
        )
        for mode, level in (('per-visitor', 'ok'), ('shared-host-not-known', 'warn')):
            rows = self.rows(SUMMARY, live={'hostDelay': {'mode': mode}})
            self.assertEqual(self.find(rows, 'Sign-in delay')[0], level)

    def test_a_sleeping_tianai_is_healthy(self):
        summary = {**SUMMARY, 'captcha': {'types': ['tianai'], 'saved': True}}
        rows = self.rows(summary, live={'providers': {'tianai': {'state': 'SLEEPING'}}})
        self.assertEqual(self.find(rows, 'Tianai service: Sleeping')[0], 'ok')
        self.assertNotEqual(self.find(rows, 'Tianai CAPTCHA: enabled, sleeping')[0], 'error')

    def test_unreadable_settings_assume_nothing(self):
        rows = self.rows(None)
        self.assertEqual(self.find(rows, 'could not be read; nothing is assumed')[0], 'warn')
        self.assertFalse([t for _, _, t in rows if 'no required sign-in CAPTCHA' in t])
        rows = self.rows({'present': True, 'paired': False})
        self.assertEqual(self.find(rows, 'Security database: damaged')[0], 'error')

    def test_exposure_and_missing_proof_are_reported(self):
        env = {
            'ENABLE_AUTH': '0', 'SERVER_PASS': '', 'HOST': '0.0.0.0',
            'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy', 'PLUS_TRUSTED_PROXY_IPS': '192.0.2.0/24',
        }  # fmt: skip
        everywhere = {'state': 'open', 'bindings': [('0.0.0.0', 5577)], 'port': 5577}
        rows = self.rows(SUMMARY, menu_state.installed(backend=everywhere), env=env)
        self.assertEqual(self.find(rows, 'Official password authentication')[0], 'error')
        self.assertEqual(self.find(rows, 'Backend port')[0], 'warn')
        self.assertEqual(self.find(rows, 'a whole network is trusted')[0], 'error')
        self.assertEqual(self.find(rows, 'Private proxy proof: missing')[0], 'error')

    def test_the_backend_address_is_judged_by_where_it_is(self):
        # Without HOST a service on this host listens on every interface.
        for name, words in (
            ('127.0.0.2', 'listening on loopback only'),
            ('localhost', 'listening on loopback only'),
            ('::1', 'listening on loopback only'),
            ('::', 'reachable on other addresses'),
            ('192.0.2.7', 'reachable on other addresses'),
            ('some-name.invalid', 'could not be determined'),
        ):
            found = {'state': 'configured', 'bindings': [(name, 5577)], 'port': 5577}
            rows = self.rows(SUMMARY, menu_state.installed(backend=found))
            self.assertIn(words, self.find(rows, 'Backend port')[1], name)

    def test_a_port_published_on_another_loopback_address_is_not_exposed(self):
        for published, words in (
            (['127.0.0.2'], 'listening on loopback only'),
            (['127.0.0.1', '::1'], 'listening on loopback only'),
            (['127.0.0.2', '192.0.2.7'], 'reachable on other addresses'),
            ([''], 'reachable on other addresses'),
            (['::'], 'reachable on other addresses'),
        ):
            ports = {'5577/tcp': [{'HostIp': a, 'HostPort': '5600'} for a in published]}
            check = health.Check.__new__(health.Check)
            check.ui = SimpleNamespace(t=lambda zh, en: en)
            check.target, check.env, check.rows = SimpleNamespace(kind='docker'), {}, []
            check.info = {'NetworkSettings': {'Ports': ports}, 'HostConfig': {'NetworkMode': 'x'}}
            check.state, check.summary = menu_state.installed(), None
            check.network()
            self.assertIn(words, self.find(check.rows, 'Backend port')[1], published)

    def test_unverified_addresses_are_not_called_verified(self):
        rows = self.rows(SUMMARY, menu_state.installed(real_ip='configured'))
        level, text = self.find(rows, 'Real client IP')
        self.assertEqual(level, 'warn')
        self.assertIn('not verified', text)

    def test_every_supported_method_is_covered(self):
        types = (ROOT / 'captcha/types.js').read_text().split('[', 1)[1].split(']', 1)[0]
        self.assertEqual(set(health.PROVIDERS), {t.strip(" '") for t in types.split(',')})


class Tianai(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.host = Path(work.name) / 'electerm-web'
        self.host.mkdir()
        self.target = Target('source', self.host, 'x.service')
        self.runtime = self.target.destination / '.runtime'
        java = self.runtime / 'jre/bin/java'
        java.parent.mkdir(parents=True)
        java.write_text('java')
        java.chmod(0o755)
        (self.runtime / 'tianai-enabled').touch()
        from manager.backups import file_digest

        self.manifest = {'bin/java': {'size': 4, 'sha256': file_digest(java), 'exec': True}}
        (self.runtime / 'jre.manifest.json').write_text(
            json.dumps({'version': 1, 'files': self.manifest})
        )
        (self.target.destination / 'package.json').write_text('{"version":"0.14.2"}')
        (self.target.destination / common_marker()).write_text('x')
        jar = self.target.destination / 'runtime'
        jar.mkdir()
        (jar / 'tianai-service.jar').write_text('jar')
        (jar / 'SHA256SUMS').write_text(file_digest(jar / 'tianai-service.jar') + '  x\n')
        for module in (report, consent):
            module.reset()
            self.addCleanup(module.reset)

    def summary(self, types, **changes):
        return {**SUMMARY, 'captcha': {'types': types, 'saved': True}, **changes}

    def test_state_and_integrity_from_files_alone(self):
        with patch.object(subprocess, 'run', side_effect=AssertionError('a process was started')):
            self.assertEqual(components.runtime_state(self.target.destination), 'installed')
            self.assertEqual(
                components.runtime_state(self.target.destination, deep=True), 'installed'
            )
            (self.runtime / 'jre/bin/java').write_text('jawa')
            self.assertEqual(components.runtime_state(self.target.destination), 'installed')
            self.assertEqual(
                components.runtime_state(self.target.destination, deep=True), 'damaged'
            )
            (self.runtime / 'jre/bin/java').chmod(0o644)
            self.assertEqual(components.runtime_state(self.target.destination), 'damaged')
            self.assertEqual(components.runtime_fault(self.target.destination), 'permissions')

    def test_a_wrong_owner_and_read_only_storage_have_their_own_diagnosis(self):
        destination = self.target.destination
        java = self.runtime / 'jre/bin/java'
        java.unlink()
        self.assertIsNone(components.runtime_fault(destination), 'only missing')
        mounted = SimpleNamespace(f_flag=os.ST_RDONLY)
        with patch.object(os, 'statvfs', return_value=mounted):
            self.assertEqual(components.runtime_fault(destination), 'read-only')
        java.write_text('java')
        java.chmod(0o755)
        real = Path.lstat

        def foreign(path):
            info = real(path)
            if path != self.runtime / 'jre':
                return info
            return SimpleNamespace(st_uid=info.st_uid + 1, st_mode=info.st_mode)

        with patch.object(Path, 'lstat', foreign):
            self.assertEqual(components.runtime_fault(destination), 'wrong-owner')
        with patch.object(Path, 'lstat', side_effect=PermissionError):
            self.assertEqual(components.runtime_fault(destination), 'permissions')
        self.assertIsNone(components.runtime_fault(destination))
        (self.runtime / 'jre.manifest.json').write_text('{"version": 1, "files": null}')
        self.assertEqual(components.runtime_fault(destination), 'unrecorded')
        # Each has its own words and its own way out, in both languages; none
        # asks for a change of modes or owners by hand.
        texts = [text for pair in health.RUNTIME_FAULTS.values() for text in pair]
        self.assertEqual(len(set(texts)), 10)
        for text in texts:
            self.assertNotRegex(text, 'chmod|chown')

    def test_a_repair_carries_over_only_an_intact_runtime(self):
        stage = self.host / 'stage'
        stage.mkdir()
        self.assertIs(components.carry_over(self.target.destination, stage), True)
        self.assertEqual((stage / '.runtime/jre/bin/java').read_text(), 'java')
        shutil.rmtree(stage)
        stage.mkdir()
        java = self.runtime / 'jre/bin/java'
        java.chmod(0o600)
        self.assertIs(components.carry_over(self.target.destination, stage), False)
        self.assertFalse((stage / '.runtime').exists())
        self.assertEqual(stat.S_IMODE(java.stat().st_mode), 0o600, 'the old one is left as it is')
        java.chmod(0o755)
        with patch.object(shutil, 'copytree', side_effect=PermissionError):
            self.assertIs(components.carry_over(self.target.destination, stage), False)
        with patch.object(Path, 'is_file', side_effect=PermissionError):
            self.assertIs(components.runtime_present(self.target.destination), True)

    def test_sleeping_and_running_are_seen_without_waking_it(self):
        with patch.object(components, 'runtime_running', return_value=False):
            self.assertEqual(status.tianai(self.target), 'sleeping')
            self.assertEqual(status.tianai(self.target, service='stopped'), 'stopped')
        with patch.object(components, 'runtime_running', return_value=True):
            self.assertEqual(status.tianai(self.target), 'running')
        self.assertIs(components.runtime_running(self.target), False)

    def test_a_required_or_unreadable_policy_blocks_the_removal(self):
        for summary in (
            self.summary(['tianai']),
            self.summary(['image', 'tianai']),
            {'present': False, 'captcha': {'types': ['tianai']}, 'tianai': {'external': False}},
            {'present': True, 'paired': False},
            None,
        ):
            with patch.object(Target, 'settings_summary', lambda self, s=summary: s):
                with self.assertRaises(common.InstallError):
                    components.plan_removal(self.target, consent.Plan('t'))
        self.assertTrue(self.runtime.is_dir())

    def test_only_the_private_runtime_is_removed(self):
        with patch.object(Target, 'settings_summary', lambda self: SUMMARY):
            plan = consent.Plan('t')
            components.plan_removal(self.target, plan)
            self.assertIn('any other Java on this system', plan.render())
            components.remove_runtime(self.target)
        self.assertFalse(self.runtime.exists())
        self.assertTrue((self.target.destination / 'runtime/tianai-service.jar').is_file())
        self.assertEqual(components.runtime_state(self.target.destination), 'absent')
        # A later upgrade has nothing to bring back.
        self.assertFalse(components.runtime_present(self.target.destination))

    def test_a_policy_that_changed_meanwhile_stops_it(self):
        answers = iter([SUMMARY, self.summary(['tianai'])])
        with patch.object(Target, 'settings_summary', lambda self: next(answers)):
            components.plan_removal(self.target, consent.Plan('t'))
            with self.assertRaisesRegex(common.InstallError, 'nothing was removed'):
                components.remove_runtime(self.target)
        self.assertTrue(self.runtime.is_dir())


def common_marker():
    from manager import deploy

    return deploy.MARKER


def site(domain):
    return {
        'domain': domain,
        'config': Path('/etc/nginx/conf.d/a.conf'),
        'configs': [Path('/etc/nginx/conf.d/a.conf')],
        'real_ip': None,
        'target': {'address': '127.0.0.1', 'port': 443, 'proxy_protocol': False},
        'ignored': ['/etc/nginx/conf.d/z.conf:3'],
    }


TRUST = {
    'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
    'PLUS_TRUSTED_PROXY_IPS': '127.0.0.1',
    'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64,
}


class DetectAndVerify(unittest.TestCase):
    def run_diagnosis(
        self, trust=TRUST, refused=(), failing=(), condition='current', code='proxy-proof-failed', status=404,
        past=lambda work: None,
    ):  # fmt: skip
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.record = Path(work.name)
        past(self.record)
        helper = self.record / 'helper-dir' / 'helper'
        helper.parent.mkdir()
        target = SimpleNamespace(answers=lambda: 'loaded', kind='source')

        def proof(domain, listen=None):
            if domain in failing:
                raise nginx_route.ProofFailed(domain, 'no proof', code, status)
            return True

        changed = AssertionError('the diagnosis changed something')
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (diagnosis, 'nginx_identity', lambda: ('Standard Linux', Path('/usr/sbin/nginx'), [], 'unit', 10)),
                (nginx_route, 'loaded_files', lambda *a: {'/etc/nginx/nginx.conf': ''}),
                (diagnosis, 'helper_of', lambda target: helper),
                (diagnosis, 'record_dir', lambda target: self.record),
                (diagnosis, 'trust_of', lambda target: trust),
                (diagnosis, 'live', lambda target: ({}, 5577)),
                (nginx_route, 'detect_sites', lambda env, port, domain=None, helper=None: {
                    'sites': [site('a.example'), site('b.example')],
                    'skipped': [('c.example', 'This site is served over IPv6 only, which the end-to-end check cannot reach')],
                }),
                (root_helper, 'helper_condition', lambda helper: condition),
                (nginx_route, 'survey_domains', lambda domains, helper, admin=False: {
                    d: {'target': None if d in refused else site(d)['target'], 'refused': 'nginx-site-changed' if d in refused else None, 'before': None}
                    for d in domains
                }),
                (nginx_route, 'proof_check', proof),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            for obj, name in ((common, 'run'), (root_helper, 'helper_call')):
                stack.enter_context(patch.object(obj, name, side_effect=changed))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}))
            rows, result = diagnosis.run(target, ('info', 'permission'))
        return rows, result

    def test_everything_is_covered_and_nothing_changed(self):
        rows, result = self.run_diagnosis()
        text = '\n'.join(t for _, _, t in rows)
        for words in (
            'Standard Linux', 'Effective configuration', '127.0.0.1:5577', 'https://a.example',
            'https://b.example', 'behind a CDN', 'IPv6 only', 'ignores a duplicate server_name',
            'Repair helper: from this release', 'permission', 'Trusted proxy: 127.0.0.1',
            'a.example: verified', 'outside network',
        ):  # fmt: skip
            self.assertIn(words, text)
        self.assertEqual(result['verified'], ['a.example', 'b.example'])
        self.assertNotIn('a' * 64, text)

    def test_domains_are_judged_one_by_one(self):
        rows, result = self.run_diagnosis(refused=['b.example'])
        self.assertEqual(result['verified'], ['a.example'])
        self.assertEqual(result['refused'], [('b.example', 'nginx-site-changed')])
        self.assertEqual(verification.state(TRUST, verification.load(self.record)), 'partial')
        rows, result = self.run_diagnosis(failing=['a.example', 'b.example'])
        self.assertEqual(result['verified'], [])
        self.assertEqual(verification.state(TRUST, verification.load(self.record)), 'failed')

    def test_a_domain_that_no_longer_leads_here_is_not_dropped_silently(self):
        def past(work, *domains):
            verification.save(work, TRUST, {'verified': domains, 'refused': []}, 'terminal')

        rows, result = self.run_diagnosis(past=lambda work: past(work, 'a.example', 'b.example', 'c.example', 'd.example'))  # fmt: skip
        # c.example has a site, which is named with its reason.
        self.assertEqual(result['gone'], ['d.example'])
        (level, text), = [(level, text) for _, level, text in rows if text.startswith('d.example')]  # fmt: skip
        self.assertEqual(level, 'warn')
        self.assertIn('no longer counted', text)
        record = verification.load(self.record)
        self.assertEqual(record['verified'], ['a.example', 'b.example'])
        self.assertEqual(self.run_diagnosis()[1]['gone'], [])

    def test_no_answer_is_neither_a_failure_nor_a_reason_to_repair(self):
        silent = [(code, None) for code in verification.UNANSWERED]
        for code, answer in (*silent, ('proof-http-error', 502), ('proof-http-error', 500)):
            rows, result = self.run_diagnosis(failing=['b.example'], code=code, status=answer)
            self.assertEqual((result['verified'], result['unanswered']), (['a.example'], ['b.example']))  # fmt: skip
            (level, text), = [(level, text) for _, level, text in rows if text.startswith('b.example: cannot')]  # fmt: skip
            self.assertEqual(level, 'warn')
            self.assertIn('no reason to repair again', text)
            # What a repair would say of itself does not belong here.
            self.assertNotIn('rolled back', text)
            # Its reason is named, and nothing calls this a complete check.
            self.assertIn(f'Nginx answers with HTTP {answer}' if answer else diagnosis.SILENT[code].split(' / ')[1], text)  # fmt: skip
            record = verification.load(self.record)
            self.assertEqual((record['refused'], record['unanswered']), ([], ['b.example']))
            self.assertEqual(record['targets']['b.example']['port'], 443)
            self.assertEqual(verification.state(TRUST, record), 'partial')
            self.assertIsNone(verification.full(record))
        rows, _ = self.run_diagnosis(failing=['b.example'])
        self.assertIn('failed: the site answers, but without a valid private proof; Repair Now from the Terminal writes the proxy configuration again', '\n'.join(t for _, _, t in rows))  # fmt: skip
        # Both visitors got the proof: what is known of it, and no more.
        rows, result = self.run_diagnosis(failing=['b.example'], code=verification.NOT_DISTINCT)
        self.assertEqual(result['refused'], [('b.example', verification.NOT_DISTINCT)])
        (level, text), = [(level, text) for _, level, text in rows if text.startswith('b.example: failed')]  # fmt: skip
        self.assertEqual(level, 'error')
        self.assertIn('it could not be confirmed that two sources are told apart; Repair Now from the Terminal', text)  # fmt: skip
        self.assertNotRegex(text, 'panel|does not carry|without')

    def test_without_trust_or_helper_nothing_is_verified(self):
        rows, result = self.run_diagnosis(trust={})
        self.assertIsNone(result)
        self.assertIsNone(verification.load(self.record))
        rows, result = self.run_diagnosis(condition='modified')
        self.assertIsNone(result)
        self.assertTrue([1 for _, level, _ in rows if level == 'error'])


class Verification(unittest.TestCase):
    def test_a_record_counts_only_for_the_trust_it_was_made_for(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            result = {'verified': ['a.example'], 'refused': []}
            verification.save(folder, TRUST, result, 'terminal')
            record = verification.load(folder)
            self.assertNotIn('a' * 64, (folder / verification.FILE).read_text())
            self.assertEqual(verification.state(TRUST, record), 'verified')
            for key, value in (
                ('PLUS_TRUSTED_PROXY_IPS', '192.0.2.1'),
                ('PLUS_TRUSTED_PROXY_TOKEN', 'b' * 64),
            ):
                self.assertEqual(verification.state({**TRUST, key: value}, record), 'configured')
            self.assertEqual(verification.state({}, record), 'not-configured')
            self.assertEqual(verification.state(TRUST, None), 'configured')
            self.assertEqual(verification.state({'PLUS_LOGIN_IP_SOURCE': 'direct'}, None), 'direct')

    @staticmethod
    def looked(answers):
        """ask() with fixed answers: (domain -> answer or (answer, why))."""

        def look(domain, target, proved):
            answer = answers[domain]
            return answer if isinstance(answer, tuple) else (answer, None)

        return look

    def record(self, folder, **more):
        result = {'verified': ['a.example', 'b.example'], 'refused': [], **more}
        result['targets'] = {'a.example': {'address': '127.0.0.1', 'port': 8443}}
        return verification.save(folder, TRUST, result, 'terminal')

    def test_verified_means_that_the_proof_holds_now(self):
        with tempfile.TemporaryDirectory() as work:
            record = self.record(Path(work))
            partial = self.record(Path(work), refused=[('c.example', 'nginx-route-unsupported')])
            before = sorted((p.name, p.stat().st_mtime_ns) for p in Path(work).iterdir())
            for proved, answers, state in (
                (record, ('holds', 'holds'), 'verified'),
                (partial, ('holds', 'holds'), 'partial'),
                # a panel wrote one site again
                (record, ('holds', 'lost'), 'stale'),
                (partial, ('lost', 'unknown'), 'stale'),
                # Nginx is stopped
                (record, ('unknown', 'unknown'), 'unconfirmed'),
                (record, ('holds', 'unknown'), 'unconfirmed'),
            ):
                look = dict(zip(('a.example', 'b.example'), answers))
                with self.subTest(answers=answers):
                    left = [['c.example', 'nginx-route-unsupported']] if proved is partial else []
                    found = verification.now(TRUST, proved, self.looked(look))
                    each = [(d, answer, None) for d, answer in look.items()]
                    self.assertEqual(found, (state, each + [(d, 'left', code) for d, code in left]))
                    shown = verification.report(TRUST, proved, self.looked(look))
                    self.assertEqual(shown['domains'], [list(x) for x in look.items()])
                    self.assertEqual((shown['state'], shown['refused']), ('in-force', left))
                    self.assertLessEqual(shown['checked'], time.time())
            # not asked at all when the record is not for the present trust
            nothing = AssertionError('asked')
            with patch.object(verification, 'ask', side_effect=nothing):
                self.assertEqual(verification.now({}, record), ('not-configured', []))
                for trust, kept, standing in (
                    ({}, record, 'off'),
                    ({'PLUS_LOGIN_IP_SOURCE': 'direct'}, record, 'off'),
                    ({**TRUST, 'PLUS_TRUSTED_PROXY_TOKEN': 'b' * 64}, record, 'changed'),
                    (TRUST, None, 'unrecorded'),
                    ({}, None, 'off'),
                ):
                    shown = verification.report(trust, kept)
                    self.assertEqual((shown['state'], shown['domains']), (standing, []))
            after = sorted((p.name, p.stat().st_mtime_ns) for p in Path(work).iterdir())
            self.assertEqual(before, after, 'reading a state writes nothing')

    def test_one_look_asks_as_two_visitors_once_where_nginx_listens(self):
        sent = []

        def request(domain, target, path, source='127.0.0.2', headers=(), seconds=10):
            sent.append((domain, target['address'], target['port'], path, seconds))
            asked.append(source)
            self.assertEqual(headers, nginx_route.FORGED)
            if isinstance(answer, Exception):
                raise answer
            return (answer if source == '127.0.0.2' else 404), True

        for answer, meaning in (
            (204, 'holds'), (404, 'lost'), (200, 'lost'), (302, 'lost'),
            (500, 'unknown'), (502, 'unknown'), (503, 'unknown'), (504, 'unknown'), (429, 'unknown'),
            (nginx_route.ProofFailed('a.example', 'refused', 'proof-connect-failed'), 'unknown'),
            (FileNotFoundError('curl'), 'unknown'),
        ):  # fmt: skip
            waits = AssertionError('a look does not wait')
            with self.subTest(answer=answer), patch.object(nginx_route, 'request', request), patch.object(nginx_route.time, 'sleep', side_effect=waits):  # fmt: skip
                asked, target = [], {'address': '192.0.2.4', 'port': 8443}
                found, why = verification.ask('a.example', target)
                self.assertEqual(found, meaning)
                self.assertEqual(asked, ['127.0.0.2', '127.0.0.3'][: 2 if answer == 204 else 1])
                if isinstance(answer, int) and meaning == 'unknown':
                    self.assertEqual(why, f'http-{answer}')
        expected = ('a.example', '192.0.2.4', 8443, nginx_route.PROOF_PATH, verification.SECONDS)
        self.assertEqual(set(sent), {expected})

    def test_half_a_proof_is_none_whatever_was_proved_before(self):
        def request(domain, target, path, source='127.0.0.2', headers=(), seconds=10):
            asked.append(source)
            return answers[source], True

        refused, lost = ('left', 'proxy-proof-failed'), ('lost', None)
        alike = verification.NOT_DISTINCT
        for first, second, meaning, before in (
            (204, 404, ('holds', None), ('holds', None)),
            # The site sends the proof, but the same address for everybody.
            (204, 204, ('left', alike), ('lost', alike)),
            (404, 404, refused, lost),
            (502, 404, ('unknown', 'http-502'), ('unknown', 'http-502')),
            # The refusal that completes the proof was never seen.
            *((204, code, *[('unknown', f'http-{code}')] * 2) for code in (429, *range(500, 600))),
            *((code, 404, *[('unknown', f'http-{code}')] * 2) for code in (429, *range(500, 600))),
            # Any other answer is a refusal, as before: a site may have a page of its own for 404.
            *(
                (204, code, ('holds', None), ('holds', None))
                for code in (200, 301, 302, 400, 401, 403, 410, 421, 428, 430, 444, 499)
            ),
            *((code, 404, refused, lost) for code in (200, 301, 403, 428, 430, 499)),
        ):
            answers = {'127.0.0.2': first, '127.0.0.3': second}
            for proved, expected in ((False, meaning), (True, before)):
                asked = []
                with self.subTest(first=first, second=second, proved=proved), patch.object(nginx_route, 'request', request):  # fmt: skip
                    self.assertEqual(verification.ask('b.example', {}, proved), expected)
                    self.assertEqual(asked, ['127.0.0.2', '127.0.0.3'][: 2 if first == 204 else 1])
        # A repair waits for a rate limit or an error to pass before it judges.
        answers = {'127.0.0.2': [500, 204], '127.0.0.3': [429, 599, 404]}
        with patch.object(nginx_route, 'request', lambda d, t, p, source, **k: (answers[source].pop(0), True)), patch.object(nginx_route.time, 'sleep'):  # fmt: skip
            self.assertTrue(nginx_route.proof_check('b.example'))

    def test_every_domain_in_question_is_named_once_with_its_state(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            check = {
                'verified': ['a.example'], 'unanswered': ['b.example'],
                'refused': [('c.example', 'proxy-proof-failed'), ('d.example', 'nginx-route-unsupported')],
            }  # fmt: skip
            record = verification.save(folder, TRUST, check, 'check')
            answers = {'a.example': 'holds', 'b.example': ('unknown', 'proof-timeout')}
            present = ['a.example', 'b.example', 'c.example', 'e.example']
            state, found = verification.now(TRUST, record, self.looked(answers), present)
            self.assertEqual(state, 'unconfirmed')
            self.assertEqual(found, [
                ('a.example', 'holds', None), ('b.example', 'unknown', 'proof-timeout'),
                ('c.example', 'left', 'proxy-proof-failed'), ('e.example', 'unchecked', None),
            ])  # fmt: skip
            shown = verification.report(TRUST, record, self.looked(answers), present)
            self.assertEqual(shown['domains'], [['a.example', 'holds'], ['b.example', 'unknown', 'proof-timeout'], ['e.example', 'unchecked']])  # fmt: skip
            self.assertEqual(shown['refused'], [['c.example', 'proxy-proof-failed']])
            self.assertIs(shown['listed'], True)
            # Nginx cannot be read: nothing is called new, or gone.
            _, found = verification.now(TRUST, record, self.looked(answers))
            self.assertEqual([d for d, *_ in found], ['a.example', 'b.example', 'c.example', 'd.example'])  # fmt: skip
            # Its site was removed: the default server answers without the proof.
            state, found = verification.now(TRUST, record, self.looked({**answers, 'a.example': 'lost'}), ['b.example'])  # fmt: skip
            self.assertEqual(found, [('a.example', 'gone', None), ('b.example', 'unknown', 'proof-timeout')])  # fmt: skip
            # Never called complete, whatever answers later.
            state, _ = verification.now(TRUST, record, self.looked({**answers, 'b.example': 'holds'}), present)  # fmt: skip
            self.assertEqual(state, 'partial')

    def test_only_a_complete_verification_is_dated_as_one(self):
        with tempfile.TemporaryDirectory() as work, patch.object(
            verification.time, 'time'
        ) as clock:
            folder = Path(work)

            def at(second, by='check', **result):
                clock.return_value = second
                record = verification.save(folder, TRUST, {'verified': [], 'refused': [], **result}, by)  # fmt: skip
                self.assertEqual(verification.load(folder), record)
                return verification.full(record)

            first = {'at': 1000, 'domains': ['a.example']}
            self.assertEqual(at(1000, 'console', verified=['a.example']), first)
            # More domains, not all of them proved: the date stays that of the first.
            self.assertEqual(at(2000, verified=['a.example'], unanswered=['b.example']), first)
            self.assertEqual(at(3000, verified=['a.example'], refused=[('b.example', 'proxy-proof-failed')]), first)  # fmt: skip
            self.assertEqual(at(4000, unanswered=['a.example', 'b.example']), first)
            both = {'at': 5000, 'domains': ['a.example', 'b.example']}
            self.assertEqual(at(5000, verified=['a.example', 'b.example']), both)
            # Another trust: what was true before says nothing about it.
            other = {**TRUST, 'PLUS_TRUSTED_PROXY_TOKEN': 'b' * 64}
            record = verification.save(folder, other, {'verified': [], 'refused': [], 'unanswered': ['a.example']}, 'check')  # fmt: skip
            self.assertIsNone(verification.full(record))
            self.assertEqual(verification.state(other, record), 'unconfirmed')
            # Put back on purpose, which nothing but the restore itself says.
            clock.return_value = 6000
            verification.restored(folder)
            record = verification.load(folder)
            shown = verification.report({}, record)
            self.assertEqual((shown['state'], shown['at'], shown['full']), ('restored', 6000, None))
            self.assertEqual(verification.state(TRUST, record), 'configured')
            self.assertIsNone(verification.last_repair(record))

    def test_records_of_earlier_releases_claim_no_more_than_they_knew(self):
        old = {'version': 1, 'at': 5, 'trust': verification.digest(TRUST), 'targets': {}}
        with tempfile.TemporaryDirectory() as work:
            for record, full, state in (
                ({'by': 'console', 'verified': ['a.example'], 'refused': []}, ['a.example'], 'verified'),
                ({'by': 'check', 'verified': ['a.example'], 'refused': [], 'unanswered': ['b.example']}, None, 'partial'),
                ({'by': 'console', 'verified': ['a.example'], 'refused': [['b.example', 'nginx-route-unsupported']]}, None, 'partial'),
                # v0.16.0 noted a site without an answer as one that failed.
                ({'by': 'check', 'verified': [], 'refused': [['a.example', 'proof-timeout']]}, None, 'unconfirmed'),
                ({'by': 'check', 'verified': [], 'refused': [['a.example', 'proof-timeout'], ['b.example', 'proxy-proof-failed']]}, None, 'failed'),
                # Not a record this program ever wrote.
                ({'by': 'check', 'verified': [], 'refused': [7, ['x'], ['a.example', None]], 'full': 'yes'}, None, 'failed'),
            ):  # fmt: skip
                (Path(work) / verification.FILE).write_text(json.dumps({**old, **record}))
                loaded = verification.load(Path(work))
                found = verification.full(loaded)
                self.assertEqual(found and found['domains'], full, record)
                self.assertEqual(verification.state(TRUST, loaded), state, record)

    def test_a_check_does_not_forget_what_was_proved(self):
        with tempfile.TemporaryDirectory() as work, patch.object(
            verification.time, 'time'
        ) as clock:
            folder = Path(work)
            clock.return_value = 1000
            self.record(folder)
            clock.return_value = 2000
            check = {
                'verified': ['a.example'],
                'refused': [('d.example', 'nginx-route-unsupported')],
                'unanswered': ['b.example', 'c.example'],
                'targets': {'a.example': {'port': 9}},
            }
            record = verification.save(folder, TRUST, check, 'check')
            self.assertEqual(record['verified'], ['a.example', 'b.example'])
            self.assertEqual(record['refused'], [['d.example', 'nginx-route-unsupported']])
            self.assertEqual(record['unanswered'], ['c.example'])
            self.assertEqual(record['targets'], {'a.example': {'port': 9}})
            # Not everything was proved again: the date is that of the proof.
            self.assertEqual(record['at'], 1000)
            # A site that lost the proof is still one that had it.
            check = {'verified': ['a.example'], 'refused': [('b.example', 'proxy-proof-failed')]}
            record = verification.save(folder, TRUST, check, 'check')
            found = verification.now(TRUST, record, self.looked({'a.example': 'holds', 'b.example': 'lost'}))  # fmt: skip
            self.assertEqual(found, ('stale', [('a.example', 'holds', None), ('b.example', 'lost', None)]))  # fmt: skip
            # Everything proved again: today's date. Another trust: nothing kept.
            check = {'verified': ['a.example', 'b.example'], 'refused': []}
            self.assertEqual(verification.save(folder, TRUST, check, 'check')['at'], 2000)
            check = {'verified': [], 'refused': [], 'unanswered': ['b.example']}
            other = {**TRUST, 'PLUS_TRUSTED_PROXY_TOKEN': 'b' * 64}
            self.assertEqual(verification.save(folder, other, check, 'check')['verified'], [])

    def test_the_last_repair_is_a_fact_of_its_own(self):
        with tempfile.TemporaryDirectory() as work:
            folder, good = Path(work), {'verified': ['a.example'], 'refused': []}
            self.assertIsNone(verification.last_repair(verification.load(folder)))
            # A first repair that failed and was undone leaves no proof behind.
            verification.failed(folder, 'console', 'nginx-test-failed')
            record = verification.load(folder)
            self.assertEqual(verification.state({}, record), 'not-configured')
            self.assertEqual(verification.state(TRUST, record), 'configured')
            self.assertEqual(verification.current(record), [])
            self.assertEqual(verification.report(TRUST, record)['state'], 'unrecorded')
            self.assertEqual(verification.last_repair(record)['result'], 'failed')
            verification.save(folder, TRUST, good, 'console')
            self.assertEqual(verification.last_repair(verification.load(folder))['by'], 'console')
            # A check is not a repair, and a failed one takes no proof back.
            verification.save(folder, TRUST, good, 'check')
            self.assertEqual(verification.last_repair(verification.load(folder))['by'], 'console')
            verification.failed(folder, 'terminal', 'proxy-proof-failed')
            record = verification.load(folder)
            self.assertEqual(verification.state(TRUST, record), 'verified')
            self.assertEqual(verification.last_repair(record)['code'], 'proxy-proof-failed')
            # Records of earlier releases.
            old = {'version': 1, 'at': 5, 'by': 'terminal', 'verified': ['a.example'], 'refused': [['b.example', 'x']]}  # fmt: skip
            self.assertEqual(verification.last_repair(old), {'at': 5, 'by': 'terminal', 'result': 'partial'})  # fmt: skip
            self.assertIsNone(verification.last_repair({**old, 'by': 'check'}))

    def surfaces(self, answers, trust=TRUST):
        """What the menu says, and what the console is told, of one record."""
        spec = importlib.util.spec_from_file_location('ua', ROOT / 'scripts' / 'update-agent.py')
        agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        with tempfile.TemporaryDirectory() as work, contextlib.ExitStack() as stack:
            self.record(Path(work))
            before = sorted((p.name, p.stat().st_mtime_ns) for p in Path(work).iterdir())
            for obj, name, value in (
                (verification, 'ask', self.looked(answers)),
                (backups, 'proxy_trust', lambda target: trust),
                (diagnosis, 'record_dir', lambda target: Path(work)),
            ):
                stack.enter_context(patch.object(obj, name, value))
            found = status.real_ip(SimpleNamespace(kind='source'))
            last = found['last_repair']
            self.assertEqual((last['by'], last['result']), ('terminal', 'completed'))
            proof = agent.proof_details(Path(work), trust)['proof']
            after = sorted((p.name, p.stat().st_mtime_ns) for p in Path(work).iterdir())
            self.assertEqual(before, after, 'reading a state writes nothing')
        values = {'version': 'x', 'extension': 'loaded', **found}
        text, warned = {}, {}
        for lang in ('zh', 'en'):
            ui = tui.UI(io.StringIO(), lang, False)
            text[lang] = status.real_ip_text(ui, values)
            warned[lang] = ' '.join(status.warnings(ui, values))
        return found['real_ip'], text, warned, proof

    def test_every_surface_says_the_same_after_a_panel_wrote_the_site_again(self):
        state, text, warned, proof = self.surfaces({'a.example': 'holds', 'b.example': 'lost'})
        self.assertEqual(state, 'stale')
        self.assertIn('1 个已验证，1 个已失效', text['zh'])
        self.assertIn('b.example', text['en'])
        # the good site is not hidden by the lost one
        self.assertIn('a.example: holds now', text['en'])
        self.assertNotIn('a.example', warned['en'])
        self.assertIn('立即修复', warned['zh'])
        self.assertIn('Repair Now', warned['en'])
        self.assertEqual(proof['domains'], [['a.example', 'holds'], ['b.example', 'lost']])
        silent = ('unknown', 'proof-timeout')
        state, text, warned, proof = self.surfaces({'a.example': 'holds', 'b.example': silent})
        self.assertEqual(state, 'unconfirmed')
        self.assertIn('check that the site and Nginx can be reached', warned['en'])
        self.assertIn('no reason to repair again', warned['en'])
        self.assertIn('1 verified, 1 not confirmed (b.example: it does not answer in time; a.example: holds now; last complete check', text['en'])  # fmt: skip
        state, text, warned, proof = self.surfaces({'a.example': 'lost', 'b.example': silent})
        self.assertEqual(state, 'stale')
        self.assertIn(
            'a.example：能够应答，但不再有有效的私有证明；b.example：它没有在规定时间内应答',
            text['zh'],
        )
        self.assertIn(
            'a.example was verified before and answers, but no longer with a valid private proof',
            warned['en'],
        )
        self.assertIn('b.example cannot be confirmed now', warned['en'])
        state, text, warned, proof = self.surfaces({'a.example': 'holds', 'b.example': 'holds'})
        self.assertEqual((state, warned['en']), ('verified', ''))
        self.assertIn('last complete check', text['en'])
        # restored since: the record is not for the present trust
        state, text, warned, proof = self.surfaces({}, trust={})
        self.assertEqual((state, proof['state']), ('not-configured', 'off'))


class TerminalRepair(unittest.TestCase):
    def test_the_console_grant_is_neither_needed_nor_used(self):
        found = {
            'domain': 'a.example', 'domains': ['a.example', 'b.example'], 'port': 5577,
            'gateway': '192.0.2.1', 'network': 'n', 'helper': '/x/helper', 'config': '/c',
            'skipped': [], 'ignored': [], 'existing': {}, 'source': 'Nginx', 'real_ip': None,
            'sites': [{'domain': d, 'configs': [f'/etc/nginx/{d}.conf']} for d in ('a.example', 'b.example')],
        }  # fmt: skip
        dep = SimpleNamespace(home=Path('/x'), standalone=True, compose=Path('/x/c'), service='s', project='p')  # fmt: skip
        result = {
            'verified': ['a.example'], 'refused': [('b.example', 'nginx-route-unsupported')],
            'untrusted': [], 'ignored': [],
        }  # fmt: skip
        for module in (report, consent):
            module.reset()
            self.addCleanup(module.reset)
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (docker_cli, 'require_root', lambda what: None),
                (docker_host, 'deployment', lambda args: (dep, {})),
                (docker_cli, 'registered', lambda dep: True),
                (docker_job, 'assess', lambda dep, domain: found),
                (docker_job, 'install_helper', lambda found: None),
                (docker_job, 'repair', lambda dep, found, progress, web: self.assertFalse(web) or result),
                (docker_cli.results, 'snapshot', lambda target: {'answers': 'loaded'}),
                (docker_cli.results, 'settled', lambda target, wanted: wanted),
                (docker_cli.results, 'service_text', lambda target: 'active'),
                (docker_cli.Target, 'registered', lambda target: False),
                (docker_host, 'capabilities', lambda home: self.fail('read the console grant')),
                (docker_host, 'save_capabilities', lambda home, caps: self.fail('changed it')),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}))
            shown = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertTrue(docker_cli.run_repair(SimpleNamespace(domain=None, yes=True)))
            text, status_then = report.render(), report.status()
            # One that failed: "the previous deployment is back" only without
            # anything left to undo.
            for left, words in (
                (False, 'Verified: the previous deployment is back'),
                (True, 'Failed: the previous state could not be confirmed'),
            ):
                error = docker_job.JobError('rollback-incomplete' if left else 'proof-http-error')
                with patch.object(docker_job, 'repair', side_effect=error), patch.object(
                    docker_job, 'journal_exists', lambda home, left=left: left
                ), self.assertRaises(docker_job.JobError):
                    docker_cli.run_repair(SimpleNamespace(domain=None, yes=True))
                self.assertIn('Rollback status: ' + words, report.render())
        # The plan names every file it changes, not only the first one.
        for name in ('a.example', 'b.example'):
            self.assertIn(f'{name} → /etc/nginx/{name}.conf', shown.getvalue())
        # Domains are reported separately: one repaired, one left as it was.
        self.assertEqual(status_then, 'partial')
        self.assertIn('Real client address: a.example: Verified over HTTPS', text)
        self.assertIn('Real client address: b.example: NOT repaired', text)

    def test_restoring_explains_a_conflict(self):
        exc = root_helper.HelperFailed('Web repair helper: site-edited', 'site-edited')
        from manager import messages

        self.assertIn('edited', messages.explain(exc, 'en'))
        self.assertIn('修改', messages.explain(exc, 'zh'))
        self.assertTrue(callable(terminal_setup.describe_restore))


if __name__ == '__main__':
    unittest.main()
