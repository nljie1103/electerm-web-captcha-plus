"""Every fixed installer message has a Chinese wording, and one language is shown at a time."""

import ast
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

from manager import lang, messages  # noqa: E402

CJK = re.compile(r'[\u3400-\u9fff]')
# Not shown to an administrator of the menu: the root helper and the agent
# print fixed codes and journal lines, signature.py runs on its own.
SKIPPED = {'proxy-root.py', 'docker_agent.py', 'update-agent.py', 'signature.py'}
# Internal consistency checks: they mean a bug or tampering, not a situation
# an administrator resolves, and stay in English for a report.
INTERNAL = re.compile(
    r'^(Invalid (host|private host|request|repair grant|repair journal|repair action|repair authorization'
    r'|proxy trust|published|listener|helper path|private proxy|host listener|project)'
    r'|Unexpected (docker|helper|nginx\.service|Nginx)|Registration already|Stale check|The Compose edit did'
    r'|Incomplete|Missing active|Relative|Nginx (did not load|includes nest|runs with a relative|file|path|loaded'
    r'|configuration too large)|Unsupported (Nginx file|include|module|Lua|BASE_PATH)|Ambiguous|Unreadable Nginx'
    r'|No root Nginx|More than one Nginx master|Plan mismatch|cannot identify)'
)
# Prefixes in front of another message, and output for scripts.
PREFIXES = re.compile(
    r'^(\+ |\{\}|Quick setup|Online update: \{\}|Web proxy repair: |Host agent: \{\}|Use explicit|Result file|Backup:|Standalone container|Host lang)'
)


def text_of(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text_of(node.left), text_of(node.right)
        return (left if left is not None else '{}') + (right if right is not None else '{}')
    return None


def fixed_messages():
    """{message: file} of every string given to require, InstallError or say."""
    out = {}
    for path in sorted((ROOT / 'scripts').rglob('*.py')):
        if path.name in SKIPPED:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding='utf8'))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, 'attr', getattr(node.func, 'id', ''))
            index = {'require': 1, 'InstallError': 0, 'ConfigError': 0, 'say': 0}.get(name)
            if index is None or len(node.args) <= index:
                continue
            text = text_of(node.args[index])
            if text and text.strip('{} .') and not CJK.search(text):
                out[text] = path.name
    return out


def joined(node):
    """A string expression with {} for every value; '' when it is none."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else '{}'
    if isinstance(node, ast.JoinedStr):
        return ''.join(joined(value) for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return joined(node.left) + joined(node.right)
    # The command's own name is a constant, not a detail.
    name = getattr(node, 'attr', None) or getattr(getattr(node, 'value', None), 'id', None)
    return 'electerm-captcha' if name == 'NAME' else '{}'


class Wording(unittest.TestCase):
    def test_every_message_has_a_chinese_wording(self):
        missing = []
        for text, name in fixed_messages().items():
            if INTERNAL.match(text) or PREFIXES.match(text):
                continue
            sample = text.replace('{}', 'x1')
            if messages.text(sample, 'zh') == sample:
                missing.append(f'{name}: {text}')
        self.assertEqual(missing, [])

    def test_values_survive_the_translation(self):
        self.assertEqual(
            messages.text('no HTTPS Nginx site proxies location / to 127.0.0.1:5577', 'zh'),
            '没有找到把 location / 转发到 127.0.0.1:5577 的 HTTPS Nginx 站点',
        )
        # A message inside another one is translated too.
        text = messages.text(
            'nginx.service is not running, and no other Nginx is running on this host', 'zh'
        )
        self.assertFalse(re.search(r'running', text))
        self.assertEqual(messages.text('some external error', 'zh'), 'some external error')
        self.assertEqual(messages.text('Install first.', 'en'), 'Install first.')

    def test_placeholders_match(self):
        for en, zh in messages.ZH.items():
            self.assertEqual(en.count('{}'), zh.count('{}'), en)
            self.assertTrue(CJK.search(zh) or en == zh.replace('：', ': '), en)

    def test_job_codes_come_from_the_console(self):
        self.assertIn('授权', messages.code('repair-not-authorized', 'zh'))
        self.assertIn('not authorized', messages.code('repair-not-authorized', 'en'))
        self.assertEqual(messages.code('unknown-code', 'zh'), 'unknown-code')


class Pairs(unittest.TestCase):
    """Texts written as "中文 / English" must split, or both languages are shown."""

    def test_bilingual_literals_split_into_exactly_two(self):
        bad = []
        for path in sorted((ROOT / 'scripts').rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf8'))
            docs = {
                id(node.body[0].value)
                for node in ast.walk(tree)
                if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef))
                and node.body
                and isinstance(node.body[0], ast.Expr)
            }
            inner = {
                id(child)
                for node in ast.walk(tree)
                if isinstance(node, (ast.BinOp, ast.JoinedStr))
                for child in ast.walk(node)
                if child is not node
            }
            for node in ast.walk(tree):
                if id(node) in docs or id(node) in inner:
                    continue
                text = text_of(node) if isinstance(node, (ast.Constant, ast.JoinedStr)) else None
                if text and ' / ' in text and CJK.search(text) and len(text.split(' / ')) != 2:
                    if '\n' in text:
                        continue
                    bad.append(f'{path.name}:{node.lineno}: {text[:90]}')
        self.assertEqual(bad, [])

    def test_each_half_is_complete_and_in_one_language(self):
        # "中文 / English {path}" loses the path in Chinese, and "中文 / Label: words"
        # shows the English words after the Chinese label.
        bad = []
        for path in sorted((ROOT / 'scripts').rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf8'))
            inner = set()
            for node in ast.walk(tree):
                if id(node) in inner or not isinstance(
                    node, (ast.BinOp, ast.JoinedStr, ast.Constant)
                ):
                    continue
                inner.update(id(child) for child in ast.walk(node))
                text = joined(node)
                zh, en = lang.pick(text, 'zh'), lang.pick(text, 'en')
                if path.name == 'lang.py' or '\n' in text or zh == text:
                    continue
                if (
                    zh.count('{}') != en.count('{}')
                    or CJK.search(en)
                    or re.search(
                        r'[A-Za-z]{2,} [a-z]{2,} [a-z]{2,}', zh.replace('docker compose up', '')
                    )
                ):
                    bad.append(f'{path.name}:{node.lineno}: {text[:90]}')
        self.assertEqual(bad, [])

    def test_details_after_the_label_and_menu_numbers_stay(self):
        self.assertEqual(lang.pick('管理命令 / Command: /x y', 'zh'), '管理命令: /x y')
        self.assertEqual(lang.pick('修复器 / helper on 127.0.0.1:5577', 'zh'), '修复器')
        self.assertEqual(lang.pick('  1. 已有 / Existing', 'en'), '  1. Existing')
        self.assertEqual(lang.pick('  1. 已有 / Existing', 'zh'), '  1. 已有')
        self.assertEqual(lang.pick('  - 移除 / removed', 'en'), '  - removed')


if __name__ == '__main__':
    unittest.main()
