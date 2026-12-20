"""The final status of an installer run: every planned operation and its outcome."""

from . import lang

LABELS = {
    'done': '完成 / Done',
    'kept': '保留 / Kept',
    'skipped': '未执行 / Not done',
    'failed': '失败 / Failed',
}
_entries = []


def reset():
    _entries.clear()


def record(outcome, text, reason=''):
    _entries.append((outcome, text, reason))


def failed():
    return any(outcome == 'failed' for outcome, _, _ in _entries)


def render():
    if not _entries:
        return ''
    out = ['', '== ' + lang.pick('结果 / Result') + ' ==']
    for outcome, text, reason in _entries:
        out.append(
            f'  [{lang.pick(LABELS[outcome])}] {lang.pick(text)}'
            + (f': {reason}' if reason else '')
        )
    return '\n'.join(out) + '\n'
