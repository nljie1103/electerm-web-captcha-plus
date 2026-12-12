import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_web as p
from manager import common, systemd


class WebRepairTests(unittest.TestCase):
    def test_sudo_rule_exact_scope(self):
        helper = p.helper_for(Path('/home/fixture/electerm-web'), 'fixture.service')
        rule = p.rule('fixture', helper)
        self.assertNotIn('*', rule)
        self.assertNotIn('ALL=(ALL)', rule)
        for action in p.ACTIONS:
            self.assertIn(str(helper) + ' ' + action, rule)
        with self.assertRaises(common.InstallError):
            p.rule('fixture', Path('/tmp/helper'))
        with self.assertRaises(common.InstallError):
            p.rule('bad user', helper)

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

                with patch.object(p, 'helper_state', return_value='current'), patch.object(
                    p, 'live_env', return_value=(path, original, parse(original), 5577)
                ), patch.object(p, 'parse_env', side_effect=parse), patch.object(
                    p, 'helper_call'
                ) as sudo, patch.object(systemd, 'SystemdControl') as control, patch.object(
                    systemd, 'check_source_http'
                ), patch.object(common, 'run', return_value='404' if fail else '204'):
                    progress = Mock()
                    if fail:
                        with self.assertRaises(p.JobError) as failure:
                            p.repair_job(settings, host, command, progress)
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
                        p.repair_job(settings, host, command, progress)
                        self.assertEqual(parse(path.read_text())['PLUS_TRUSTED_PROXY_TOKEN'], token)
                        self.assertEqual(
                            [c.args[1] for c in sudo.call_args_list], ['check', 'apply', 'commit']
                        )
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertFalse((settings / p.JOURNAL).exists())
                    backups = list(host.glob('.captcha-plus-proxy-backup-*/env'))
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(backups[0].read_text(), original)
