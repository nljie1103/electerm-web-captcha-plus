"""Publishing a release: tools/start-release.sh (the owner's trigger) and
tools/publish-release.py (the Release workflow). GitHub is simulated."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('publish_release', ROOT / 'tools/publish-release.py')
publish_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish_release)

TAG = 'v1.2.3'
OWNER = publish_release.OWNER
NOTES = f"""# {TAG} · 发布流程更新

## 新增与修复

- 更新发布流程。

## 迁移

无需操作。

## 验收与限制

- 全部检查通过。
"""


class GitHub:
    """The releases API as far as the publisher uses it."""

    def __init__(self, *releases, publisher=None):
        self.releases = {r['id']: r for r in releases}
        self.publisher = publisher
        self.written = []

    def api(self, path, method='GET', body=None):
        if method == 'PATCH':
            self.written.append(body)
            release = self.releases[int(path.rsplit('/', 1)[1])]
            release.update({k: v for k, v in body.items() if k != 'make_latest'})
            if self.publisher:
                release['author'] = {'login': self.publisher}
            return release
        if path.startswith('releases?'):
            return list(self.releases.values())
        public = [r for r in self.releases.values() if not r['draft']]
        if path == 'releases/latest':
            return max(public, key=lambda r: r['tag_name'])
        found = [r for r in public if path == 'releases/tags/' + r['tag_name']]
        if not found:
            raise publish_release.Stop('HTTP 404')
        return found[0]


def release(**changes):
    return {
        'id': 7,
        'tag_name': TAG,
        'draft': True,
        'prerelease': False,
        'name': 'draft',
        'body': 'draft',
        'author': {'login': OWNER},
        'assets': [],
        'html_url': 'https://example.test/release',
        **changes,
    }


class Publisher(unittest.TestCase):
    def publish(self, github):
        with patch.object(publish_release, 'api', github.api), patch.object(
            publish_release.time, 'sleep'
        ), contextlib.redirect_stdout(io.StringIO()):
            return publish_release.publish(TAG, NOTES)

    def refused(self, github, reason):
        with self.assertRaisesRegex(publish_release.Stop, reason):
            self.publish(github)
        self.assertFalse([r for r in github.releases.values() if not r['draft']])

    def test_the_owners_draft_becomes_the_release_with_the_tagged_notes(self):
        github = GitHub(release(), release(id=6, tag_name='v1.2.2', draft=False))
        done = self.publish(github)
        self.assertFalse(done['draft'])
        self.assertEqual(done['author']['login'], OWNER)
        self.assertEqual(done['name'], f'{TAG} · 发布流程更新')
        self.assertTrue(done['body'].startswith('## 新增与修复'))
        self.assertEqual(len(github.written), 1)

    def test_a_repeated_run_only_verifies(self):
        title, body = publish_release.check_release.notes_title_body(NOTES)
        github = GitHub(release(draft=False, name=title, body=body))
        self.publish(github)
        self.assertEqual(github.written, [])

    def test_nothing_is_published_without_the_owners_own_draft(self):
        self.refused(GitHub(), 'no draft Release')
        self.refused(GitHub(release(author={'login': 'github-actions[bot]'})), 'belongs to')
        self.refused(GitHub(release(), release(id=8)), '2 releases exist')
        self.refused(GitHub(release(assets=[{'name': 'x'}])), 'uploaded files')

    def test_another_publisher_is_withdrawn(self):
        github = GitHub(release(), publisher='github-actions[bot]')
        self.refused(github, 'withdrawn')
        self.assertTrue(github.releases[7]['draft'])

    def test_a_public_release_that_differs_from_the_notes_fails(self):
        github = GitHub(release(draft=False, name=f'{TAG} · 另一个标题', body='## 迁移'))
        with self.assertRaisesRegex(publish_release.Stop, 'fails verification'):
            self.publish(github)
        self.assertEqual(github.written, [])

    def test_it_runs_only_in_the_workflow_of_the_verified_tag(self):
        inside = {
            'GITHUB_ACTIONS': 'true',
            'GITHUB_REF': 'refs/tags/candidate/' + TAG,
            'VERIFIED_TAG': 'a',
        }
        for environment in (
            {**inside, 'GITHUB_ACTIONS': ''},
            {**inside, 'GITHUB_REF': 'refs/heads/main'},
            {**inside, 'GITHUB_REF': 'refs/tags/' + TAG},
            {**inside, 'VERIFIED_TAG': 'b'},
        ):
            with patch.dict(os.environ, environment), patch.object(
                publish_release.check_release, 'git', return_value='a'
            ), patch.object(publish_release, 'publish') as publish, contextlib.redirect_stderr(
                io.StringIO()
            ):
                self.assertEqual(publish_release.main(['x', TAG]), 1)
            publish.assert_not_called()

    def test_requests_are_bounded_and_repeated_at_most_twice(self):
        def fail(code):
            return urllib.error.HTTPError('u', code, 'x', {}, None)

        for error, attempts in ((fail(502), 3), (OSError('reset'), 3), (fail(403), 1)):
            with patch.object(
                publish_release.urllib.request, 'urlopen', side_effect=error
            ) as urlopen, patch.object(publish_release.time, 'sleep') as sleep:
                with self.assertRaises(publish_release.Stop):
                    publish_release.fetch('https://example.test')
            self.assertEqual(urlopen.call_count, attempts)
            self.assertEqual(sleep.call_count, attempts - 1)
            self.assertTrue(all(call[1]['timeout'] <= 30 for call in urlopen.call_args_list))


FAKE_GH = """#!/usr/bin/env bash
# The gh commands start-release.sh uses, on $STATE/releases.json.
set -euo pipefail
echo "$*" >>"$STATE/gh.log"
query=
for ((i = 1; i <= $#; i++)); do [ "${!i}" != --jq ] || { n=$((i + 1)); query=${!n}; }; done
case "$*" in
  'api user '*) echo "$LOGIN" ;;
  api*/commits/*) echo "${VERIFIED:-true}" ;;
  *'/releases?per_page'*) if [ -e "$STATE/lag" ]; then rm "$STATE/lag"; else jq -r "$query" "$STATE/releases.json"; fi ;;
  'release create '*)
    [ -z "${LAG:-}" ] || touch "$STATE/lag"
    git ls-remote --exit-code origin "refs/tags/candidate/$3" >/dev/null && echo late >>"$STATE/gh.log"
    jq --arg tag "$3" --arg login "$LOGIN" '. + [{tag_name:$tag,draft:true,author:{login:$login}}]' \\
      "$STATE/releases.json" >"$STATE/new" && mv "$STATE/new" "$STATE/releases.json" ;;
  # What GitHub does with a ref: main moves only forward and as its ruleset allows.
  'api -X PATCH '*/git/refs/heads/main*)
    [ -z "${REFUSED:-}" ] && [ "$7 $8" = '-F force=false' ] || { echo refused >&2; exit 1; }
    git -C "$REMOTE" merge-base --is-ancestor main "${6#sha=}"
    git -C "$REMOTE" update-ref refs/heads/main "${6#sha=}" ;;
  'api -X POST '*/git/refs*) git -C "$REMOTE" update-ref "${6#ref=}" "${8#sha=}" '' ;;
  'run list '*) echo "https://example.test/run" ;;
  *) echo "unexpected gh $*" >&2; exit 9 ;;
