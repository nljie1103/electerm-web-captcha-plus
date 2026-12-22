"""The privacy scan (tools/check-privacy.py), with synthetic identifiers only.

Values that the scan itself would flag are assembled at run time, so this
file passes its own scan.
"""

import hashlib
import hmac
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'tools' / 'check-privacy.py'
spec = importlib.util.spec_from_file_location('check_privacy', SCRIPT)
privacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(privacy)

KEY = bytes(range(32))
HOST = 'demo' + '-node-7'
DOMAIN = 'lab' + '.zone7' + '.xyz'


def digest(value):
    return hmac.new(KEY, value.encode(), hashlib.sha256).hexdigest()


def scanner(private=()):
    return privacy.Scanner(KEY, {digest(v) for v in private})


def rules(text, path='notes.md', private=(), **kw):
    s = scanner(private)
    s.scan(path, path, text, **kw)
    return s.findings


class PrivateIdentifiers(unittest.TestCase):
    def test_found_in_every_spelling_without_being_printed(self):
        for line in (
            'deploy to ' + HOST.upper() + ' tonight',
            'host ' + HOST.replace('-', ''),
            'host ' + HOST.replace('-', ' ', 1),
            r'/^app\.' + DOMAIN.replace('.', r'\.') + '$/',
            'see https://app.' + DOMAIN + '/x',
            "connect('" + 'www.' + DOMAIN + "')",
        ):
            with self.subTest(line=line):
                found = rules(line, private=(HOST.replace('-', ''), DOMAIN))
                self.assertTrue(any('private identifier' in f for f in found))
                self.assertFalse(any(HOST in f.lower() or DOMAIN in f for f in found))

    def test_without_a_key_the_digests_cannot_be_checked(self):
        s = privacy.Scanner(None, {digest(HOST)})
        s.scan('a.md', 'a.md', HOST)
        self.assertEqual(s.findings, [])

    def test_owner_registers_identifiers_by_digest(self):
        out = subprocess.run(
            [sys.executable, str(SCRIPT), '--add-private'],
            input=' ' + HOST.upper() + '\n',
            capture_output=True,
            text=True,
            env={**os.environ, 'PRIVACY_SCAN_KEY': KEY.hex()},
            check=True,
        ).stdout.split()
        self.assertEqual(out, [digest(HOST)])


class Addresses(unittest.TestCase):
    def test_only_loopback_and_documentation_ranges(self):
        private_net = '10.' + '20.30.40'
        public = '8.' + '8.4.4'
        self.assertTrue(rules('peer ' + private_net, 'a.py'))
        self.assertTrue(rules('dns ' + public + '/32', 'a.py'))
        for ok in ('127.0.0.1', '192.0.2.10', '198.51.100.0/24', '203.0.113.5', '0.0.0.0'):
            self.assertEqual(rules('ip ' + ok, 'a.py'), [], ok)

    def test_listed_network_literals_but_not_addresses_inside_them(self):
        self.assertEqual(rules('set_real_ip_from 173.245.48.0/20;', 'a.conf'), [])
        self.assertEqual(rules("'10.0.0.0/8',", 'a.py'), [])
        self.assertTrue(rules('upstream 173.245.' + '48.7;', 'a.conf'))
        self.assertTrue(rules('peer 10.' + '0.0.0/9', 'a.py'))

    def test_versions_and_numbers_are_not_addresses(self):
        for line in (
            'jdk-21.0.13.1%2B2',
            'version 1.2.3.4.5',
            'v10.1.2.3',
            'M512 64C264.6 64 64 264.6',
        ):
            self.assertEqual(rules(line, 'a.js'), [], line)

    def test_history_keeps_older_test_values(self):
        line = 'gw ' + '10.' + '0.0.9'
        self.assertEqual(rules(line, 'a.py', addresses=False), [])


class HostNames(unittest.TestCase):
    def test_urls_mail_quoted_and_prose(self):
        self.assertTrue(rules('fetch("https://api.' + DOMAIN + '/v1")', 'a.js'))
        self.assertTrue(rules('mail admin@' + DOMAIN, 'a.js'))
        self.assertTrue(rules("host = '" + DOMAIN + "'", 'a.py'))
        self.assertTrue(rules('Point the site ' + DOMAIN + ' at the proxy.', 'guide.md'))

    def test_reserved_and_listed_hosts_pass(self):
        for line in (
            'https://electerm.example.com/path',
            "'sso.example.org:8443'",
            'admin@corp.example',
            'https://ci.example.test/x',
            'https://github.com/x/y',
            'curl https://raw.githubusercontent.com/a/b/c',
        ):
            self.assertEqual(rules(line, 'a.md'), [], line)

    def test_code_and_script_names_are_not_hosts(self):
        for line in ('run bootstrap.sh then install.sh', 'common.run(x)', "open('package.json')"):
            self.assertEqual(rules(line, 'a.md'), [], line)

    def test_prose_rule_applies_to_documents_only(self):
        self.assertEqual(rules('value = obj.store' + '.top', 'a.js'), [])


class DeploymentPaths(unittest.TestCase):
    def test_panel_project_directories_must_be_placeholders(self):
        base = '/www/server/panel/data/compose/'
        for name in ('<project>', 'example-project', '$project', '${PROJECT}', '*'):
            self.assertEqual(
                rules('--compose-file ' + base + name + '/docker-compose.yaml', 'a.md'), [], name
            )
        found = rules('--compose-file ' + base + 'my' + 'site/docker-compose.yaml', 'a.md')
        self.assertTrue(any('deployment path' in f for f in found))
        self.assertTrue(rules('cd /opt/1panel/apps/openresty/' + 'shop' + 'front', 'a.sh'))


