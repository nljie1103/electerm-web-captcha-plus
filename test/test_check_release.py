"""tools/check-release.py: release commit subject, owner identity and publisher."""

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('check_release', ROOT / 'tools' / 'check-release.py')
check_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_release)

TAG = 'v1.2.3'
OWNER = check_release.OWNER_LOGIN


POINTER = '\n\n完整说明见 .github/releases/v1.2.3.md。\n'


class Subject(unittest.TestCase):
    """`vX.Y.Z 中文变更摘要` and a short Chinese body (AGENTS.md)."""

    def ok(self, message):
        self.assertEqual(check_release.subject_problems(TAG, message), [], message)

    def bad(self, message):
        self.assertTrue(check_release.subject_problems(TAG, message), message)

    def test_accepted(self):
        self.ok('v1.2.3 天爱环境评估与运行时安全加固' + POINTER)
        self.ok('v1.2.3 修复天爱不支持位置的设置保存' + POINTER)
        self.ok('v1.2.3 Docker Compose 部署的多域名修复' + POINTER)
        # The owner's examples: 更新 or 修复 may open the Chinese summary.
        self.ok('v1.2.3 更新仓库结构与代码清理' + POINTER)
        self.ok('v1.2.3 修复安全漏洞与逻辑缺陷' + POINTER)
        self.ok('v1.2.3 更新性能优化与质量治理' + POINTER)
        self.ok(
            'v1.2.3 天爱与 `npm run setup`' + POINTER + '\n- `PLUS_DEPLOYMENT_DIR` 的判定更严格。\n'
        )

    def test_version_first_without_prefix(self):
        self.bad('更新 统一限流与资源保护 v1.2.3' + POINTER)  # version at the end
        self.bad('修复 统一限流 v1.2.3' + POINTER)
        self.bad('Release v1.2.3 统一限流' + POINTER)
        self.bad('v1.2.3 Fix 统一限流' + POINTER)  # an English prefix word
        self.bad('v1.2.3 更新统一限流 v1.2.3' + POINTER)  # the version again at the end
        self.bad('v1.2.3 修复 统一限流 1.2.3' + POINTER)
        self.bad('v1.2.4 统一限流' + POINTER)  # another version
        self.bad('v1.2.3' + POINTER)  # no summary
        self.bad('v1.2.3  统一限流' + POINTER)
        self.bad('v1.2.3 统一限流 ' + POINTER)

    def test_chinese_title(self):
        self.bad('v1.2.3 Fix things' + POINTER)
        self.bad('v1.2.3 Tianai environment support and runtime hardening' + POINTER)
        self.bad('v1.2.3 天爱 fix the bug' + POINTER)

    def test_body(self):
        self.bad('v1.2.3 统一限流')  # no body
        self.bad('v1.2.3 统一限流\n\n其他说明。\n')  # no pointer to the notes
        self.bad('v1.2.3 统一限流' + POINTER.replace('v1.2.3.md', 'v1.2.2.md'))
        self.bad(
            'v1.2.3 统一限流' + POINTER + '\n- Tianai support follows an assessment of the path\n'
        )
        self.bad('v1.2.3 统一限流' + POINTER + ''.join(f'- 第 {n} 项。\n' for n in range(10)))

    def test_historical_exceptions_only_as_published(self):
        for tag, subject in check_release.HISTORICAL_SUBJECTS.items():
            self.assertEqual(check_release.subject_problems(tag, subject + '\n\n- body\n'), [])
        self.bad('更新 天爱环境评估、运行时完整性校验与宿主代理加固 v1.2.3' + POINTER)

    def test_no_ai_trailers(self):
        self.bad('v1.2.3 统一限流' + POINTER + '\nCo-Authored-By: Someone <a@example.com>\n')
        self.bad('v1.2.3 统一限流' + POINTER + '\nco-authored-by: Someone <a@example.com>\n')


NOTES = """# v1.2.3 · 统一限流与资源保护

## 新增与修复

- 登录接口按 IP 限流（`PLUS_RATE_LIMIT`），Electerm Web 与 CAPTCHA Plus 均适用。

## 迁移

- 无需操作。

## 验收与限制

- Python 测试 337 项，在 Docker Compose 部署上验证；命令示例：

```
npm run setup
```
"""