esac
"""


@unittest.skipUnless(shutil.which('jq') and shutil.which('ssh-keygen'), 'needs jq and ssh-keygen')
class Trigger(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.repo, self.remote = self.root / 'repo', self.root / 'remote.git'
        self.state = self.root / 'state'
        (self.root / 'bin').mkdir()
        self.state.mkdir()
        (self.state / 'releases.json').write_text('[]')
        gh = self.root / 'bin/gh'
        gh.write_text(FAKE_GH)
        gh.chmod(0o755)
        subprocess.run(
            ['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.root / 'key')],
            check=True,
        )
        self.run_git('init', '-q', '--bare', '-b', 'main', str(self.remote), cwd=self.root)
        self.run_git('init', '-q', '-b', 'main', str(self.repo), cwd=self.root)
        with (self.repo / '.git/config').open('a') as config:
            config.write(
                f'[user]\n\tname = Test\n\temail = test@example.com\n\tsigningkey = {self.root}/key\n'
                '[gpg]\n\tformat = ssh\n[commit]\n\tgpgsign = false\n'
            )
        self.run_git('remote', 'add', 'origin', str(self.remote))
        self.write('README', 'before')
        self.commit('v1.2.2')
        self.run_git('push', '-q', 'origin', 'main')
        (self.repo / 'tools').mkdir()
        for name in ('start-release.sh', 'promote-release.sh'):
            shutil.copy2(ROOT / 'tools' / name, self.repo / 'tools')
        self.write('tools/check-release.py', 'import os, sys\nsys.exit(int(os.environ["CHECK"]))\n')
        self.write(f'.github/releases/{TAG}.md', NOTES)
        self.commit(TAG)
        self.sha = self.run_git('rev-parse', 'HEAD')

    def run_git(self, *args, cwd=None):
        return subprocess.run(
            ['git', *args], cwd=cwd or self.repo, check=True, text=True, stdout=subprocess.PIPE
        ).stdout.strip()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self, message):
        self.run_git('add', '-A')
        self.run_git('commit', '-q', '-m', message)

    def start(self, **environment):
        return subprocess.run(
            ['bash', 'tools/start-release.sh', TAG],
            cwd=self.repo,
            env={
                **os.environ,
                'PATH': f'{self.root / "bin"}:{os.environ["PATH"]}',
                'STATE': str(self.state),
                'LOGIN': OWNER,
                'CHECK': '0',
                'RETRY_DELAY': '0',
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )

    def on_github(self):
        lines = self.run_git('ls-remote', str(self.remote)).splitlines()
        return {ref: sha for sha, ref in (line.split('\t') for line in lines)}

    def releases(self):
        return json.loads((self.state / 'releases.json').read_text())

    def promote(self, **environment):
        """tools/promote-release.sh as the workflow runs it, in a fresh clone."""
        clone = self.root / 'runner'
        shutil.rmtree(clone, ignore_errors=True)
        self.run_git('clone', '-q', '--no-tags', str(self.remote), str(clone), cwd=self.root)
        candidate = f'refs/tags/candidate/{TAG}'
        self.run_git(
            'fetch', '-q', '--no-tags', 'origin', f'{candidate}:refs/tags/{TAG}', cwd=clone
        )
        self.run_git('checkout', '-q', TAG, cwd=clone)
        return subprocess.run(
            ['bash', 'tools/promote-release.sh', TAG],
            cwd=clone,
            env={
                **os.environ,
                'PATH': f'{self.root / "bin"}:{os.environ["PATH"]}',
                'STATE': str(self.state),
                'REMOTE': str(self.remote),
                'GITHUB_ACTIONS': 'true',
                'GITHUB_REF': candidate,
                'VERIFIED_TAG': self.on_github()[candidate],
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_it_pushes_the_signed_candidate_after_the_owners_draft_and_ends(self):
        before = self.on_github()
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        remote = self.on_github()
        self.assertEqual(remote[f'refs/heads/release/{TAG}'], self.sha)
        self.assertEqual(remote[f'refs/tags/candidate/{TAG}^{{}}'], self.sha)
        self.assertIn('BEGIN SSH SIGNATURE', self.run_git('cat-file', 'tag', TAG))
        # main and the version tag wait for the checks: they are the workflow's.
        self.assertEqual(remote['refs/heads/main'], before['refs/heads/main'])
        self.assertNotIn(f'refs/tags/{TAG}', remote)
        # Only a draft: publishing is the workflow's.
        self.assertEqual([r['draft'] for r in self.releases()], [True])
        log = (self.state / 'gh.log').read_text()
        self.assertNotIn('late', log)
        self.assertNotIn('run watch', log)
        self.assertNotIn('check-runs', log)
        self.assertIn('https://example.test/run', result.stdout)

    def test_run_again_it_repeats_nothing(self):
        self.start()
        before = self.on_github()
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.on_github(), before)
        self.assertEqual(len(self.releases()), 1)

    def test_a_draft_that_github_lists_late_is_found_and_not_created_twice(self):
        result = self.start(LAG='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.releases()), 1)
        self.assertIn(f'refs/tags/candidate/{TAG}', self.on_github())

    def test_an_interruption_before_the_candidate_is_continued(self):
        self.run_git('push', '-q', 'origin', f'HEAD:refs/heads/release/{TAG}')
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'refs/tags/candidate/{TAG}', self.on_github())

    def test_a_corrected_commit_replaces_a_candidate_that_was_not_released(self):
        self.start()
        first = self.on_github()[f'refs/tags/candidate/{TAG}']
        self.write('README', 'corrected')
        self.run_git('add', '-A')
        self.run_git('commit', '-q', '--amend', '--no-edit')
        self.assertIn('is another commit', self.start().stderr)
        self.assertEqual(self.on_github()[f'refs/tags/candidate/{TAG}'], first)
        self.run_git('push', '-q', '--force', 'origin', f'HEAD:refs/heads/release/{TAG}')
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.on_github()[f'refs/tags/candidate/{TAG}^{{}}'], self.run_git('rev-parse', 'HEAD')
        )
        self.assertEqual(len(self.releases()), 1)

    def test_the_workflow_moves_main_and_puts_the_owners_own_tag_in_place(self):
        self.start()
        candidate = self.on_github()[f'refs/tags/candidate/{TAG}']
        for _ in range(2):  # and a second run changes nothing
            result = self.promote()
            self.assertEqual(result.returncode, 0, result.stderr)
            remote = self.on_github()
            self.assertEqual(remote['refs/heads/main'], self.sha)
            self.assertEqual(remote[f'refs/tags/{TAG}'], candidate)
        self.assertIn('already public', self.start().stderr)

    def test_nothing_moves_unless_it_is_the_verified_next_release(self):
        self.start()
        before = self.on_github()
        for environment in (
            {'VERIFIED_TAG': '0' * 40},
            {'GITHUB_REF': f'refs/tags/{TAG}'},
            {'GITHUB_ACTIONS': ''},
        ):
            self.assertEqual(self.promote(**environment).returncode, 1, environment)
        self.assertEqual(self.on_github(), before)
        # The ruleset's refusal ends it: the tag never comes before main.
        self.assertIn('was not updated', self.promote(REFUSED='1').stderr)
        self.assertEqual(self.on_github(), before)
        # main moved on meanwhile.
        self.run_git('checkout', '-q', '-b', 'other', 'HEAD~1')
        self.write('README', 'other')
        self.commit('other')
        self.run_git('push', '-q', 'origin', 'HEAD:main')
        self.assertIn('not the next commit', self.promote().stderr)
        self.assertNotIn(f'refs/tags/{TAG}', self.on_github())

    def test_a_public_version_tag_is_never_moved(self):
        self.start()
        self.run_git('push', '-q', 'origin', f'HEAD~1:refs/tags/{TAG}')
        self.assertIn('already public as another tag', self.promote().stderr)
        self.assertEqual(self.on_github()[f'refs/tags/{TAG}'], self.run_git('rev-parse', 'HEAD~1'))

    def test_a_failed_condition_changes_nothing_on_github(self):
        before = self.on_github()
        for environment, reason in (
            ({'LOGIN': 'someone'}, 'not logged in as'),
            ({'CHECK': '1'}, 'nothing was pushed'),
        ):
            result = self.start(**environment)
            self.assertEqual(result.returncode, 1, reason)
            self.assertIn(reason, result.stderr)
            self.assertEqual(self.on_github(), before)
            self.assertEqual(self.releases(), [])
            self.assertEqual(self.run_git('tag', '-l'), '')
        self.write('README', 'changed')
        self.assertIn('not clean', self.start().stderr)
        self.commit('another')
        self.assertIn('exactly one commit', self.start().stderr)
        self.assertEqual(self.on_github(), before)

    def test_an_unverified_signature_stops_before_the_draft_and_the_candidate(self):
        # GitHub can only judge a commit it has: the release branch is there.
        result = self.start(VERIFIED='false')
        self.assertEqual(result.returncode, 1)
        self.assertIn('signature of the release commit', result.stderr)
        self.assertEqual(self.releases(), [])
        self.assertFalse([ref for ref in self.on_github() if ref.startswith('refs/tags/')])

    def test_a_draft_of_someone_else_stops_before_the_tag(self):
        (self.state / 'releases.json').write_text(
            json.dumps([{'tag_name': TAG, 'draft': True, 'author': {'login': 'other'}}])
        )
        result = self.start()
        self.assertIn('unexpected Release', result.stderr)
        self.assertNotIn(f'refs/tags/candidate/{TAG}', self.on_github())
        self.assertNotIn(f'refs/tags/{TAG}', self.on_github())


if __name__ == '__main__':
    unittest.main()