class Layers(unittest.TestCase):
    def test_public_layer_never_reads_a_key(self):
        env = {**os.environ, 'PRIVACY_SCAN_KEY': 'not-hex'}
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--public', '--text', str(SCRIPT)],
            capture_output=True,
            text=True,
            env=env,
        )
        # A key in the environment is ignored (an invalid one would exit).
        self.assertEqual(result.returncode, 0, result.stderr)
        for option in ('--require-private', '--key-check', '--add-private'):
            result = subprocess.run(
                [sys.executable, str(SCRIPT), '--public', option], capture_output=True, text=True
            )
            self.assertNotEqual(result.returncode, 0, option)

    def test_only_trusted_workflow_jobs_receive_the_key(self):
        workflows = ROOT / '.github' / 'workflows'
        for path in workflows.glob('*.yml'):
            text = path.read_text()
            self.assertNotIn('pull_request_target', text, path.name)
            self.assertNotIn('workflow_run', text, path.name)
        ci = (workflows / 'ci.yml').read_text()
        jobs = ci.split('\n  privacy-maintainer:\n')
        self.assertEqual(len(jobs), 2)
        self.assertNotIn('secrets.', jobs[0])
        maintainer = jobs[1].split('\n\n  ', 1)[0]
        self.assertIn(
            'github.event.pull_request.head.repo.full_name == github.repository', maintainer
        )
        self.assertIn('--require-private', maintainer)
        self.assertNotIn('secrets.', jobs[1].split('\n\n  ', 1)[1])
        release = (workflows / 'release.yml').read_text()
        self.assertIn('--require-private', release)


class Credentials(unittest.TestCase):
    def test_key_material_and_tokens(self):
        for line in (
            '-----BEGIN ' + 'OPENSSH PRIVATE KEY-----',
            'token=' + 'ghp_' + 'A' * 36,
            'AKIA' + 'B' * 16,
            'eyJ' + 'a' * 12 + '.eyJ' + 'b' * 12 + '.' + 'c' * 12,
            'https://hooks.' + 'slack.com/services/' + 'T0' * 12,
        ):
            self.assertTrue(any('credential' in f for f in rules(line, 'a.txt')), line)
        self.assertEqual(rules("SECRET = 'fixture-secret-not-real'", 'a.py'), [])


class History(unittest.TestCase):
    def test_messages_and_removed_files_are_scanned(self):
        with tempfile.TemporaryDirectory() as work:
            repo = Path(work)

            def git(*args, email='t@example.com'):
                subprocess.run(
                    [
                        'git',
                        '-C',
                        str(repo),
                        '-c',
                        'user.name=t',
                        '-c',
                        'user.email=' + email,
                        *args,
                    ],
                    check=True,
                    capture_output=True,
                )

            git('init', '-q')
            (repo / 'a.md').write_text('deploys to ' + HOST + '\n')
            git('add', 'a.md')
            git('commit', '-qm', 'first')
            (repo / 'a.md').write_text('clean\n')
            git('commit', '-qam', 'moved to ' + HOST)
            git('tag', '-a', 'v1.0.0', '-m', 'release for ' + HOST)
            git('commit', '-q', '--allow-empty', '-m', 'empty', email='root@' + HOST)
            with patch.object(privacy, 'ROOT', repo):
                s = scanner((HOST,))
                privacy.scan_history(s, ['HEAD'])
                where = ' '.join(s.findings)
                self.assertIn('(a.md)', where)
                self.assertIn('message', where)
                self.assertIn('refs/tags/v1.0.0 message', where)
                self.assertIn('identity', where)
                self.assertNotIn(HOST, where)
                s = scanner((HOST,))
                privacy.scan_tree(s, 'HEAD')
                self.assertEqual(s.findings, [])

    def test_a_key_that_did_not_make_the_digests_is_refused(self):
        env = {**os.environ, 'PRIVACY_SCAN_KEY': KEY.hex()}
        env.pop('PRIVACY_SCAN_KEY_FILE', None)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--key-check'],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        line = result.stdout.split()
        self.assertEqual(line[0], 'key-check')
        self.assertEqual(line[1], hmac.new(KEY, privacy.KEY_CHECK, hashlib.sha256).hexdigest())
        with tempfile.TemporaryDirectory() as work:
            config = Path(work)
            (config / 'allowlist.json').write_text('{"hosts": []}')
            (config / 'private-digests.txt').write_text(
                'key-check ' + '0' * 64 + '\n' + digest(HOST) + '\n'
            )
            with patch.object(privacy, 'CONFIG', config), patch.dict(os.environ, env, clear=True):
                with patch.object(sys, 'argv', ['check-privacy.py', '--text', str(SCRIPT)]):
                    self.assertEqual(privacy.main(), 2)
                (config / 'private-digests.txt').write_text(result.stdout + digest(HOST) + '\n')
                with patch.object(sys, 'argv', ['check-privacy.py', '--text', str(SCRIPT)]):
                    self.assertEqual(privacy.main(), 0)

    def test_a_required_key_must_be_present(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('PRIVACY_SCAN_KEY')}
        result = subprocess.run(
            [sys.executable, str(SCRIPT), '--require-private', '--text', str(SCRIPT)],
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(result.returncode, 2)


class Repository(unittest.TestCase):
    def test_tracked_files_pass_the_generic_rules(self):
        s = privacy.Scanner(None, set())
        privacy.scan_tree(s)
        self.assertEqual(s.findings, [])


if __name__ == '__main__':
    unittest.main()