class Notes(unittest.TestCase):
    def test_chinese_notes_pass(self):
        self.assertEqual(check_release.notes_problems(TAG, NOTES), [])

    def test_english_prose_is_rejected(self):
        english = NOTES.replace(
            '无需操作。', 'Normal upgrades work as before; no action is needed.'
        )
        self.assertTrue(check_release.notes_problems(TAG, english))

    def test_translated_headings_alone_are_not_enough(self):
        self.assertTrue(
            check_release.notes_problems(TAG, NOTES.replace('## 迁移', '## 迁移 (Migration)'))
        )
        self.assertTrue(
            check_release.notes_problems(TAG, NOTES.replace('统一限流与资源保护', 'Rate limiting'))
        )
        self.assertTrue(check_release.notes_problems(TAG, NOTES.replace('## 迁移\n', '')))

    def test_identifiers_and_names_are_not_prose(self):
        for text in (
            '使用 `TIANAI_ALLOW_SYSTEM_JAVA=1` 与 GitHub Actions 运行器。',
            'Electerm Web CAPTCHA Plus 在 Docker Compose 下运行，见 [文档](https://example.com/a/b/c)。',
            '状态为 `protected_environment` 或 unknown，Temurin 21 JRE（x64 与 aarch64）。',
        ):
            self.assertEqual(check_release.english_prose(text), [], text)

    ENGLISH = (
        '\n## English\n\n### Changes and fixes\n\n- One shared rate limiter for every client.\n\n'
        '### Migration\n\nNormal upgrades work as before.\n\n### Verification and limits\n\n- Tested in CI.\n'
    )

    def published(self, notes):
        title, body = check_release.notes_title_body(notes)
        return {
            'tag_name': TAG,
            'name': title,
            'body': body.replace('\n', '\r\n'),
            'author': {'login': OWNER},
        }

    def test_no_english_version_in_the_notes_or_the_release(self):
        self.assertEqual(check_release.release_problems(TAG, self.published(NOTES), NOTES), [])
        for english in (
            self.ENGLISH,
            self.ENGLISH.replace('## English', '## 英文版'),
            self.ENGLISH.replace('## English', '---'),
            '\n## English\n',
            '\n## Summary\n\n- 摘要。\n',
            '\nNormal upgrades work as before.\n',
        ):
            text = NOTES + english
            self.assertTrue(check_release.notes_problems(TAG, text), english)
            self.assertTrue(
                check_release.release_problems(TAG, self.published(text), text), english
            )

    def test_the_notes_of_the_current_version_are_checked_in_every_run(self):
        with patch.object(check_release, 'notes_problems', return_value=['english']) as notes:
            version, errors = check_release.version_problems()
        self.assertTrue((ROOT / '.github/releases' / f'v{version}.md').is_file() == notes.called)
        self.assertEqual('english' in errors, notes.called)

    def test_every_notes_file_and_the_template_are_chinese_only(self):
        self.assertEqual(check_release.all_notes_problems(), [])
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('TEMPLATE.md', 'v0.8.0.md'):
                Path(tmp, name).write_text((check_release.NOTES / name).read_text())
            Path(tmp, 'v1.2.3.md').write_text(NOTES + self.ENGLISH)
            with patch.object(check_release, 'NOTES', Path(tmp)):
                self.assertTrue(check_release.all_notes_problems())

    def test_every_published_release_is_checked(self):
        good = self.published(NOTES)
        old = {'tag_name': 'v0.5.7', 'name': 'v0.5.7 — 一键安装与部署向导', 'body': '一键安装。'}
        quoted = {
            'tag_name': 'v0.8.0',
            'name': 'v0.8.0 · 支持宝塔',
            'body': '报错“nginx.service has no main process”。',
        }
        self.assertEqual(check_release.published_language_problems([good, old, quoted]), [])
        for bad in (
            {**good, 'body': good['body'] + self.ENGLISH},
            {**good, 'name': TAG + ' · Rate limiting'},
            {**good, 'body': 'Rate limiting.'},
            {**quoted, 'tag_name': TAG, 'name': TAG + ' · 支持宝塔'},
        ):
            self.assertTrue(check_release.published_language_problems([good, bad]), bad)
        # Whoever edits one by hand is told by GitHub itself.
        workflow = (ROOT / '.github/workflows/branches.yml').read_text()
        self.assertIn('types: [published, edited]', workflow)
        self.assertIn('check-release.py --releases', workflow)

    def test_nothing_generates_notes_but_the_notes_file(self):
        for name in (
            '.github/workflows/release.yml',
            'tools/start-release.sh',
            'tools/publish-release.py',
        ):
            text = (ROOT / name).read_text()
            for word in (
                '--generate-notes',
                'generate_release_notes',
                '--notes ',
                'generate-notes',
            ):
                self.assertNotIn(word, text, name)

    def test_the_published_v0_11_0_english_notes_would_be_rejected(self):
        text = (
            '# v0.11.0 · Tianai environment support, runtime integrity and host agent hardening\n\n'
            '## 新增与修复 (Changes and fixes)\n\n- Normal upgrades work as before.\n'
        )
        self.assertTrue(check_release.notes_problems('v0.11.0', text))


