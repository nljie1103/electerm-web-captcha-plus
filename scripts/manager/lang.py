"""One language at a time in the installer's own messages.

Plans, prompts and results are written as "中文 / English". With
CAPTCHA_PLUS_LANG=zh or en (set by the interactive menu, or by the
administrator) only that half is shown; without it both are, as before.
"""

import os
import re

CJK = re.compile(r'[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]')
_SPLIT = re.compile(r' / ')


def current():
    value = os.environ.get('CAPTCHA_PLUS_LANG', '')
    return value if value in ('zh', 'en') else None


def t(zh, en, lang=None):
    lang = lang or current()
    return zh if lang == 'zh' else en if lang == 'en' else zh + ' / ' + en


def pick(text, lang=None):
    """The chosen half of each "中文 / English" segment of a line; other text unchanged."""
    lang = lang or current()
    if not lang:
        return text
    return '\n'.join(_line(line, lang) for line in text.split('\n'))


def _line(line, lang):
    parts = _SPLIT.split(line)
    if len(parts) != 2:
        return line
    left, right = parts
    head = re.match(r'^(\s*(?:-\s+|\d+\.\s+)?)', left).group(1)
    body = left[len(head) :]
    cjk_left, cjk_right = bool(CJK.search(body)), bool(CJK.search(right))
    if cjk_left == cjk_right:
        return line
    zh, en = (body, right) if cjk_left else (right, body)
    if lang == 'en':
        return head + en
    # Details after the English label ("Execution plan: docker install"), not
    # the colon of a URL or a port.
    details = re.search(r':(?=\s|$)', en)
    if details and ':' not in zh and '：' not in zh:
        zh += en[details.start() :]
    return head + zh
