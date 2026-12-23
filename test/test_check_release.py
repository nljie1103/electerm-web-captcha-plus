"""tools/check-release.py: release commit subject, owner identity and publisher."""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('check_release', ROOT / 'tools' / 'check-release.py')
check_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_release)

TAG = 'v1.2.3'
OWNER = check_release.OWNER_LOGIN


class Subject(unittest.TestCase):
    def ok(self, message):
        self.assertEqual(check_release.subject_problems(TAG, message), [], message)

    def bad(self, message):
        self.assertTrue(check_release.subject_problems(TAG, message), message)

    def test_accepted(self):
        self.ok('v1.2.3 天爱运行时权限异常与部署迁移')
        self.ok('v1.2.3 统一限流与资源保护\n')
        self.ok('v1.2.3 统一限流与资源保护\n\n完整说明见 .github/releases/v1.2.3.md。\n')

    def test_rejected(self):
        self.bad('更新 统一限流与资源保护 v1.2.3')  # the version at the end
        self.bad('修复 统一限流 v1.2.3')
        self.bad('v1.2.3 修复 统一限流')  # a prefix word after the version
        self.bad('v1.2.4 统一限流')  # another version
        self.bad('v1.2.3 统一限流 ')  # trailing space
        self.bad('v1.2.3')  # no summary
        self.bad('v1.2.3 fix things')  # no Chinese summary
        self.bad('v1.2.3x 统一限流')

    def test_no_ai_trailers(self):
        self.bad('v1.2.3 统一限流\n\nCo-Authored-By: Someone <a@example.com>\n')
        self.bad('v1.2.3 统一限流\n\nco-authored-by: Someone <a@example.com>\n')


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
        value.update(kw)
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
    def test_tag_workflow_cannot_publish(self):
        """The tag workflow validates only; the owner publishes (AGENTS.md)."""
        text = (ROOT / '.github' / 'workflows' / 'release.yml').read_text()
        self.assertNotIn('gh release create', text)
        self.assertNotIn('contents: write', text)
        self.assertIn('--require-checks', text)
        self.assertIn('--require-private', text)


if __name__ == '__main__':
    unittest.main()
