"""Job error codes, stale queue recovery and backup retention (offline)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import install as m  # noqa: E402
import job_errors  # noqa: E402
from manager import common, deploy, source_install

spec = importlib.util.spec_from_file_location('agent_reliability', ROOT / 'scripts/update-agent.py')
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


class ErrorCodeTests(unittest.TestCase):
    def test_python_and_console_list_the_same_codes(self):
        text = (ROOT / 'settings/job-errors.js').read_text()
        console = set(re.findall(r"^\s*'?([a-z][a-z-]*)'?: \[", text, re.M))
        self.assertEqual(console, set(job_errors.CODES))

    def test_unknown_code_is_rejected(self):
        with self.assertRaises(ValueError):
            job_errors.JobError('free text with a /path')

    def test_failing_as_wraps_other_errors_and_keeps_job_errors(self):
        with self.assertRaises(job_errors.JobError) as wrapped:
            with job_errors.failing_as('download-failed'):
                raise subprocess.CalledProcessError(128, ['git'])
        self.assertEqual(wrapped.exception.code, 'download-failed')
        with self.assertRaises(job_errors.JobError) as kept:
            with job_errors.failing_as('download-failed'):
                raise job_errors.JobError('version-mismatch')
        self.assertEqual(kept.exception.code, 'version-mismatch')


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queue = self.root / 'online-update'
        self.queue.mkdir(mode=0o700)
        self.dest = self.root / 'installed'
        self.dest.mkdir()
        (self.dest / 'package.json').write_text('{"version":"0.6.6"}')

    def status(self):
        return json.loads((self.queue / 'status.json').read_text())

    def publish(self, age=0, unlink=True):
        temp = self.queue / '.request-fixture'
        temp.write_text(json.dumps({'id': 'a' * 36, 'tag': 'v0.6.7'}))
        temp.chmod(0o600)
        os.link(temp, self.queue / 'request.json')
        if age:
            past = time.time() - age
            os.utime(self.queue / 'request.json', (past, past))
        if unlink:
            temp.unlink()

    def test_fresh_double_link_waits_for_the_publisher(self):
        self.publish(unlink=False)
        self.assertIsNone(
            agent.process_request(
                self.queue, self.root, self.dest, ['source', 'upgrade'], lambda *a: None
            )
        )
        self.assertTrue((self.queue / 'request.json').exists())

    def test_stale_double_link_fails_and_clears_the_queue(self):
        self.publish(age=agent.STALE_REQUEST_SECONDS + 5, unlink=False)
        result = agent.process_request(
            self.queue,
            self.root,
            self.dest,
            ['source', 'upgrade'],
            lambda *a: self.fail('must not run'),
        )
        self.assertEqual(result, ('failed', None))
        self.assertEqual(self.status()['errorCode'], 'invalid-request')
        self.assertEqual([p.name for p in self.queue.iterdir() if p.name != 'status.json'], [])

    def test_job_errors_reach_status_and_other_errors_are_unexpected(self):
        for raised, code in (
            (job_errors.JobError('install-failed'), 'install-failed'),
            (RuntimeError('/secret/path'), 'unexpected'),
        ):
            with self.subTest(code=code):
                self.publish()

                def perform(*args, raised=raised):
                    raise raised

                self.assertEqual(
                    agent.process_request(
                        self.queue, self.root, self.dest, ['source', 'upgrade'], perform
                    )[0],
                    'failed',
                )
                status = self.status()
                self.assertEqual(status['errorCode'], code)
                self.assertNotIn('secret', json.dumps(status))

    def test_release_check_failure_is_coded_before_backup(self):
        with patch.object(
            agent, 'latest_stable', side_effect=urllib.error.URLError('offline')
        ), patch.object(agent, 'backup_settings') as backup:
            with self.assertRaises(job_errors.JobError) as failed:
                agent.upgrade('v0.6.7', self.root, self.dest, [])
        self.assertEqual(failed.exception.code, 'release-unavailable')
        backup.assert_not_called()

    def test_installer_exit_statuses_map_to_codes(self):
        for status, code in (
            (job_errors.EXIT_INSTALLER_BUSY, 'installer-busy'),
            (job_errors.EXIT_HEALTH_CHECK, 'health-check-failed'),
            (1, 'install-failed'),
        ):
            with self.subTest(status=status), patch.object(
                agent.subprocess, 'run', return_value=SimpleNamespace(returncode=status)
            ):
                with self.assertRaises(job_errors.JobError) as failed:
                    agent.run_installer(self.root, ['source', 'upgrade'], {})
                self.assertEqual(failed.exception.code, code)

    def test_settings_backups_keep_the_newest(self):
        backups = self.root / 'update-backups'
        backups.mkdir(mode=0o700)
        for index in range(4):
            entry = backups / f'before-{index}'
            entry.mkdir()
            os.utime(entry, (1000 + index, 1000 + index))
        (backups / 'unrelated').mkdir()
        agent.prune_settings_backups(self.root, 2)
        self.assertEqual(
            sorted(p.name for p in backups.iterdir()), ['before-2', 'before-3', 'unrelated']
        )

    def test_a_busy_helper_does_not_mark_repair_unavailable(self):
        # The helper waited for another operation and still reported busy:
        # that says nothing about the repair, so the last answer is kept.
        from proxy_repair import repair_plan, root_helper

        settings = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(settings, ignore_errors=True))
        (settings / 'proxy-repair.json').write_text('{}')
        helper = Path('/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper')
        command = ['source', 'upgrade', '--host', '/srv/h', '--systemd', 'electerm-web.service']
        answers = []

        def run(*args, **kwargs):
            code, stderr = answers.pop(0)
            return subprocess.CompletedProcess(args[0], code, None, stderr)

        agent._repair_probe_cache.clear()
        self.addCleanup(agent._repair_probe_cache.clear)
        with patch.object(
            repair_plan, 'read_plan', return_value={'domain': 'site.example'}
        ), patch.object(root_helper, 'helper_for', return_value=helper), patch(
            'proxy_config.root_owned'
        ), patch.object(root_helper, 'helper_state', return_value='current'), patch.object(
            agent.subprocess, 'run', side_effect=run
        ), patch.object(agent.time, 'monotonic', side_effect=[0, 1000, 2000, 3000]):
            answers.append((0, ''))
            self.assertEqual(agent.repair_capability(settings, command), 'site.example')
            answers.append((1, 'Proxy helper failed: helper-busy\n'))
            self.assertEqual(agent.repair_capability(settings, command), 'site.example')
            answers.append((1, 'Proxy helper failed: nginx-unavailable\n'))
            self.assertIsNone(agent.repair_capability(settings, command))
            answers.append((1, 'Proxy helper failed: helper-busy\n'))
            self.assertIsNone(agent.repair_capability(settings, command))

    def test_nginx_being_restarted_hides_the_repair_only_briefly(self):
        # The helper answered: the permission is there. A refusal by sudo is
        # remembered longer, because it does not pass by itself.
        from proxy_repair import repair_plan, root_helper

        settings = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(settings, ignore_errors=True))
        (settings / 'proxy-repair.json').write_text('{}')
        helper = Path('/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper')
        command = ['source', 'upgrade', '--host', '/srv/h', '--systemd', 'electerm-web.service']
        clock = [0]
        self.addCleanup(agent._repair_probe_cache.clear)
        for stderr, after in (
            ('Proxy helper failed: nginx-unavailable\n', agent.PROBE_TTL_HELPER),
            ('sudo: a password is required\n', agent.PROBE_TTL_FAILED),
        ):
            agent._repair_probe_cache.clear()
            answers = [(1, stderr), (0, '')]

            def run(*args, answers=answers, **kwargs):
                code, text = answers.pop(0)
                return subprocess.CompletedProcess(args[0], code, None, text)

            with patch.object(
                repair_plan, 'read_plan', return_value={'domain': 'site.example'}
            ), patch.object(root_helper, 'helper_for', return_value=helper), patch(
                'proxy_config.root_owned'
            ), patch.object(root_helper, 'helper_state', return_value='current'), patch.object(
                agent.subprocess, 'run', side_effect=run
            ), patch.object(agent.time, 'monotonic', side_effect=lambda: clock[0]):
                self.assertIsNone(agent.repair_capability(settings, command))
                clock[0] += after - 1
                self.assertIsNone(agent.repair_capability(settings, command))
                clock[0] += 2
                self.assertEqual(agent.repair_capability(settings, command), 'site.example')

    def test_probe_cache_expires_sooner_after_failure(self):
        self.assertLess(agent.PROBE_TTL_HELPER, agent.PROBE_TTL_FAILED)
        self.assertLess(agent.PROBE_TTL_FAILED, agent.PROBE_TTL_OK)
        self.assertGreaterEqual(agent.PROBE_TTL_OK, 300)


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.parent = Path(self.temp.name)
        self.dest = self.parent / 'installed'
        self.dest.mkdir()
        (self.dest / deploy.MARKER).write_text('managed\n')

    def retired(self, name, failed=False, managed=True):
        entry = self.parent / ('installed-backup-' + name)
        entry.mkdir()
        if managed:
            (entry / deploy.MARKER).write_text('managed\n')
        if failed:
            (entry / deploy.FAILED).write_text('failed\n')
        time.sleep(0.01)
        return entry

    def test_keeps_newest_known_good_and_never_failed_or_unmanaged(self):
        oldest = self.retired('a')
        failed = self.retired('b', failed=True)
        foreign = self.retired('c', managed=False)
        middle = self.retired('d')
        newest = self.retired('e')
        removed = deploy.prune_extension_backups(self.dest, 2)
        self.assertEqual(removed, [oldest.name])
        for kept in (failed, foreign, middle, newest, self.dest):
            self.assertTrue(kept.is_dir(), kept.name)

    def test_always_keeps_at_least_one_backup(self):
        only = self.retired('a')
        deploy.prune_extension_backups(self.dest, 0)
        self.assertTrue(only.is_dir())

    def test_retention_setting_is_bounded(self):
        self.assertEqual(deploy.keep_backups(None), 2)
        self.assertEqual(deploy.keep_backups('5'), 5)
        for bad in ('0', '21', 'two', '-1'):
            with self.assertRaises(common.InstallError):
                deploy.keep_backups(bad)

    def test_restore_marks_the_failed_candidate(self):
        previous = self.retired('previous')
        (self.dest / deploy.HEALTHY).write_text('stale\n')
        deploy.restore(self.dest, previous)
        failed = [p for p in self.parent.iterdir() if (p / deploy.FAILED).exists()]
        self.assertEqual(len(failed), 1)
        self.assertFalse((failed[0] / deploy.HEALTHY).exists())
        self.assertTrue((self.dest / deploy.MARKER).exists())

    def test_installer_exit_status_reflects_the_failure(self):
        for code, status in (
            ('installer-busy', job_errors.EXIT_INSTALLER_BUSY),
            ('health-check-failed', job_errors.EXIT_HEALTH_CHECK),
            (None, 1),
        ):
            state = tempfile.TemporaryDirectory()
            self.addCleanup(state.cleanup)
            with self.subTest(code=code), patch.object(
                sys, 'argv', ['install.py', 'source', 'upgrade']
            ), patch.object(m.command, 'STATE', Path(state.name)), patch.object(
                m.preflight, 'source', return_value=(Path('/srv/h'), Path('/srv/d'), '0.7.9')
            ), patch.object(
                source_install, 'source', side_effect=common.InstallError('fixture', code)
            ):
                self.assertEqual(m.main(), status)


if __name__ == '__main__':
    unittest.main()
