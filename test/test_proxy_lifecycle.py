"""Deployment-user side of the helper lifecycle: versions (F5), recovery (F4), revoke (F3).

Mocked sudo, systemctl and helper; the real ones run in
tools/ci/integration/nginx-repair.sh and helper-upgrade.sh.
"""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import job_errors
import provision_updater
import proxy_config
from manager import common, host_env, systemd
from proxy_repair import env_file, nginx_route, root_helper, sudo_rule, verification, web_job


def parse(text):
    return dict(
        line.split('=', 1)
        for line in text.splitlines()
        if '=' in line and not line.lstrip().startswith('#')
    )


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Workspace(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.base = Path(self.work.name)
        self.host = self.base / 'electerm-web'
        self.host.mkdir()
        self.settings = self.base / 'settings'
        self.settings.mkdir(mode=0o700)
        for patcher in (
            patch.object(root_helper, 'ROOT', self.base / 'helpers'),
            patch.object(proxy_config, 'root_owned', lambda path: None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.unit = 'fixture.service'
        self.helper = root_helper.helper_for(self.host, self.unit)
        self.command = ['source', 'upgrade', '--host', str(self.host), '--systemd', self.unit]


class HelperStateTests(Workspace):
    def setUp(self):
        super().setUp()
        release = self.base / 'release/scripts'
        release.mkdir(parents=True)
        (release / 'proxy-root.py').write_text('helper v2\n')
        (release / 'proxy_config.py').write_text('config v2\n')
        patcher = patch.object(common, 'ROOT', self.base / 'release')
        patcher.start()
        self.addCleanup(patcher.stop)
        known = {
            'helper': {sha('helper v1\n'): 1, sha('helper v2.0\n'): 2},
            'proxy_config.py': {sha('config v1\n'): 1, sha('config v2.0\n'): 2},
        }
        patcher = patch.object(root_helper, 'RELEASED_HELPERS', known)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.helper.parent.mkdir(parents=True)

    def install(self, helper, config):
        (self.helper.parent / 'helper').write_text(helper)
        (self.helper.parent / 'proxy_config.py').write_text(config)

    def test_states(self):
        self.assertEqual(root_helper.helper_state(self.helper), 'unknown')  # nothing installed
        for helper, config, state in (
            ('helper v2\n', 'config v2\n', 'current'),
            ('helper v1\n', 'config v1\n', 'upgradable'),
            ('helper v1\n', 'config v2\n', 'upgradable'),
            ('helper v2\n', 'config v1\n', 'upgradable'),
            ('helper v2.0\n', 'config v2\n', 'compatible'),
            ('helper v2.0\n', 'config v2.0\n', 'compatible'),
            ('helper v2.0\n', 'config v1\n', 'upgradable'),
            ('edited\n', 'config v1\n', 'unknown'),
            ('helper v1\n', 'edited\n', 'unknown'),
        ):
            with self.subTest(helper=helper, config=config):
                self.install(helper, config)
                self.assertEqual(root_helper.helper_state(self.helper), state)

    def test_upgrade_installs_module_before_helper_through_atomic_renames(self):
        self.install('helper v1\n', 'config v1\n')

        def run(*args, **kw):
            if args[:2] == ('sudo', 'mv') or args[:2] == ('sudo', 'install'):
                Path(args[-1]).write_text(Path(args[-2]).read_text())

        with patch.object(common, 'run', side_effect=run) as sudo:
            root_helper.install_helper_files(self.helper)
        targets = [str(c.args[-1]) for c in sudo.call_args_list if c.args[1] == 'mv']
        self.assertEqual(targets, [str(self.helper.parent / 'proxy_config.py'), str(self.helper)])
        self.assertEqual(root_helper.helper_state(self.helper), 'current')


class HelperCallTests(Workspace):
    def call(self, returncode, stderr='', stdout='', action='check', admin=False):
        self.helper.parent.mkdir(parents=True, exist_ok=True)
        self.helper.touch()
        result = subprocess.CompletedProcess([], returncode, stdout, stderr)
        # As the deployment user (as root the same calls run without sudo).
        with patch.object(root_helper.subprocess, 'run', return_value=result) as run:
            with patch.object(common.os, 'geteuid', return_value=1000):
                output = root_helper.helper_call(self.helper, action, admin=admin)
        return output, run.call_args.args[0]

    def test_codes_and_commands(self):
        output, command = self.call(
            0, stdout='{"protocol": 2, "pending": false}\n', action='status'
        )
        self.assertEqual(command, ['/usr/bin/sudo', '-k', '-n', '--', str(self.helper), 'status'])
        self.assertIn('pending', output)
        for stderr, code in (
            ('Proxy helper failed: nginx-tree-untrusted\n', 'nginx-tree-untrusted'),
            ('Proxy helper failed: not-a-code\n', 'helper-failed'),
            ('sudo: a password is required\n', 'repair-not-authorized'),
        ):
            with self.subTest(stderr=stderr), self.assertRaises(root_helper.HelperFailed) as caught:
                self.call(1, stderr)
            self.assertEqual(caught.exception.code, code)
            with self.assertRaises(job_errors.JobError) as job:
                with job_errors.failing_as('helper-apply-failed'):
                    raise caught.exception
            self.assertEqual(job.exception.code, code)
        _, command = self.call(0, action='revoke', admin=True)
        self.assertEqual(command, ['/usr/bin/sudo', '--', str(self.helper), 'revoke'])
        with self.assertRaises(common.InstallError):
            self.call(0, action='revoke')
        with self.assertRaises(common.InstallError):
            self.call(0, action='shell', admin=True)


class RecoveryTests(Workspace):
    original = 'HOST=127.0.0.1\nSERVER_PASS=fixture\n'
    updated = (
        original
        + 'PLUS_LOGIN_IP_SOURCE=trusted-proxy\nPLUS_TRUSTED_PROXY_IPS=127.0.0.1\nPLUS_TRUSTED_PROXY_TOKEN='
        + 'a' * 64
        + '\n'
    )

    def prepare(self, env, journal=True):
        (self.host / '.env').write_text(env)
        backup = self.host / '.captcha-plus-proxy-backup-abc123'
        backup.mkdir()
        (backup / 'env').write_text(self.original)
        if journal:
            path = self.settings / web_job.JOURNAL
            path.write_text(
                json.dumps(
                    {
                        'backup': backup.name,
                        'original': sha(self.original),
                        'updated': sha(self.updated),
                    }
                )
            )
            path.chmod(0o600)

    def recover(self, pending, state='current', left=False, sites=(), healthy=True):
        undone = {'pending': left, 'sites': list(sites)}
        plan = self.settings / 'proxy-repair.json'
        plan.write_text(json.dumps({'domain': 'a.example', 'port': 5577, 'token': 'a' * 64}))
        plan.chmod(0o600)
        unwell = None if healthy else common.InstallError('down', 'health-check-failed')
        with patch.object(root_helper, 'helper_state', return_value=state), patch.object(
            root_helper, 'helper_status', return_value={'protocol': 2, 'pending': pending}
        ), patch.object(root_helper, 'fixed_sudo') as sudo, patch.object(
            root_helper, 'helper_report', return_value=undone
        ), patch.object(systemd, 'SystemdControl') as control, patch.object(
            systemd, 'check_source_http', side_effect=unwell
        ):
            outcome = web_job.recover_repair(self.settings, self.command)
        return (
            outcome,
            [c.args[1] for c in sudo.call_args_list],
            [c.args[0] for c in control.return_value.command.call_args_list],
        )

    def test_pending_repair_with_updated_env_is_fully_undone(self):
        self.prepare(self.updated)
        self.assertEqual(self.recover(True), ('recovered', ['rollback'], ['stop', 'start']))
        self.assertEqual((self.host / '.env').read_text(), self.original)
        self.assertFalse((self.settings / web_job.JOURNAL).exists())

    def test_a_rollback_that_undid_nothing_is_not_called_one(self):
        self.prepare(self.updated)
        with self.assertRaises(job_errors.JobError) as caught:
            self.recover(True, left=True)
        self.assertEqual(caught.exception.code, 'rollback-incomplete')
        self.assertTrue((self.settings / web_job.JOURNAL).exists())

    def test_committed_repair_is_kept(self):
        self.prepare(self.updated)
        self.assertEqual(self.recover(False), ('completed', [], ['start']))
        self.assertEqual((self.host / '.env').read_text(), self.updated)

    def test_an_undo_that_only_the_env_resisted_is_not_a_committed_repair(self):
        # Nothing is pending and .env is the repair's, as after a commit. Two things
        # tell: the proof is not in the sites, or the record says how it ended.
        self.prepare(self.updated)
        missing = [{'domain': 'a.example', 'proof': 'missing'}]
        self.assertEqual(self.recover(False, sites=missing), ('recovered', [], ['stop', 'start']))
        self.assertEqual((self.host / '.env').read_text(), self.original)

    def test_the_record_of_an_incomplete_undo_is_enough_to_go_on_with_it(self):
        self.prepare(self.updated)
        verification.failed(self.settings, 'console', 'rollback-incomplete', 'proof-timeout')
        self.assertEqual(self.recover(False), ('recovered', [], ['stop', 'start']))
        repair = verification.last_repair(verification.load(self.settings))
        self.assertEqual((repair['code'], repair['by']), ('proof-timeout', 'console'))

    def test_a_service_that_does_not_answer_is_not_called_recovered(self):
        self.prepare(self.original)
        with self.assertRaises(job_errors.JobError) as caught:
            self.recover(True, healthy=False)
        self.assertEqual(caught.exception.code, 'rollback-incomplete')
        self.assertTrue((self.settings / web_job.JOURNAL).exists())

    def test_the_journal_of_a_repair_that_is_running_is_left_alone(self):
        self.prepare(self.updated)
        with common.operation_lock(self.host / web_job.LOCK):
            with self.assertRaises(job_errors.JobError) as caught:
                self.recover(True)
        self.assertEqual(caught.exception.code, 'installer-busy')
        self.assertEqual((self.host / '.env').read_text(), self.updated)
        self.assertIsNone(verification.load(self.settings))

    def test_crash_before_env_change(self):
        self.prepare(self.original)
        self.assertEqual(self.recover(True), ('recovered', ['rollback'], ['start']))
        self.assertEqual((self.host / '.env').read_text(), self.original)

    def test_env_edited_by_someone_else_needs_a_person(self):
        self.prepare(self.original + 'EXTRA=1\n')
        with self.assertRaises(job_errors.JobError) as caught:
            self.recover(True)
        self.assertEqual(caught.exception.code, 'rollback-incomplete')
        self.assertTrue((self.settings / web_job.JOURNAL).exists())

    def test_without_journal_only_the_helper_is_rolled_back(self):
        self.prepare(self.original, journal=False)
        self.assertEqual(self.recover(True), ('recovered', ['rollback'], ['start']))

    def test_protocol_1_helper_cannot_recover(self):
        self.prepare(self.updated)
        with self.assertRaises(job_errors.JobError) as caught:
            self.recover(True, 'upgradable')
        self.assertEqual(caught.exception.code, 'helper-upgrade-required')

    def test_repair_job_requires_protocol_2(self):
        with patch.object(
            root_helper, 'helper_state', return_value='upgradable'
        ), self.assertRaises(job_errors.JobError) as caught:
            web_job.repair_job(self.settings, self.host, self.command, Mock())
        self.assertEqual(caught.exception.code, 'helper-upgrade-required')


class EnvTests(unittest.TestCase):
    def test_remove_env_undoes_edit_env_without_touching_other_values(self):
        original = 'HOST=127.0.0.1\n# keep\nSERVER_PASS=x\n'
        values = dict(zip(proxy_config.KEYS, ('trusted-proxy', '127.0.0.1', 'a' * 64)))
        edited = env_file.edit_env(original, values, parse)
        removed = env_file.remove_env(edited, proxy_config.KEYS, parse)
        self.assertEqual(parse(removed), parse(original))
        self.assertIn('# keep', removed)
        self.assertNotIn('authenticated local proxy', removed)


class RevokeTests(Workspace):
    def setUp(self):
        super().setUp()
        self.helper.parent.mkdir(parents=True)
        self.token = 'b' * 64
        plan = self.settings / 'proxy-repair.json'
        plan.write_text(
            json.dumps({'domain': 'fixture.example', 'port': 5577, 'token': self.token})
        )
        plan.chmod(0o600)
        self.args = Mock(host=str(self.host), systemd=self.unit)

    def revoke(self, env, state='upgradable'):
        (self.host / '.env').write_text(env)
        order = Mock()
        with patch.object(host_env, 'detect_host', return_value=self.host), patch.object(
            provision_updater, 'settings_path', return_value=self.settings
        ), patch.object(env_file, 'parse_env', side_effect=parse), patch.object(
            sudo_rule, 'existing_rule', return_value=True
        ), patch.object(root_helper, 'helper_state', return_value=state), patch.object(
            root_helper, 'install_helper_files', order.install
        ), patch.object(root_helper, 'helper_call', order.helper), patch.object(
            common, 'run', order.sudo
        ):
            changed = web_job.revoke(self.args)
        return changed, order.mock_calls

    def test_rule_first_then_upgrade_then_admin_revoke_then_env(self):
        env = (
            'HOST=127.0.0.1\nPLUS_LOGIN_IP_SOURCE=trusted-proxy\nPLUS_TRUSTED_PROXY_IPS=127.0.0.1\nPLUS_TRUSTED_PROXY_TOKEN='
            + self.token
            + '\n'
        )
        changed, calls = self.revoke(env)
        self.assertTrue(changed)
        self.assertEqual(
            calls,
            [
                call.sudo('sudo', 'rm', '--', root_helper.policy_for(self.helper)),
                call.install(self.helper),
                call.helper(self.helper, 'revoke', admin=True),
            ],
        )
        self.assertEqual(parse((self.host / '.env').read_text()), {'HOST': '127.0.0.1'})
        self.assertFalse((self.settings / 'proxy-repair.json').exists())

    def test_trust_set_by_someone_else_is_kept(self):
        env = (
            'HOST=127.0.0.1\nPLUS_LOGIN_IP_SOURCE=trusted-proxy\nPLUS_TRUSTED_PROXY_IPS=198.51.100.10\nPLUS_TRUSTED_PROXY_TOKEN='
            + 'c' * 64
            + '\n'
        )
        changed, calls = self.revoke(env, 'current')
        self.assertFalse(changed)
        self.assertEqual((self.host / '.env').read_text(), env)
        self.assertNotIn(call.install(self.helper), calls)

    def test_unknown_helper_is_left_for_a_person(self):
        with self.assertRaises(common.InstallError):
            self.revoke('HOST=127.0.0.1\n', 'unknown')
        self.assertTrue((self.settings / 'proxy-repair.json').exists())


class AgentRecoveryTests(Workspace):
    def setUp(self):
        super().setUp()
        spec = importlib.util.spec_from_file_location(
            'update_agent_under_test', SCRIPTS / 'update-agent.py'
        )
        self.agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.agent)

    def test_outcomes_map_to_console_status(self):
        for outcome, expected in (
            ('completed', ('succeeded', None)),
            ('recovered', ('failed', 'interrupted')),
        ):
            with self.subTest(outcome=outcome), patch.object(
                web_job, 'recover_repair', return_value=outcome
            ):
                self.assertEqual(
                    self.agent.recover_interrupted_repair(self.settings, self.command), expected
                )
        with patch.object(
            web_job, 'recover_repair', side_effect=job_errors.JobError('site-edited')
        ):
            self.assertEqual(
                self.agent.recover_interrupted_repair(self.settings, self.command),
                ('failed', 'site-edited'),
            )
        with patch.object(web_job, 'recover_repair', side_effect=OSError('x')):
            self.assertEqual(
                self.agent.recover_interrupted_repair(self.settings, self.command),
                ('failed', 'rollback-incomplete'),
            )

    def test_upgrade_notice_only_for_an_earlier_helper(self):
        (self.settings / 'proxy-repair.json').write_text('{}')
        self.assertIsNone(
            self.agent.repair_notice(self.settings, self.command)
        )  # no helper directory
        self.helper.parent.mkdir(parents=True)
        for state, notice in (
            ('upgradable', 'helper-upgrade-required'),
            ('unknown', 'helper-upgrade-required'),
            ('current', None),
        ):
            with self.subTest(state=state), patch.object(
                root_helper, 'helper_state', return_value=state
            ):
                self.assertEqual(self.agent.repair_notice(self.settings, self.command), notice)

    def test_a_job_reports_its_domains_throughout_and_the_one_that_failed(self):
        queue = self.settings / 'online-update'
        queue.mkdir(mode=0o700)
        request = queue / 'request.json'
        request.write_text(json.dumps({'id': 'a' * 36, 'action': 'repair-ip'}))
        request.chmod(0o600)
        details = {'repairDomains': ['a.example', 'b.example'], 'helper': 'current'}
        seen = []

        def status():
            return json.loads((queue / 'status.json').read_text())

        def repair(settings, destination, command, progress):
            progress('health')
            seen.append(status())
            raise job_errors.JobError('proof-tls-failed') from nginx_route.ProofFailed(
                'b.example', 'handshake'
            )

        with patch.object(self.agent, 'repair_details', return_value=details):
            result = self.agent.process_request(
                queue,
                self.settings,
                self.base,
                self.command,
                repair=repair,
                repair_domain='a.example',
            )
        self.assertEqual(result, ('failed', None))
        for report in (*seen, status()):
            self.assertEqual({k: report[k] for k in details}, details)
        final = status()
        self.assertEqual(
            (final['phase'], final['errorCode'], final['failedDomain']),
            ('health', 'proof-tls-failed', 'b.example'),
        )

    def test_a_repair_names_the_domains_it_left_as_they_were(self):
        queue = self.settings / 'online-update'
        queue.mkdir(mode=0o700)
        request = queue / 'request.json'
        request.write_text(json.dumps({'id': 'a' * 36, 'action': 'repair-ip'}))
        request.chmod(0o600)
        outcome = {
            'verified': ['b.example'],
            'refused': [('a.example', 'nginx-route-unsupported')],
            'untrusted': [],
            'ignored': [],
        }
        with patch.object(self.agent, 'repair_details', return_value={}):
            result = self.agent.process_request(
                queue,
                self.settings,
                self.base,
                self.command,
                repair=lambda *a: outcome,
                repair_domain='a.example',
            )
        self.assertEqual(result, ('succeeded', None))
        status = json.loads((queue / 'status.json').read_text())
        self.assertEqual(status['notRepaired'], [['a.example', 'nginx-route-unsupported']])
        many = {'refused': [(f'{n}.example', 'nginx-route-missing') for n in range(20)]}
        self.assertEqual(len(self.agent.not_repaired(many)), 16)
        self.assertEqual(self.agent.not_repaired(None), [])

    def test_a_finished_repair_says_when_it_ended_and_whether_the_proof_holds(self):
        queue = self.settings / 'online-update'
        queue.mkdir(mode=0o700)
        request = queue / 'request.json'
        request.write_text(json.dumps({'id': 'a' * 36, 'action': 'repair-ip'}))
        request.chmod(0o600)
        host = Path(self.command[self.command.index('--host') + 1])
        host.mkdir(exist_ok=True)
        trust = {
            'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
            'PLUS_TRUSTED_PROXY_IPS': '192.0.2.1',
            'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64,
        }
        (host / '.env').write_text(''.join(f'{k}={v}\n' for k, v in trust.items()))
        outcome = {'verified': ['a.example'], 'refused': [], 'targets': {}}
        looks = []

        def ask(domain, target, proved):
            looks.append((domain, proved))
            return answers[domain], None

        answers = {'a.example': 'holds'}

        def repair(settings, *_):
            verification.save(settings, trust, outcome, 'web')
            return outcome

        started = int(time.time() * 1000)
        with patch.object(self.agent, 'repair_details', return_value={}), patch.object(
            verification, 'ask', ask
        ):
            self.agent.process_request(
                queue,
                self.settings,
                self.base,
                self.command,
                repair=repair,
                repair_domain='a.example',
            )
            status = json.loads((queue / 'status.json').read_text())
            self.assertGreaterEqual(status['finishedAt'], started)
            self.assertEqual(status['proof']['domains'], [['a.example', 'holds']])
            self.assertEqual(status['proof']['full']['domains'], ['a.example'])
            self.assertNotIn('a' * 64, json.dumps(status))
            # Not asked again at once: every heartbeat reads this.
            answers['a.example'] = 'lost'
            self.agent.source_proof(self.settings, self.command)
            self.assertEqual(looks, [('a.example', True)])

            # The trust is another one, or gone, or the original configuration was
            # put back: three things, each known at once.
            def state():
                return self.agent.source_proof(self.settings, self.command)['proof']['state']

            (host / '.env').write_text(''.join(f'{k}={v}\n' for k, v in {**trust, 'PLUS_TRUSTED_PROXY_TOKEN': 'b' * 64}.items()))  # fmt: skip
            self.assertEqual(state(), 'changed')
            (host / '.env').write_text('')
            self.assertEqual(state(), 'off')
            verification.restored(self.settings)
            self.assertEqual(state(), 'restored')
            self.assertEqual(looks, [('a.example', True)])
            (host / '.env').unlink()
            self.assertEqual(self.agent.source_proof(self.settings, self.command), {})

    def test_the_status_always_fits_what_the_console_reads(self):
        names = [('n' * 60 + '.') * 3 + f'{n}.example' for n in range(16)]
        status = {
            'state': 'succeeded',
            'repairDomain': names[0],
            'repairDomains': names,
            'proof': {'at': 1, 'domains': [[n, 'unknown'] for n in names], 'refused': []},
            'notRepaired': [[n, 'nginx-route-unsupported'] for n in names],
        }
        text = self.agent.status_text(status)
        self.assertLessEqual(len(text), self.agent.STATUS_BYTES)
        shown = json.loads(text)
        self.assertEqual(shown, status, 'all sixteen, whatever the length of their names')
        small = {'state': 'idle', 'proof': None}
        self.assertEqual(json.loads(self.agent.status_text(small)), small)

    def test_the_console_learns_every_domain_and_the_condition_of_the_helper(self):
        plan = {
            'domain': 'a.example',
            'port': 5577,
            'token': 'a' * 64,
            'domains': ['a.example', 'b.example'],
        }
        path = self.settings / 'proxy-repair.json'
        path.write_text(json.dumps(plan))
        path.chmod(0o600)
        self.assertEqual(
            self.agent.repair_details(self.settings, self.command),
            {'repairDomains': ['a.example', 'b.example'], 'helper': 'missing'},
        )
        self.helper.parent.mkdir(parents=True)
        for name in ('helper', 'proxy_config.py'):
            (self.helper.parent / name).write_text('changed')
        for state, condition in (
            ('current', 'current'),
            ('compatible', 'outdated'),
            ('upgradable', 'incompatible'),
            ('unknown', 'modified'),
        ):
            with self.subTest(state=state), patch.object(
                root_helper, 'helper_state', return_value=state
            ):
                self.assertEqual(
                    self.agent.repair_details(self.settings, self.command)['helper'], condition
                )


if __name__ == '__main__':
    unittest.main()