class History(unittest.TestCase):
    """Exactly one commit on main per version."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.git('init', '-q', '-b', 'main')
        self.commit('v1.2.2 上一版本')
        self.git('tag', 'v1.2.2')
        p = patch.object(check_release, 'ROOT', self.dir)
        p.start()
        self.addCleanup(p.stop)

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        env.update(GIT_AUTHOR_NAME='Test', GIT_COMMITTER_NAME='Test')
        env.update(GIT_AUTHOR_EMAIL='test@example.com', GIT_COMMITTER_EMAIL='test@example.com')
        subprocess.run(
            ['git', '-C', str(self.dir), *args], check=True, capture_output=True, env=env
        )

    def commit(self, subject):
        self.git('commit', '-q', '--allow-empty', '-m', subject)

    def test_one_commit(self):
        self.commit('v1.2.3 统一限流')
        self.git('tag', 'v1.2.3')
        self.assertEqual(check_release.history_problems('v1.2.3'), [])

    def test_more_than_one_commit(self):
        self.commit('临时提交')
        self.commit('v1.2.3 统一限流')
        self.git('tag', 'v1.2.3')
        self.assertTrue(check_release.history_problems('v1.2.3'))

    def test_another_commit_names_the_version(self):
        self.commit('v1.2.3 统一限流')
        self.git('tag', 'v1.2.3')
        self.commit('v1.2.3 统一限流（重复）')
        self.git('update-ref', 'refs/remotes/origin/main', 'HEAD')
        self.assertTrue(check_release.history_problems('v1.2.3'))


class ReleaseText(unittest.TestCase):
    def release(self, **kw):
        title, body = check_release.notes_title_body(NOTES)
        value = {'tag_name': TAG, 'draft': False, 'prerelease': False, 'author': {'login': OWNER}}
        value.update({'name': title, 'body': body, **kw})
        return value

    def test_matches_the_notes(self):
        self.assertEqual(check_release.release_problems(TAG, self.release(), NOTES), [])

    def test_english_title_or_description(self):
        self.assertTrue(
            check_release.release_problems(
                TAG, self.release(name='v1.2.3 · Rate limiting and resource protection'), NOTES
            )
        )
        english = 'Normal upgrades work as before and nothing needs to change.'
        self.assertTrue(check_release.release_problems(TAG, self.release(body=english)))
        self.assertTrue(
            check_release.release_problems(TAG, self.release(body='已修改的说明。'), NOTES)
        )


class Branches(unittest.TestCase):
    def test_only_main_after_a_release(self):
        self.assertEqual(check_release.branch_problems(['main'], 'v1.2.3'), [])
        self.assertEqual(
            check_release.branch_problems(['main', 'dev/v1.2.4', 'release/v1.2.4'], 'v1.2.3'), []
        )

    def test_left_behind(self):
        for name in (
            'dev/v1.2.3',
            'release/v1.2.3',
            'dev/v1.2.0',
            'release/v1.2.3-r2',
            'experiment',
            'keep/release/v1.2.3',
        ):
            self.assertTrue(check_release.branch_problems(['main', name], 'v1.2.3'), name)
        self.assertTrue(check_release.branch_problems(['dev/v1.2.4'], 'v1.2.3'))


def commit(verified=True, reason='valid', author=OWNER, committer=OWNER):
    return {
        'commit': {'verification': {'verified': verified, 'reason': reason}},
        'author': {'login': author} if author else None,
        'committer': {'login': committer} if committer else None,
    }


class Identity(unittest.TestCase):
    def test_verified_owner_commit(self):
        self.assertEqual(check_release.identity_problems(commit()), [])

    def test_unsigned_or_unverified(self):
        self.assertTrue(check_release.identity_problems(commit(False, 'unsigned')))
        self.assertTrue(check_release.identity_problems(commit(False, 'unknown_key')))
        missing = {'commit': {}, 'author': {'login': OWNER}, 'committer': {'login': OWNER}}
        self.assertTrue(check_release.identity_problems(missing))

    def test_other_accounts(self):
        self.assertTrue(check_release.identity_problems(commit(author='someone-else')))
        self.assertTrue(check_release.identity_problems(commit(committer='web-flow')))
        self.assertTrue(check_release.identity_problems(commit(author=None)))


class Published(unittest.TestCase):
    def release(self, **kw):
        value = {'tag_name': TAG, 'draft': False, 'prerelease': False, 'author': {'login': OWNER}}
        value.update({'name': 'v1.2.3 · 统一限流', 'body': '- 登录限流。', **kw})
        return value

    def test_owner_release(self):
        self.assertEqual(check_release.release_problems(TAG, self.release()), [])

    def test_bot_or_unstable(self):
        bot = {'login': 'github-actions[bot]'}
        self.assertTrue(check_release.release_problems(TAG, self.release(author=bot)))
        self.assertTrue(check_release.release_problems(TAG, self.release(draft=True)))
        self.assertTrue(check_release.release_problems(TAG, self.release(prerelease=True)))
        self.assertTrue(check_release.release_problems(TAG, self.release(tag_name='v1.2.2')))


class Waiting(unittest.TestCase):
    """The workflow, not a session, waits for the required checks."""

    def waited(self, *answers):
        clock = iter(range(0, 10000, 40))
        with patch.object(
            check_release, 'check_problems', side_effect=list(answers)
        ) as asked, patch.object(
            check_release.time, 'monotonic', side_effect=lambda: next(clock)
        ), patch.object(check_release.time, 'sleep'), contextlib.redirect_stdout(io.StringIO()):
            check_release.wait_for_checks('sha', 300)
        return asked.call_count

    def test_until_every_check_is_there_and_finished(self):
        missing = ['required check missing: CI']
        running = ['required check not successful: CI (in_progress/None)']
        other = ['release commit author account is None']
        self.assertEqual(self.waited(missing, running, []), 3)
        self.assertEqual(self.waited(running, other), 2)

    def test_a_failure_ends_it_and_a_lost_answer_does_not(self):
        failed = 'required check not successful: CI (completed/failure)'
        running = 'required check not successful: Browser (queued/None)'
        self.assertEqual(self.waited([failed, running]), 1)
        self.assertEqual(self.waited(urllib.error.URLError('reset'), []), 2)

    def test_it_ends_without_the_checks_too(self):
        self.assertLess(self.waited(*[['required check missing: CI']] * 20), 10)

    def test_main_may_be_at_the_parent_only_for_a_candidate(self):
        def answer(request, timeout):
            path = request.full_url.split('/repos/x/y/')[1]
            if path == 'branches/main':
                body = {'commit': {'sha': 'parent'}}
            elif path == 'rules/branches/main':
                body = []
            else:
                body = {'check_runs': []} if 'check-runs' in path else commit()
            return io.BytesIO(json.dumps(body).encode())

        with patch.dict(os.environ, {'GH_TOKEN': 'x', 'GITHUB_REPOSITORY': 'x/y'}), patch.object(
            check_release.urllib.request, 'urlopen', side_effect=answer
        ):
            behind = [e for e in check_release.check_problems('sha') if e.startswith('main points')]
            self.assertEqual(len(behind), 1)
            allowed = check_release.check_problems('sha', ['sha', 'parent'])
            self.assertFalse([e for e in allowed if e.startswith('main points')])
            self.assertTrue(check_release.check_problems('sha', ['sha', 'other']))


class Workflow(unittest.TestCase):
    def test_the_tag_workflow_publishes_only_what_it_verified(self):
        """Verification has a read-only token; publishing needs its success (AGENTS.md)."""
        text = (ROOT / '.github' / 'workflows' / 'release.yml').read_text()
        head, publish = text.split('\n  publish:\n')
        self.assertNotIn('write', head.split('\njobs:\n')[1])
        self.assertIn('--require-checks --candidate --wait', head)
        self.assertIn("tags: ['candidate/v[0-9]+.[0-9]+.[0-9]+']", head)
        self.assertIn('--require-private', head)
        self.assertIn('\n    needs: verify\n', publish)
        self.assertIn('VERIFIED_TAG: ${{ needs.verify.outputs.tag-object }}', publish)
        self.assertEqual(re.findall(r'(\S+): write', publish), ['contents'])
        for word in ('if:', 'continue-on-error', 'gh release create', 'secrets.'):
            self.assertNotIn(word, publish)
        # The repository's own token only: no key and no account of the owner.
        self.assertEqual(set(re.findall(r'secrets\.(\w+)', text)), {'PRIVACY_SCAN_KEY'})

    def test_a_release_needs_no_machine_and_no_session_after_the_candidate(self):
        start = (ROOT / 'tools' / 'start-release.sh').read_text()
        for word in ('gh run watch', 'publish-release', 'draft=false', '--force', '--no-verify'):
            self.assertNotIn(word, start)
        # It neither waits for the checks nor touches what they protect.
        for word in (
            'check-runs',
            '--require-checks',
            'refs/heads/main',
            '"refs/tags/$TAG" "refs/tags/$TAG"',
        ):
            self.assertNotIn(word, start)
        self.assertLess(
            start.index('gh release create'), start.index('push "refs/tags/$TAG" "$CANDIDATE"')
        )
        self.assertIn('--draft', start)

    def test_main_and_the_tag_move_only_after_everything_was_verified(self):
        publish = (
            (ROOT / '.github' / 'workflows' / 'release.yml').read_text().split('\n  publish:\n')[1]
        )
        steps = ['"$VERIFIED_TAG" ]', 'tools/promote-release.sh', 'tools/publish-release.py']
        self.assertEqual(sorted(steps, key=publish.index), steps)
        promote = (ROOT / 'tools' / 'promote-release.sh').read_text()
        for word in ('force=true', 'git push', 'DELETE', 'git tag', 'git commit'):
            self.assertNotIn(word, promote)
        self.assertLess(promote.index('refs/heads/main'), promote.index('sha="$OBJECT"'))

    def test_every_way_to_publish_is_followed_by_the_audit(self):
        """GitHub starts no workflow for what a workflow does with its own
        token, so the release workflow audits what it published itself."""
        workflows = ROOT / '.github' / 'workflows'
        audit = 'run: python3 tools/check-release.py --releases\n'
        publish = (workflows / 'release.yml').read_text().split('\n  publish:\n')[1]
        self.assertEqual(publish.count(audit), 1)
        self.assertLess(publish.index('tools/publish-release.py "$TAG"'), publish.index(audit))
        self.assertIn('GH_TOKEN: ${{ github.token }}', publish[publish.index(audit) :])
        # By hand, edited later, or by any other way: event and schedule.
        branches = (workflows / 'branches.yml').read_text()
        self.assertIn(audit, branches)
        self.assertRegex(
            branches, r'(?m)^  release:\n    types: \[published, edited\]\n  schedule:'
        )
        # Before anything is public: the notes, on every CI run and on the tag.
        self.assertIn('check-release.py', (workflows / 'ci.yml').read_text())
        self.assertIn('check-release.py --tag "$TAG"', (workflows / 'release.yml').read_text())

    def test_branches_are_checked_after_every_deletion(self):
        text = (ROOT / '.github' / 'workflows' / 'branches.yml').read_text()
        self.assertIn('delete:', text)
        self.assertIn('schedule:', text)
        self.assertIn('check-release.py --branches', text)
        self.assertIn('contents: read', text)
        self.assertNotIn('write', text)

    def test_publication_cleans_up_only_what_the_tag_contains(self):
        workflow = (ROOT / '.github' / 'workflows' / 'release.yml').read_text()
        self.assertLess(
            workflow.index('tools/publish-release.py "$TAG"'),
            workflow.index('tools/clean-release-branches.sh "$TAG"'),
        )
        clean = (ROOT / 'tools' / 'clean-release-branches.sh').read_text()
        self.assertIn('^{tree}', clean)
        self.assertIn('check-release.py --branches', clean)
        self.assertNotIn('--force', clean)
        self.assertNotIn('refs/tags/$TAG --delete', clean)


if __name__ == '__main__':
    unittest.main()
