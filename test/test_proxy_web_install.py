import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import job_errors
from manager import common, systemd
from proxy_repair import env_file, nginx_route, repair_plan, root_helper, sudo_rule, web_job


class WebRepairTests(unittest.TestCase):
    def test_sudo_rule_exact_scope(self):
        helper = root_helper.helper_for(Path('/home/fixture/electerm-web'), 'fixture.service')
        rule = sudo_rule.rule('fixture', helper)
        self.assertNotIn('*', rule)
        self.assertNotIn('ALL=(ALL)', rule)
        for action in root_helper.ACTIONS:
            self.assertIn(str(helper) + ' ' + action, rule)
        with self.assertRaises(common.InstallError):
            sudo_rule.rule('fixture', Path('/tmp/helper'))
        with self.assertRaises(common.InstallError):
            sudo_rule.rule('bad user', helper)

    def test_the_check_waits_for_a_reload_that_an_earlier_helper_did_not_wait_for(self):
        # Two answers of the old configuration, the proof, then the other visitor.
        answers = iter([404, 404, 204, 404])
        with patch.object(
            nginx_route, 'request', lambda *a, **k: (next(answers), False)
        ), patch.object(nginx_route.time, 'sleep') as slept:
            self.assertFalse(nginx_route.proof_check('fixture.example'))
        self.assertEqual(slept.call_count, 2)

    def test_repair_worker_success_and_rollback_on_probe_failure(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as work:
                host = Path(work) / 'electerm-web'
                host.mkdir()
                settings = Path(work) / 'settings'
                settings.mkdir(mode=0o700)
                path = host / '.env'
                original = 'HOST=127.0.0.1\nSERVER_PASS=fixture\n'
                path.write_text(original)
                path.chmod(0o600)
                token = 'a' * 64
                plan = {'domain': 'fixture.example', 'port': 5577, 'token': token}
                (settings / 'proxy-repair.json').write_text(json.dumps(plan))
                (settings / 'proxy-repair.json').chmod(0o600)
                command = ['source', 'upgrade', '--host', str(host), '--systemd', 'fixture.service']

                def parse(text):
                    return dict(
                        line.split('=', 1)
                        for line in text.splitlines()
                        if '=' in line and not line.startswith('#')
                    )

                def answer(
                    domain, target, path, source='127.0.0.2', headers=(), seconds=10, fail=fail
                ):
                    # 204 only for the probe's own address, as the console does.
                    proved = path.endswith('proxy-check') and source == '127.0.0.2'
                    return 204 if proved and not fail else 404, True

                with patch.object(
                    root_helper, 'helper_state', return_value='current'
                ), patch.object(
                    repair_plan, 'live_env', return_value=(path, original, parse(original), 5577)
                ), patch.object(env_file, 'parse_env', side_effect=parse), patch.object(
                    root_helper, 'helper_call'
                ) as sudo, patch.object(systemd, 'SystemdControl') as control, patch.object(
                    systemd, 'check_source_http'
                ), patch.object(
                    root_helper, 'helper_report', return_value={'pending': False, 'sites': []}
                ), patch.object(
                    nginx_route,
                    'request',
                    answer,
                ), patch.object(nginx_route, 'RELOAD_SECONDS', 0):
                    progress = Mock()
                    if fail:
                        with self.assertRaises(job_errors.JobError) as failure:
                            web_job.repair_job(settings, host, command, progress)
                        self.assertEqual(failure.exception.code, 'proxy-proof-failed')
                        self.assertEqual(path.read_text(), original)
                        self.assertEqual(
                            [c.args[1] for c in sudo.call_args_list], ['check', 'apply', 'rollback']
                        )
                        self.assertEqual(
                            [c.args[0] for c in control.return_value.command.call_args_list],
                            ['stop', 'start', 'stop', 'start'],
                        )
                    else:
                        web_job.repair_job(settings, host, command, progress)
                        self.assertEqual(parse(path.read_text())['PLUS_TRUSTED_PROXY_TOKEN'], token)
                        self.assertEqual(
                            [c.args[1] for c in sudo.call_args_list], ['check', 'apply', 'commit']
                        )
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertFalse((settings / web_job.JOURNAL).exists())
                    backups = list(host.glob('.captcha-plus-proxy-backup-*/env'))
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(backups[0].read_text(), original)
