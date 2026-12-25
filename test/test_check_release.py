"""tools/check-release.py: release commit subject, owner identity and publisher."""

import importlib.util
import os
import re
import subprocess
import tempfile
import unittest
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

    def test_a_complete_english_version_may_follow_the_chinese_notes(self):
        self.assertEqual(check_release.notes_problems(TAG, NOTES + self.ENGLISH), [])
        title, body = check_release.notes_title_body(NOTES + self.ENGLISH)
        release = {
            'tag_name': TAG,
            'name': title,
            'body': body.replace('\n', '\r\n'),
            'author': {'login': OWNER},
        }
        self.assertEqual(check_release.release_problems(TAG, release, NOTES + self.ENGLISH), [])

    def test_the_english_version_replaces_nothing(self):
        # English before it, parts missing in either language, or more after it.
        prose = 'Normal upgrades work as before; no action is needed.'
        for text in (
            NOTES.replace('无需操作。', prose) + self.ENGLISH,
            NOTES.replace('## 迁移\n', '') + self.ENGLISH,
            NOTES + self.ENGLISH.replace('### Migration\n', ''),
            NOTES + self.ENGLISH + '\n## 其他\n',
            NOTES + self.ENGLISH.replace('## English', '## English notes'),
            NOTES.splitlines()[0] + '\n' + self.ENGLISH,
        ):
            self.assertTrue(check_release.notes_problems(TAG, text), text)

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


class Workflow(unittest.TestCase):
    def test_the_tag_workflow_publishes_only_what_it_verified(self):
        """Verification has a read-only token; publishing needs its success (AGENTS.md)."""
        text = (ROOT / '.github' / 'workflows' / 'release.yml').read_text()
        head, publish = text.split('\n  publish:\n')
        self.assertNotIn('write', head.split('\njobs:\n')[1])
        self.assertIn('--require-checks', head)
        self.assertIn('--require-private', head)
        self.assertIn('\n    needs: verify\n', publish)
        self.assertIn('VERIFIED_TAG: ${{ needs.verify.outputs.tag-object }}', publish)
        self.assertEqual(re.findall(r'(\S+): write', publish), ['contents'])
        for word in ('if:', 'continue-on-error', 'gh release create', 'secrets.'):
            self.assertNotIn(word, publish)
        # The repository's own token only: no key and no account of the owner.
        self.assertEqual(set(re.findall(r'secrets\.(\w+)', text)), {'PRIVACY_SCAN_KEY'})

    def test_a_release_needs_no_machine_after_the_tag(self):
        start = (ROOT / 'tools' / 'start-release.sh').read_text()
        for word in ('gh run watch', 'publish-release', 'draft=false', '--force', '--no-verify'):
            self.assertNotIn(word, start)
        self.assertLess(start.index('gh release create'), start.index('push "refs/tags/$TAG"'))
        self.assertIn('--draft', start)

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
