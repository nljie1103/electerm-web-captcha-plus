"""Release downloads (scripts/manager/git_fetch.py and bootstrap.sh): what is
tried again, what is not, and that no wait is without end."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from manager import common, git_fetch, messages, release  # noqa: E402

TAG = 'v1.2.3'
CUT = 'fatal: early EOF\nfatal: fetch-pack: invalid index-pack output'
# Stands before the real git: the first lines of `plan` are what it does.
FAKE = """#!/bin/sh
case " $* " in *' fetch '*) ;; *) exec {git} "$@" ;; esac
echo x >> {work}/asked
step=$(sed -n "$(wc -l < {work}/asked)p" {work}/plan)
[ -n "$step" ] || exec {git} "$@"
printf '%b\\n' "$step" >&2
exit 128
"""


class Downloads(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='git-fetch-'))
        self.addCleanup(shutil.rmtree, self.work)
        self.git = shutil.which('git')
        self.origin, self.repo = self.work / 'origin', self.work / 'repo'
        for path in (self.origin, self.repo):
            self.run_git('init', '--quiet', str(path), at=None)
        (self.origin / 'file').write_text('released')
        self.run_git('add', '.')
        who = ['-c', 'user.name=x', '-c', 'user.email=x@example.test']
        self.run_git(*who, 'commit', '--quiet', '-m', 'x')
        self.run_git(*who, 'tag', '-a', TAG, '-m', TAG)
        self.bin = self.work / 'bin'
        self.bin.mkdir()
        (self.bin / 'git').write_text(FAKE.format(git=self.git, work=self.work))
        (self.bin / 'git').chmod(0o755)
        self.env = {**os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}'}

    def run_git(self, *args, at='origin'):
        place = ['-C', str(self.origin)] if at else []
        subprocess.run([self.git, *place, *args], check=True, capture_output=True)

    def plan(self, *steps):
        (self.work / 'plan').write_text(''.join(s.replace('\n', '\\n') + '\n' for s in steps))
        (self.work / 'asked').unlink(missing_ok=True)

    def asked(self):
        return len((self.work / 'asked').read_text().splitlines())

    def has_tag(self):
        return (
            subprocess.run(
                [self.git, '-C', str(self.repo), 'cat-file', '-t', 'refs/tags/' + TAG],
                capture_output=True,
                text=True,
            ).stdout.strip()
            == 'tag'
        )

    def fetch(self, *steps, **options):
        self.plan(*steps)
        waits = []
        with patch.dict(os.environ, self.env), patch.object(git_fetch.time, 'sleep'):
            git_fetch.fetch_tag(
                self.repo, 'file://' + str(self.origin), TAG, retry=waits.append, **options
            )
        return waits

    def test_an_interrupted_download_is_tried_again_twice(self):
        self.assertEqual(self.fetch(CUT, 'fatal: unable to access: Could not resolve host'), [3, 6])
        self.assertEqual(self.asked(), 3)
        self.assertTrue(self.has_tag())

    def test_a_lock_of_the_cut_attempt_does_not_hinder_the_next(self):
        (self.repo / '.git/shallow.lock').write_text('')
        self.fetch(CUT)
        self.assertTrue(self.has_tag())

    def test_three_failures_are_the_end(self):
        with self.assertRaises(git_fetch.FetchError) as raised:
            self.fetch(CUT, CUT, CUT)
        self.assertEqual((raised.exception.kind, self.asked()), ('network', 3))

    def test_what_does_not_pass_by_itself_is_not_tried_again(self):
        for text in (
            "fatal: couldn't find remote ref refs/tags/" + TAG,
            "fatal: repository 'https://github.com/x/' not found",
            'fatal: unable to access: server certificate verification failed',
            'fatal: cannot open file: No space left on device',
        ):
            with self.subTest(text), self.assertRaises(git_fetch.FetchError) as raised:
                self.fetch(text)
            self.assertEqual((raised.exception.kind, self.asked()), ('refused', 1))
        self.assertFalse(self.has_tag())

    def test_a_server_that_says_nothing_does_not_hold_it_for_ever(self):
        with socket.socket() as silent:
            silent.bind(('127.0.0.1', 0))
            silent.listen(5)
            begin = time.monotonic()
            with patch.dict(os.environ, {'no_proxy': '*', 'NO_PROXY': '*'}), self.assertRaises(
                git_fetch.FetchError
            ) as raised:
                git_fetch.fetch_tag(
                    self.repo, f'http://127.0.0.1:{silent.getsockname()[1]}/x.git', TAG, limit=2
                )
        self.assertEqual(raised.exception.kind, 'timeout')
        self.assertLess(time.monotonic() - begin, 10)

    def test_the_installer_says_what_to_do_in_chinese(self):
        for steps, words in (
            (
                (CUT,) * 3,
                '从 GitHub 下载 v1.2.3 时连续三次连接失败，请检查本服务器的网络、DNS 与代理后重试',
            ),
            (("fatal: couldn't find remote ref x",), '无法从 GitHub 下载 v1.2.3：该版本不存在'),
        ):
            self.plan(*steps)
            with patch.dict(os.environ, self.env), patch.object(
                git_fetch.time, 'sleep'
            ), patch.object(release.deploy, 'REPO', 'file://' + str(self.origin)), patch(
                'builtins.print'
            ), self.assertRaises(common.InstallError) as raised, release.checkout(TAG):
                self.fail('nothing was downloaded')
            self.assertIn(words, messages.explain(raised.exception, 'zh'))
            self.assertEqual(raised.exception.code, 'release-unreachable')
        for text in release.NOT_DOWNLOADED.values():
            text = text.format(TAG)
            self.assertNotEqual(messages.explain(common.InstallError(text), 'zh'), text)

    def test_bootstrap_tries_again_checks_what_came_and_runs_nothing_else(self):
        # Its own version and key: what arrives is not the release, whatever it
        # took to get it.
        version = (ROOT / 'bootstrap.sh').read_text().split('local version=')[1].split('\n')[0]
        fake = self.bin / 'sleep'
        fake.write_text('#!/bin/sh\n')
        fake.chmod(0o755)

        def bootstrap(*steps):
            self.plan(*steps)
            return subprocess.run(
                ['bash', str(ROOT / 'bootstrap.sh'), 'status'],
                env={
                    **self.env,
                    'GIT_CONFIG_COUNT': '1',
                    'GIT_CONFIG_KEY_0': f'url.file://{self.origin}.insteadOf',
                    'GIT_CONFIG_VALUE_0': 'https://github.com/nljie1103/electerm-web-captcha-plus.git',
                    'TMPDIR': str(self.work),
                },
                capture_output=True,
                text=True,
                timeout=60,
            )

        failed = bootstrap(CUT, CUT, CUT)
        self.assertEqual((failed.returncode, self.asked()), (1, 3))
        self.assertIn(f'无法从 GitHub 下载 {version}，未执行任何操作', failed.stderr)
        who = ['-c', 'user.name=x', '-c', 'user.email=x@example.test']
        (self.origin / 'scripts/manager').mkdir(parents=True)
        (self.origin / 'scripts/manager/signature.py').write_text('print("run")')
        self.run_git('add', '.')
        self.run_git(*who, 'commit', '--quiet', '-m', 'y')
        self.run_git(*who, 'tag', '-a', version, '-m', version)
        other = bootstrap(CUT)
        self.assertEqual((other.returncode, self.asked()), (1, 2))
        self.assertIn('is not the release this script installs; nothing was run', other.stderr)
        self.assertEqual([p.name for p in self.work.glob('tmp.*')], [])


if __name__ == '__main__':
    unittest.main()
