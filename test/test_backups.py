"""Backups of a deployment: made, checked, restored, pruned and deleted.

The deployment is a real directory tree with a real security database written
by settings/store.js; only the service itself is a stand-in.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import host_actions  # noqa: E402
from manager import (  # noqa: E402
    backups,
    command,
    common,
    consent,
    deploy,
    removal,
    report,
    restore,
)
from manager.target import Target  # noqa: E402

SAVE = """
import { openSecurityStore } from '%s/settings/store.js'
const s = openSecurityStore(process.argv[1])
s.save(s.read().revision, JSON.parse(process.argv[2]))
s.close()
"""
READ = """
import { inspectSecurityStore } from '%s/settings/store.js'
console.log(JSON.stringify(inspectSecurityStore(process.argv[1]).value))
"""


def node(script, *args):
    return subprocess.run(
        ['node', '--input-type=module', '-e', script % ROOT, *map(str, args)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class Deployment(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.host = self.root / 'electerm-web'
        self.settings = self.host / 'data' / 'captcha-plus'
        self.settings.parent.mkdir(parents=True)
        (self.host / '.env').write_text('DB_PATH=data\nSERVER_PASS=fixture\n')
        (self.host / 'config.js').write_text('// managed\n')
        (self.host / 'data' / 'electerm.db').write_text('user data')
        self.target = Target('source', self.host, 'electerm-web.service')
        self.install('0.14.1')
        self.save({'CAPTCHA_TYPE': 'image'})
        for obj, name, value in (
            (command, 'STATE', self.root / 'state'),
            (restore, 'Service', self.service),
            (restore, 'register', lambda target: self.events.append('register')),
        ):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.events = []
        self.fail_check = 0
        report.reset()
        consent.reset()
        self.addCleanup(report.reset)
        self.addCleanup(consent.reset)
        out = contextlib.redirect_stdout(io.StringIO())
        self.output = out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def install(self, version, path=None):
        path = path or self.target.destination
        path.mkdir(parents=True)
        (path / 'package.json').write_text(json.dumps({'version': version}))
        (path / deploy.MARKER).write_text('x')
        (path / 'form.js').write_text('form of ' + version)
        (path / 'bin').mkdir()
        (path / 'bin' / 'java').write_text('#!/bin/sh\n')
        (path / 'bin' / 'java').chmod(0o755)
        (path / 'link').symlink_to('form.js')
        return path

    def save(self, values):
        node(SAVE, self.settings, json.dumps(values))

    def saved(self, folder=None):
        return json.loads(node(READ, folder or self.settings))

    def service(self, target):
        test = self

        class Service:
            def stop(self):
                test.events.append('stop')

            def start(self):
                test.events.append('start')

            def check(self):
                test.events.append('check')
                if test.fail_check:
                    test.fail_check -= 1
                    raise common.InstallError(
                        'The service did not start with CAPTCHA Plus', 'health-check-failed'
                    )

        return Service()

    def upgrade(self, version):
        """What an upgrade does to the files, with its automatic backup."""
        data = backups.create(self.target, 'before-upgrade', copy_extension=False)
        retired = deploy.reserve_backup(self.target.destination)
        self.target.destination.rename(retired)
        self.install(version)
        backups.retire(self.target, data['id'], retired)
        return data['id'], retired


class Creation(Deployment):
    def test_a_manual_backup_is_complete_private_and_intact(self):
        data = backups.create(self.target, 'manual', copy_extension=True)
        entry = backups.find(self.target, data['id'])
        self.assertEqual(backups.integrity(entry), 'ok')
        self.assertEqual(backups.compatibility(self.target, entry), (True, ''))
        folder = entry['folder']
        self.assertEqual(self.saved(folder / 'settings')['CAPTCHA_TYPE'], 'image')
        self.assertEqual((folder / 'extension/form.js').read_text(), 'form of 0.14.1')
        self.assertTrue(os.access(folder / 'extension/bin/java', os.X_OK))
        self.assertTrue((folder / 'extension/link').is_symlink())
        for path in (folder, folder.parent, folder / 'settings'):
            self.assertEqual(path.stat().st_mode & 0o077, 0, path)
        for name in ('settings/settings.key', 'settings/settings.sqlite', 'manifest.json'):
            self.assertEqual((folder / name).stat().st_mode & 0o777, 0o600)
        self.assertEqual((data['type'], data['extension']['version']), ('manual', '0.14.1'))
        # Electerm's own data is never part of it.
        self.assertFalse([p for p in folder.rglob('*') if p.name == 'electerm.db'])

    def test_every_kind_of_damage_is_found(self):
        def damaged(change):
            entry = backups.find(
                self.target, backups.create(self.target, 'manual', copy_extension=True)['id']
            )
            change(entry['folder'])
            return backups.integrity(backups.find(self.target, entry['id']))

        self.assertEqual(
            damaged(lambda f: (f / 'extension/form.js').write_text('changed')), 'damaged'
        )
        self.assertEqual(damaged(lambda f: (f / 'extension/extra.js').write_text('x')), 'damaged')
        self.assertEqual(damaged(lambda f: (f / 'extension/bin/java').chmod(0o644)), 'damaged')
        self.assertEqual(
            damaged(lambda f: (f / 'settings/settings.key').write_bytes(b'0' * 32)), 'damaged'
        )
        self.assertEqual(damaged(lambda f: (f / 'settings/settings.key').unlink()), 'incomplete')
        self.assertEqual(damaged(lambda f: shutil.rmtree(f / 'extension')), 'incomplete')
        self.assertEqual(damaged(lambda f: (f / 'manifest.json').write_text('{')), 'damaged')

    def test_a_database_without_its_key_is_not_backed_up(self):
        (self.settings / 'settings.key').write_bytes(b'1' * 32)
        with self.assertRaisesRegex(common.InstallError, 'cannot be decrypted with its key'):
            backups.create(self.target, 'manual', copy_extension=True)
        self.assertEqual(backups.entries(self.target), [])
        self.assertEqual(list(backups.store(self.target).iterdir()), [])

    def test_a_full_disk_is_refused_before_copying(self):
        with patch.object(backups.shutil, 'disk_usage', return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(common.InstallError, 'Not enough free space'):
                backups.create(self.target, 'manual', copy_extension=True)
        self.assertEqual(backups.entries(self.target), [])

    def test_another_deployment_is_told_apart(self):
        data = backups.create(self.target, 'manual', copy_extension=True)
        folder = backups.store(self.target) / data['id']
        manifest = json.loads((folder / 'manifest.json').read_text())
        manifest['deployment']['path'] = '/srv/another'
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        entry = backups.find(self.target, data['id'])
        ok, reason = backups.compatibility(self.target, entry)
        self.assertFalse(ok)
        self.assertIn('another deployment', reason)
        with self.assertRaises(common.InstallError):
            restore.verify(self.target, entry)

    def test_the_list_describes_each_backup(self):
        backups.create(self.target, 'manual', copy_extension=True)
        self.upgrade('0.14.2')
        texts = [backups.describe(e, backups.integrity(e)) for e in backups.entries(self.target)]
        self.assertEqual(len(texts), 2)
        joined = '\n'.join(texts)
        for words in ('Manual', 'Before an upgrade', 'CAPTCHA Plus v0.14.1', 'Intact', 'B ·'):
            self.assertIn(words, joined)

    def test_copies_of_earlier_releases_are_listed_and_never_called_intact(self):
        old = self.install('0.14.0', deploy.reserve_backup(self.target.destination))
        (self.settings / 'update-backups' / 'before-abc').mkdir(parents=True, mode=0o700)
        for name in ('settings.key', 'settings.sqlite'):
            shutil.copy2(self.settings / name, self.settings / 'update-backups/before-abc' / name)
        found = {e['reason']: e for e in backups.entries(self.target)}
        self.assertEqual(found['retired']['legacy'], str(old))
        self.assertEqual(backups.integrity(found['retired']), 'unverified')
        self.assertFalse(found['before-update']['extension']['version'])
        self.assertEqual(restore.verify(self.target, found['before-update']), 'unverified')


class Restoring(Deployment):
    def test_extension_settings_and_key_come_back_together(self):
        saved = backups.create(self.target, 'manual', copy_extension=True)['id']
        self.upgrade('0.14.2')
        self.save({'CAPTCHA_TYPE': 'altcha'})
        done = restore.run(self.target, backups.find(self.target, saved))
        self.assertEqual(self.target.installed(), '0.14.1')
        self.assertEqual(self.saved()['CAPTCHA_TYPE'], 'image')
        self.assertEqual(self.events, ['stop', 'register', 'start', 'check'])
        self.assertEqual((done['extension'], done['settings']), ('0.14.1', True))
        # The state before is itself a complete, restorable backup.
        before = backups.find(self.target, done['recovery'])
        self.assertEqual(backups.integrity(before), 'ok')
        self.assertEqual(before['reason'], 'before-restore')
        self.events.clear()
        restore.run(self.target, before)
        self.assertEqual(self.target.installed(), '0.14.2')
        self.assertEqual(self.saved()['CAPTCHA_TYPE'], 'altcha')
        self.assertIsNone(backups.restoring(self.target))
        self.assertEqual((self.host / 'data/electerm.db').read_text(), 'user data')

    def test_a_failed_restore_puts_everything_back(self):
        saved = backups.create(self.target, 'manual', copy_extension=True)['id']
        self.upgrade('0.14.2')
        self.save({'CAPTCHA_TYPE': 'altcha'})
        before = {e['id'] for e in backups.entries(self.target)}
        self.fail_check = 1
        with self.assertRaisesRegex(common.InstallError, 'did not start'):
            restore.run(self.target, backups.find(self.target, saved))
        self.assertEqual(self.target.installed(), '0.14.2')
        self.assertEqual(self.saved()['CAPTCHA_TYPE'], 'altcha')
        self.assertEqual({e['id'] for e in backups.entries(self.target)}, before)
        self.assertIsNone(backups.restoring(self.target))
        self.assertTrue(report.was_touched())

    def test_an_unfinished_restore_protects_every_backup(self):
        saved = backups.create(self.target, 'manual', copy_extension=True)['id']
        self.upgrade('0.14.2')
        self.fail_check = 2
        with self.assertRaises(common.InstallError):
            restore.run(self.target, backups.find(self.target, saved))
        self.assertEqual(backups.restoring(self.target)['backup'], saved)
        found = backups.entries(self.target)
        self.assertEqual(set(backups.protected(self.target, found)), {e['id'] for e in found})
        self.assertEqual(backups.surplus(self.target, 1), [])

    def test_a_damaged_backup_changes_nothing(self):
        saved = backups.create(self.target, 'manual', copy_extension=True)['id']
        (backups.store(self.target) / saved / 'extension/form.js').write_text('changed')
        with self.assertRaisesRegex(common.InstallError, 'cannot be used'):
            restore.run(self.target, backups.find(self.target, saved))
        self.assertEqual(self.events, [])
        self.assertFalse(report.was_touched())

    def test_database_and_key_that_do_not_belong_together_are_refused(self):
        first = backups.create(self.target, 'manual', copy_extension=True)['id']
        folder = backups.store(self.target) / first
        # A key of another store, with the digest adjusted to match.
        (folder / 'settings/settings.key').write_bytes(b'2' * 32)
        manifest = json.loads((folder / 'manifest.json').read_text())
        manifest['files']['settings/settings.key'] = backups.file_digest(
            folder / 'settings/settings.key'
        )
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(common.InstallError, 'do not belong together'):
            restore.run(self.target, backups.find(self.target, first))
        self.assertEqual(self.events, [])

    def test_a_backup_from_before_the_guard_is_refused(self):
        old = self.install('0.8.2', deploy.reserve_backup(self.target.destination))
        entry = next(e for e in backups.entries(self.target) if e.get('legacy') == str(old))
        with self.assertRaisesRegex(common.InstallError, 'v0.9.0'):
            restore.verify(self.target, entry)

    def test_the_proxy_trust_in_force_is_never_replaced(self):
        entry = {'folder': self.root}
        (self.root / 'proxy-trust.json').write_text(
            json.dumps({'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64})
        )
        with patch.object(backups, 'proxy_trust', return_value={'x': 'y'}):
            self.assertFalse(restore.restore_trust(self.target, entry))
        # Lost, but no repair with the same token is installed: not restored.
        self.assertFalse(restore.restore_trust(self.target, entry))


class Retention(Deployment):
    def test_two_automatic_backups_by_default_and_manual_ones_untouched(self):
        manual = [backups.create(self.target, 'manual', copy_extension=True)['id'] for _ in 'ab']
        ids = []
        clock = time.time()
        for i, version in enumerate(('0.14.2', '0.14.3', '0.14.4', '0.14.5')):
            with patch.object(backups.time, 'time', return_value=clock + i + 1):
                ids.append(self.upgrade(version))
        self.assertEqual(backups.retention(self.target), 2)
        backups.prune(self.target)
        left = [e['id'] for e in backups.entries(self.target)]
        self.assertEqual(set(left), {*manual, ids[2][0], ids[3][0]})
        self.assertEqual([r.exists() for _, r in ids], [False, False, True, True])

    def test_the_setting_is_kept_and_checked(self):
        for value in (0, 21, '3', True):
            with self.assertRaises(common.InstallError):
                backups.set_retention(self.target, value)
        backups.set_retention(self.target, 5)
        self.assertEqual(backups.retention(self.target), 5)
        with patch.dict(os.environ, {'CAPTCHA_PLUS_KEEP_BACKUPS': '3'}):
            self.assertEqual(backups.retention(self.target), 3)
        (backups.store(self.target) / backups.RETENTION).write_text('{"automatic": 99}')
        self.assertEqual(backups.retention(self.target), 2)


class Cleaning(Deployment):
    def clean(self, *ids):
        args = SimpleNamespace(mode='source', yes=True, backup=list(ids) or None)
        report.reset()
        consent.reset()
        with patch.object(host_actions, 'located', lambda args: self.target):
            host_actions.run_clean_backups(args)
        return self.output.getvalue()

    def test_exactly_the_listed_backups_are_deleted(self):
        one = backups.create(self.target, 'manual', copy_extension=True)['id']
        two = backups.create(self.target, 'manual', copy_extension=True)['id']
        text = self.clean(one)
        self.assertIn(one, text)
        self.assertNotIn(two, text)
        self.assertEqual([e['id'] for e in backups.entries(self.target)], [two])

    def test_the_latest_recovery_point_is_protected(self):
        latest, retired = self.upgrade('0.14.2')
        with self.assertRaisesRegex(common.InstallError, 'cannot be deleted'):
            self.clean(latest)
        self.assertTrue(retired.is_dir())

    def test_without_ids_only_surplus_and_failed_copies_go(self):
        manual = backups.create(self.target, 'manual', copy_extension=True)['id']
        clock = time.time()
        ids = []
        for i, version in enumerate(('0.14.2', '0.14.3', '0.14.4')):
            with patch.object(backups.time, 'time', return_value=clock + i + 1):
                ids.append(self.upgrade(version)[0])
        failed = self.install('0.14.9', deploy.reserve_backup(self.target.destination))
        (failed / deploy.FAILED).write_text('x')
        other = self.install('0.14.9', self.root / 'another-installed-backup-x')
        self.clean()
        self.assertEqual({e['id'] for e in backups.entries(self.target)}, {manual, ids[1], ids[2]})
        self.assertFalse(failed.exists())
        self.assertTrue(other.exists())

    def test_paths_outside_the_deployment_are_never_deleted(self):
        data = backups.create(self.target, 'before-upgrade', copy_extension=False)
        victim = self.install('0.14.0', self.root / 'victim')
        folder = backups.store(self.target) / data['id']
        manifest = json.loads((folder / 'manifest.json').read_text())
        manifest['extension'].update(where='retired', path=str(victim))
        (folder / 'manifest.json').write_text(json.dumps(manifest))
        with self.assertRaisesRegex(common.InstallError, 'not a backup of this deployment'):
            backups.delete(self.target, backups.find(self.target, data['id']))
        self.assertTrue(victim.is_dir())


class Purge(Deployment):
    def test_only_what_belongs_to_the_extension_is_deleted(self):
        self.upgrade('0.14.2')
        backups.create(self.target, 'manual', copy_extension=True)
        (self.settings / 'online-update').mkdir()
        (self.settings / 'limits-status.json').write_text('{}')
        (self.host / '.captcha-plus-proxy-backup-abc').mkdir()
        neighbour = self.install('0.14.2', self.root / 'other' / 'electerm-web-captcha-plus-x')
        plan = consent.Plan('t')
        items = removal.describe(self.target, plan)
        self.assertEqual(len(items), 5)
        with patch.object(removal.common, 'run'):
            removal.purge(self.target, self.settings)
        self.assertFalse(self.target.destination.exists())
        self.assertFalse(self.settings.exists())
        self.assertFalse(backups.store(self.target).exists())
        self.assertEqual(sorted(p.name for p in self.host.iterdir()), ['.env', 'config.js', 'data'])
        self.assertEqual((self.host / 'data/electerm.db').read_text(), 'user data')
        self.assertTrue(neighbour.is_dir())

    def test_files_the_extension_did_not_write_stay_with_their_directory(self):
        (self.settings / 'notes.txt').write_text('mine')
        plan = consent.Plan('t')
        removal.describe(self.target, plan)
        self.assertIn('notes.txt', plan.render())
        with patch.object(removal.common, 'run'):
            removal.purge(self.target, self.settings)
        self.assertEqual([p.name for p in self.settings.iterdir()], ['notes.txt'])

    def test_unexpected_paths_stop_the_removal(self):
        for path in (Path('/'), Path('/etc'), Path('/usr/lib')):
            with self.assertRaises(common.InstallError):
                removal.safe_directory(path)
        link = self.root / 'a' / 'b' / 'link'
        link.parent.mkdir(parents=True)
        link.symlink_to(self.host)
        with self.assertRaises(common.InstallError):
            removal.safe_directory(link)
        (self.target.destination / deploy.MARKER).unlink()
        with self.assertRaisesRegex(common.InstallError, 'unexpected path'):
            removal.inventory(self.target)

    def test_settings_that_cannot_be_reached_are_never_reported_as_deleted(self):
        # Docker on another machine or in a VM: its volumes are not here.
        info = {'Mounts': [{'Destination': '/home/electerm/data', 'Source': '/nonexistent/volume'}]}
        docker = Target('docker', self.root / 'compose.yml', service='electerm-web')
        self.assertIsNone(docker.settings_dir(info))
        info['Mounts'][0]['Source'] = str(self.host / 'data')
        self.assertEqual(docker.settings_dir(info), self.settings)
        with patch.object(Target, 'settings_dir', lambda self: None):
            with self.assertRaisesRegex(common.InstallError, 'was not found'):
                host_actions.plan_purge(consent.Plan('t'), self.target, True)

    def test_data_stays_while_something_on_the_host_still_needs_it(self):
        self.assertFalse(host_actions.finish_purge(self.target, self.settings, clean=False))
        self.assertTrue(self.settings.is_dir())
        self.assertEqual(report.status(), 'partial')


if __name__ == '__main__':
    unittest.main()
