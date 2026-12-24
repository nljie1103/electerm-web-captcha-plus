"""Release authenticity: only a tag signed with a trusted key, for exactly the
requested version, is ever checked out, run or installed (manager/signature.py,
manager/release.py, update-agent.py, docker_agent.py, bootstrap.sh). Real Git
repositories and signatures; the throwaway keys come from release_signing.py.
"""

import base64
import hashlib
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'test'))
import docker_agent  # noqa: E402
import release_signing as signing  # noqa: E402
from job_errors import JobError  # noqa: E402
from manager import common, deploy, release, signature  # noqa: E402

_spec = importlib.util.spec_from_file_location('agent_sig', ROOT / 'scripts/update-agent.py')
agent = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent)

OWNER, STRANGER = b'owner of the test releases', b'somebody else'
KEYS = ((signing.public_key(OWNER), 'v1.0.0', None),)
# RFC 8032, section 7.1: secret key omitted, (public, message, signature).
RFC = (
    (
        'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a',
        '',
        'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155'
        '5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b',
    ),
    (
        '3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c',
        '72',
        '92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da'
        '085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00',
    ),
    (
        'fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025',
        'af82',
        '6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac'
        '18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a',
    ),
)


class Releases(unittest.TestCase):
    """A local release repository with v1.1.0 (signed) and one commit more."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.repo = self.work / 'origin'
        self.git('init', '-q', '-b', 'main', str(self.repo), at=self.work)
        self.commit = self.release('1.1.0')
        signing.signed_tag(self.repo, 'v1.1.0', self.commit, OWNER)

    def git(self, *args, at=None):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        env.update(GIT_AUTHOR_NAME='T', GIT_COMMITTER_NAME='T')
        env.update(GIT_AUTHOR_EMAIL='t@example.com', GIT_COMMITTER_EMAIL='t@example.com')
        return (
            subprocess.run(
                ['git', '-C', str(at or self.repo), *args], check=True, capture_output=True, env=env
            )
            .stdout.decode()
            .strip()
        )

    def release(self, version, marker='genuine'):
        """A release commit whose installer records that it ran."""
        (self.repo / 'package.json').write_text('{"version": "' + version + '"}\n')
        (self.repo / 'install.sh').write_text(
            f'printf "{marker} %s\\n" "$*" >"$CAPTCHA_PLUS_TEST_RAN"\n'
        )
        target = self.repo / 'scripts/manager'
        target.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / 'scripts/manager/signature.py', target)
        self.git('add', '-A')
        self.git('commit', '-q', '--allow-empty', '-m', 'release ' + version)
        return self.git('rev-parse', 'HEAD')

    def forgeries(self):
        """name -> a function that replaces v1.1.0 by something not authentic."""
        tag = 'v1.1.0'

        def modified():
            # Changed files under the genuine, signed tag's words.
            changed = self.release('1.1.0', 'tampered')
            genuine = signing.payload(tag, self.commit)
            signing.write_tag(
                self.repo, tag, signing.payload(tag, changed) + signing.sign(genuine, OWNER)
            )

        def broken():
            content = signing.payload(tag, self.commit)
            armor = bytearray(signing.sign(content, OWNER))
            # One base64 character inside the signature value.
            armor[-60] = ord('A') if armor[-60] != ord('A') else ord('B')
            signing.write_tag(self.repo, tag, content + bytes(armor))

        def unsigned():
            signing.write_tag(self.repo, tag, signing.payload(tag, self.commit))

        def lightweight():
            self.git('update-ref', 'refs/tags/' + tag, self.commit)

        def stranger():
            signing.signed_tag(self.repo, tag, self.release('1.1.0', 'tampered'), STRANGER)

        def renamed():
            # The owner's signature, but of another version.
            older = signing.payload('v1.0.5', self.commit)
            signing.write_tag(self.repo, tag, older + signing.sign(older, OWNER))

        def moved():
            self.git('update-ref', 'refs/tags/' + tag, self.release('1.1.0', 'tampered'))

        def other_use():
            content = signing.payload(tag, self.commit)
            signing.write_tag(
                self.repo, tag, content + signing.sign(content, OWNER, namespace=b'file')
            )

        def appended():
            content = signing.payload(tag, self.commit)
            signing.write_tag(
                self.repo, tag, content + signing.sign(content, OWNER) + b'more text\n'
            )

        return {
            name: value for name, value in locals().items() if callable(value) and name != 'self'
        }


class Verifier(Releases):
    def test_ed25519_matches_the_rfc_vectors_and_refuses_changes(self):
        for public, message, value in RFC:
            public, message, value = map(bytes.fromhex, (public, message, value))
            self.assertTrue(signature.ed25519_valid(public, message, value))
            self.assertFalse(signature.ed25519_valid(public, message + b'x', value))
            self.assertFalse(signature.ed25519_valid(public, message, value[:-1] + b'\x7f'))
            # The same signature with s + L is another encoding, not valid.
            s = int.from_bytes(value[32:], 'little') + signature._L
            self.assertFalse(
                signature.ed25519_valid(public, message, value[:32] + s.to_bytes(32, 'little'))
            )
            self.assertFalse(signature.ed25519_valid(b'\xff' * 32, message, value))

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'OpenSSH is not installed')
    def test_openssh_agrees_in_both_directions(self):
        # OpenSSH accepts what the test signer makes ...
        content = signing.payload('v1.1.0', self.commit)
        (self.work / 'sig').write_bytes(signing.sign(content, OWNER))
        (self.work / 'allowed').write_text('owner ssh-ed25519 ' + KEYS[0][0] + '\n')
        check = ['ssh-keygen', '-Y', 'verify', '-f', str(self.work / 'allowed'), '-I', 'owner']
        check += ['-n', 'git', '-s', str(self.work / 'sig')]
        self.assertEqual(subprocess.run(check, input=content, capture_output=True).returncode, 0)
        # ... and this verifier accepts what OpenSSH and Git make.
        key = self.work / 'key'
        subprocess.run(
            ['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', '', '-f', str(key)], check=True
        )
        self.git(
            '-c',
            'gpg.format=ssh',
            '-c',
            'user.signingkey=' + str(key),
            'tag',
            '-s',
            'v1.2.0',
            '-m',
            'Electerm Web CAPTCHA Plus v1.2.0',
            self.commit,
        )
        public = key.with_suffix('.pub').read_text().split()[1]
        self.assertEqual(
            signature.verify_release(self.repo, 'v1.2.0', ((public, 'v1.0.0', None),)), self.commit
        )
        with self.assertRaisesRegex(signature.SignatureError, 'unknown key'):
            signature.verify_release(self.repo, 'v1.2.0', KEYS)

    def test_published_releases_are_signed_with_the_pinned_key(self):
        tags = subprocess.run(
            ['git', '-C', str(ROOT), 'tag', '-l', 'v0.1[0-9].*'], capture_output=True, text=True
        ).stdout.split()
        if 'v0.13.0' not in tags:
            self.skipTest('release tags are not fetched here')
        for tag in tags:
            self.assertRegex(signature.verify_release(ROOT, tag), '^[0-9a-f]{40}$')
        self.assertEqual(
            signature.fingerprint(signature.RELEASE_KEYS[0][0]),
            'SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o',
        )

    def test_only_the_genuine_release_verifies(self):
        self.assertEqual(signature.verify_release(self.repo, 'v1.1.0', KEYS), self.commit)
        forgeries = self.forgeries()
        self.assertGreaterEqual(len(forgeries), 9)
        for name, forge in forgeries.items():
            with self.subTest(name):
                forge()
                with self.assertRaises(signature.SignatureError):
                    signature.verify_release(self.repo, 'v1.1.0', KEYS)
        for tag in ('v1.9.9', '../v1.1.0', '--help', 'v1.1', ''):
            with self.subTest(tag), self.assertRaises(signature.SignatureError):
                signature.verify_release(self.repo, tag, KEYS)

    def test_keys_are_trusted_only_for_their_own_versions(self):
        old, new = signing.public_key(OWNER), signing.public_key(STRANGER)
        # The change of keys: v1.1.0, signed with the old key, brings this list.
        keys = ((old, 'v1.0.0', 'v1.1.0'), (new, 'v1.2.0', None))
        self.assertEqual(signature.verify_release(self.repo, 'v1.1.0', keys), self.commit)
        for tag, seed, trusted in (
            ('v1.2.0', STRANGER, True),
            ('v1.2.0', OWNER, False),
            ('v1.1.0', STRANGER, False),
            ('v0.9.0', OWNER, False),
        ):
            with self.subTest(tag=tag, seed=seed):
                signing.signed_tag(self.repo, tag, self.commit, seed)
                if trusted:
                    signature.verify_release(self.repo, tag, keys)
                else:
                    with self.assertRaisesRegex(signature.SignatureError, 'unknown key'):
                        signature.verify_release(self.repo, tag, keys)


class Downloads(Releases):
    """Every way a release reaches a host."""

    def setUp(self):
        super().setUp()
        self.ran = self.work / 'ran'
        for item in (
            patch.dict(os.environ, {'CAPTCHA_PLUS_TEST_RAN': str(self.ran)}),
            patch.object(deploy, 'REPO', str(self.repo)),
            patch.object(agent, 'REPO', str(self.repo)),
            patch.object(agent, 'latest_stable', lambda: 'v1.1.0'),
            patch.object(agent, 'backup_settings', lambda settings: None),
            patch.object(signature, 'RELEASE_KEYS', KEYS),
            patch.object(release.verified_commit, '__defaults__', (KEYS,)),
            patch.object(signature.verify_release, '__defaults__', (KEYS, None)),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.installed = self.work / 'installed'
        self.installed.mkdir()
        (self.installed / 'package.json').write_text('{"version": "1.0.0"}\n')

    def leftovers(self):
        return [p for p in Path(tempfile.gettempdir()).glob('electerm-captcha-release-*')]

    def test_checkout_yields_the_signed_commit_or_nothing(self):
        before = self.leftovers()
        with release.checkout('v1.1.0') as repo:
            self.assertEqual(self.git('rev-parse', 'HEAD', at=repo), self.commit)
        for name, forge in self.forgeries().items():
            with self.subTest(name):
                forge()
                with self.assertRaises(common.InstallError) as raised:
                    with release.checkout('v1.1.0'):
                        self.fail('checked out')
                self.assertEqual(raised.exception.code, 'release-signature')
        self.assertEqual(self.leftovers(), before)

    def upgrade(self):
        def finish(repo, command, env):
            subprocess.run(['bash', str(repo / 'install.sh'), *command], check=True, env=env)
            shutil.copy(repo / 'package.json', self.installed / 'package.json')

        with patch.object(agent, 'run_installer', finish), patch.object(
            agent, 'prune_settings_backups', lambda *a: None
        ):
            agent.upgrade('v1.1.0', self.work, self.installed, ['docker', 'upgrade'])

    def test_online_update_runs_only_a_verified_installer(self):
        for name, forge in self.forgeries().items():
            with self.subTest(name):
                forge()
                with self.assertRaises(JobError) as raised:
                    self.upgrade()
                self.assertEqual(raised.exception.code, 'release-signature')
                self.assertFalse(self.ran.exists())
                self.assertEqual(agent.installed_tag(self.installed), 'v1.0.0')
        # A refused update leaves nothing behind that stops the genuine one.
        signing.signed_tag(self.repo, 'v1.1.0', self.commit, OWNER)
        self.upgrade()
        self.assertEqual(self.ran.read_text(), 'genuine docker upgrade\n')
        self.assertEqual(agent.installed_tag(self.installed), 'v1.1.0')

    def test_an_interrupted_download_changes_nothing(self):
        real = subprocess.run

        def cut(command, **options):
            if 'fetch' in command:
                raise subprocess.CalledProcessError(128, command)
            return real(command, **options)

        with patch.object(agent.subprocess, 'run', cut), self.assertRaises(JobError) as raised:
            self.upgrade()
        self.assertEqual(raised.exception.code, 'download-failed')
        self.assertFalse(self.ran.exists())
        self.upgrade()
        self.assertTrue(self.ran.exists())

    def test_docker_agent_verifies_and_still_refuses_a_moved_tag(self):
        source = type('Source', (), {'repo': str(self.repo), 'keys': KEYS})()
        repo, commit = docker_agent.fetch_release(source, 'v1.1.0', self.work, {'releases': {}})
        self.assertEqual(commit, self.commit)
        shutil.rmtree(repo)
        # Signed again by the owner's key, but not what this host saw before.
        signing.signed_tag(self.repo, 'v1.1.0', self.release('1.1.0'), OWNER)
        with self.assertRaises(JobError) as raised:
            docker_agent.fetch_release(
                source, 'v1.1.0', self.work, {'releases': {'v1.1.0': commit}}
            )
        self.assertEqual(raised.exception.code, 'release-integrity')
        shutil.rmtree(repo)
        for name, forge in self.forgeries().items():
            with self.subTest(name):
                forge()
                with self.assertRaises(JobError) as raised:
                    docker_agent.fetch_release(source, 'v1.1.0', self.work, {'releases': {}})
                self.assertEqual(raised.exception.code, 'release-signature')
                shutil.rmtree(repo)

    def test_the_release_key_is_replaced_only_for_a_test_source(self):
        with patch.dict(os.environ, {docker_agent.TEST_KEY: signing.public_key(STRANGER)}):
            for name in (docker_agent.TEST_REPO, docker_agent.TEST_LATEST):
                os.environ.pop(name, None)
            self.assertIs(docker_agent.Release().keys, signature.RELEASE_KEYS)

    def test_an_explicit_version_is_staged_from_the_verified_commit(self):
        checkout = self.work / 'checkout'
        self.git('clone', '-q', '--no-tags', str(self.repo), str(checkout), at=self.work)
        with patch.object(common, 'ROOT', checkout):
            self.assertEqual(deploy.ref_for('v1.1.0'), self.commit)
            self.git('tag', '-d', 'v1.1.0', at=checkout)
            self.forgeries()['stranger']()
            with self.assertRaises(common.InstallError) as raised:
                deploy.ref_for('v1.1.0')
            self.assertEqual(raised.exception.code, 'release-signature')

    def bootstrap(self, **replace):
        """bootstrap.sh for the local repository and test key, nothing else changed."""
        script = (ROOT / 'bootstrap.sh').read_text()
        for name, value in {
            'version': 'v1.1.0',
            'repo': str(self.repo),
            'key': KEYS[0][0],
            **replace,
        }.items():
            script, count = re.subn(rf'(?m)^  local {name}=.*$', f'  local {name}={value}', script)
            self.assertEqual(count, 1, name)
        return subprocess.run(
            ['bash', '-s', '--', 'docker', 'install'],
            input=script,
            capture_output=True,
            text=True,
            cwd=self.work,
        )

    def test_bootstrap_verifies_before_it_runs_the_installer(self):
        genuine = self.bootstrap()
        self.assertEqual(genuine.returncode, 0, genuine.stderr)
        self.assertEqual(self.ran.read_text(), 'genuine docker install\n')
        self.ran.unlink()
        replaced = self.bootstrap(verifier='0' * 64)
        self.assertIn('nothing was run', replaced.stderr)
        self.assertNotEqual(replaced.returncode, 0)
        for name, forge in self.forgeries().items():
            with self.subTest(name):
                forge()
                refused = self.bootstrap()
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('nothing was run', refused.stderr)
                self.assertFalse(self.ran.exists())

    def test_bootstrap_pins_this_verifier_and_key(self):
        script = (ROOT / 'bootstrap.sh').read_text()
        verifier = hashlib.sha256((ROOT / 'scripts/manager/signature.py').read_bytes()).hexdigest()
        self.assertIn('\n  local verifier=' + verifier + '\n', script)
        importlib.reload(signature)
        key = signature.RELEASE_KEYS[-1][0]
        self.assertIn('\n  local key=' + key + '\n', script)
        self.assertIn('\n  # ' + signature.fingerprint(key) + '\n', script)
        self.assertEqual(len(base64.b64decode(key)), 51)


if __name__ == '__main__':
    unittest.main()
