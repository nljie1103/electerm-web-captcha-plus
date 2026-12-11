"""Offline job protocol tests: no real host commands or remote requests."""

import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'agent', Path(__file__).resolve().parents[1] / 'scripts/update-agent.py'
)
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


class UpdateAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queue = self.root / 'online-update'
        self.queue.mkdir(mode=0o700)
        self.dest = self.root / 'installed'
        self.dest.mkdir()
        (self.dest / 'package.json').write_text('{"version":"0.5.8"}')

    def job(self, tag, **extra):
        request = self.queue / 'request.json'
        request.write_text(json.dumps({'id': 'a' * 36, 'tag': tag, **extra}))
        request.chmod(0o600)

    def test_job_fixed_tag_only_and_replay_protection(self):
        self.job('v0.5.9')
        calls = []

        def perform(*args):
            self.assertTrue((self.queue / 'request.json').exists())
            self.assertTrue((self.queue / 'active.json').exists())
            calls.append(args)

        self.assertEqual(
            a.process_request(self.queue, self.root, self.dest, ['source', 'upgrade'], perform),
            ('succeeded', 'v0.5.9'),
        )
        self.assertEqual(calls, [('v0.5.9', self.root, self.dest, ['source', 'upgrade'])])
        self.assertIsNone(a.process_request(self.queue, self.root, self.dest, [], perform))
        self.assertEqual(json.loads((self.queue / 'status.json').read_text())['state'], 'succeeded')

    def test_rejects_invalid_tag_extra_fields_and_symlink(self):
        for tag, extra in [('v0.5.9;no', {}), ('v0.5.9', {'command': 'unexpected'})]:
            self.job(tag, **extra)
            with patch.object(a, 'upgrade') as worker:
                self.assertEqual(
                    a.process_request(self.queue, self.root, self.dest, [], worker)[0], 'failed'
                )
                worker.assert_not_called()
        (self.queue / 'request.json').symlink_to(self.dest / 'package.json')
        with patch.object(a, 'upgrade') as worker:
            self.assertEqual(
                a.process_request(self.queue, self.root, self.dest, [], worker)[0], 'failed'
            )
            worker.assert_not_called()
        self.assertTrue((self.dest / 'package.json').is_file())

    def test_refuses_non_latest_and_downgrade_before_backup(self):
        with patch.object(a, 'latest_stable', return_value='v0.5.8'), patch.object(
            a, 'backup_settings'
        ) as backup:
            for tag in ('v0.5.7', 'v0.5.8', 'v0.5.9'):
                with self.assertRaises(a.JobError) as refused:
                    a.upgrade(tag, self.root, self.dest, [])
                self.assertEqual(refused.exception.code, 'not-newest-stable')
            backup.assert_not_called()

    def test_backup_copies_sqlite_and_original_key_privately(self):
        key = self.root / 'settings.key'
        key.write_bytes(b'x' * 32)
        key.chmod(0o600)
        db = self.root / 'settings.sqlite'
        with sqlite3.connect(db) as con:
            con.execute('create table sample(value)')
            con.execute('insert into sample values (42)')
        db.chmod(0o600)
        backup = a.backup_settings(self.root)
        self.assertEqual((backup / 'settings.key').read_bytes(), key.read_bytes())
        with sqlite3.connect(backup / 'settings.sqlite') as con:
            self.assertEqual(con.execute('select value from sample').fetchone(), (42,))
        self.assertEqual((backup / 'settings.sqlite').stat().st_mode & 0o777, 0o600)

    def test_repair_fixed_action_and_authorization(self):
        def publish(**extra):
            path = self.queue / 'request.json'
            path.write_text(json.dumps({'id': 'a' * 36, 'action': 'repair-ip', **extra}))
            path.chmod(0o600)

        command = ['source', 'upgrade']
        with patch.object(a, 'upgrade') as upgrade:
            repair = __import__('unittest.mock', fromlist=['Mock']).Mock()
            publish(domain='other.example')
            self.assertEqual(
                a.process_request(
                    self.queue, self.root, self.dest, command, upgrade, repair, 'fixture.example'
                )[0],
                'failed',
            )
            repair.assert_not_called()
            publish()
            self.assertEqual(
                a.process_request(self.queue, self.root, self.dest, command, upgrade, repair)[0],
                'failed',
            )
            repair.assert_not_called()
            publish()
            self.assertEqual(
                a.process_request(
                    self.queue, self.root, self.dest, command, upgrade, repair, 'fixture.example'
                ),
                ('succeeded', None),
            )
            repair.assert_called_once()
            self.assertEqual(repair.call_args.args[:3], (self.root, self.dest, command))
            status = json.loads((self.queue / 'status.json').read_text())
            self.assertEqual(status['operation'], 'repair-ip')
            self.assertEqual(status['repairDomain'], 'fixture.example')
            upgrade.assert_not_called()


if __name__ == '__main__':
    unittest.main()
