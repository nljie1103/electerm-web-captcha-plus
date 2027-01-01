"""The result of an installer run, judged from what each part of it achieved.

Code records every planned operation and its outcome, the stage the run is
in, and, after a failure, what an inspection of the deployment found.
render() turns that into the one result an administrator reads:

  success   everything that was asked for is in place
  partial   CAPTCHA Plus is in place, something else asked for is not
  refused   what was asked for is not possible here; nothing was changed
  failed    the operation did not complete (stage, reason, rollback, state)
  cancelled the administrator declined the plan; nothing was changed

The interactive menu names a file in CAPTCHA_PLUS_RESULT; the same result
is written there as JSON, so the menu never infers success from the exit
status alone.
"""

import json
import os

from . import lang, messages, progress

LABELS = {
    'done': '完成 / Done',
    'kept': '保留 / Kept',
    'skipped': '未执行 / Not done',
    # Asked for, and not possible in this deployment.
    'refused': '无法执行 / Not possible',
    # Looked at, and neither good nor bad could be seen.
    'unknown': '无法确认 / Not known',
    'failed': '失败 / Failed',
}
STATUS = {
    'success': '[成功] 所有请求的操作均已完成 / [Success] All requested operations completed',
    'partial': '[部分成功] 有请求的操作没有完成 / [Partial Success] Some requested operations did not complete',
    'refused': '[未执行] 当前部署无法执行所请求的操作，未做任何更改 / '
    '[Not Performed] The requested operation is not possible in this deployment; nothing was changed',
    'failed': '[失败] 操作没有完成 / [Failed] The operation did not complete',
    'cancelled': '[已取消] 未做任何更改 / [Cancelled] Nothing was changed',
}
STAGES = {
    'requirements': '条件检查 / Requirement checks',
    'authorization': '宿主授权 / Host authorization',
    'backup': '创建备份 / Creating the backup',
    'prepare': '下载、校验与构建新版本 / Downloading, verifying and building the release',
    'switch': '切换扩展并重启服务 / Switching the extension and restarting the service',
    'verify': '服务启动验证 / Service startup verification',
    # The private Java runtime alone: no build of the extension, no restart.
    'runtime': '下载、校验并自检 Java 运行时 / Downloading, verifying and testing the Java runtime',
    'runtime-switch': '启用新的 Java 运行时，不重启服务 / Putting the new Java runtime in place, without a restart',
    'answers': '确认服务仍正常应答 / Checking that the service still answers',
    'nginx': 'Nginx 修改与端到端验证 / Nginx change and end-to-end verification',
    'restore': '恢复备份 / Restoring the backup',
    'remove': '移除 / Removal',
}
ROLLBACK = {
    'verified': '已验证：原部署已恢复 / Verified: the previous deployment is back',
    'failed': '失败：未能确认恢复，请检查宿主 / Failed: the previous state could not be confirmed; inspect the host',
    'not-applicable': '不适用：尚未修改部署 / Not applicable: the deployment had not been changed',
}
_entries = []
_closing = []
_facts = []
_state = {}


def reset():
    _entries.clear()
    _closing.clear()
    _facts.clear()
    _state.clear()


def finish(text, only=None):
    """A closing message shown after the results (already in one language);
    only: with this result and no other ('success'), so that nothing after the
    result says something else than the result."""
    _closing.append((text, only))


def record(outcome, text, reason=''):
    _entries.append((outcome, text, reason))


def fact(label, value):
    """A detected fact about the finished deployment ("label: value")."""
    if value not in (None, ''):
        _facts.append((label, str(value)))


def failed():
    return any(outcome in ('failed', 'refused', 'unknown') for outcome, _, _ in _entries)


def recorded():
    return bool(_entries)


def stage(name):
    """What the run is doing now; named if it fails."""
    assert name in STAGES
    _state['stage'] = name
    progress.stage(name, STAGES[name])


def touched():
    """The deployment itself is being changed from here on."""
    _state['touched'] = True


def was_touched():
    return bool(_state.get('touched'))


def cancel():
    _state['status'] = 'cancelled'


def refuse(reason):
    """What was asked for is not possible in this deployment; nothing was changed."""
    _state.update(status='refused', reason=reason)


def output(lines):
    """The last lines of the program whose failure ended the run."""
    _state['output'] = list(lines)


def fail(reason, rollback='not-applicable', version=None, service=None):
    """The run failed; rollback, version and service are what an inspection found."""
    _state.update(
        status='failed', reason=reason, rollback=rollback, version=version, service=service
    )


def status():
    return _state.get('status') or ('partial' if failed() else 'success')


def render():
    current = status()
    if not _entries and current in ('success', 'cancelled'):
        return ''
    out = ['', '== ' + lang.pick('结果 / Result') + ' ==', lang.pick(STATUS[current])]
    for outcome, text, reason in _entries:
        out.append(
            f'  [{lang.pick(LABELS[outcome])}] {lang.pick(text)}'
            + (f': {messages.text(reason)}' if reason else '')
        )
    if current == 'refused':
        out.append('  ' + messages.text(_state.get('reason')))
    if current == 'failed':
        colon = '：' if lang.current() == 'zh' else ': '
        for label, value in (
            ('失败阶段 / Failure stage', STAGES.get(_state.get('stage'))),
            ('原因 / Reason', _state.get('reason')),
            ('回滚状态 / Rollback status', ROLLBACK.get(_state.get('rollback'))),
            ('当前运行版本 / Current running version', _state.get('version')),
            ('当前服务状态 / Current service state', _state.get('service')),
        ):
            if value:
                out.append('  ' + lang.pick(label) + colon + messages.text(value))
        if _state.get('output'):
            out.append(
                '  ' + lang.pick('失败程序的最后输出 / Last output of the program that failed')
            )
            out.extend('    | ' + line for line in _state['output'])
    if _facts:
        out.append('')
        for label, value in _facts:
            colon = '：' if lang.current() == 'zh' else ': '
            out.append('  ' + lang.pick(label) + colon + lang.pick(value))
    for text, only in _closing:
        if only in (None, current):
            out.extend(['', text])
    return '\n'.join(out) + '\n'


def write(path):
    """The result for the menu: outcomes and texts only (nothing secret is recorded)."""
    data = {
        'version': 1,
        'status': status(),
        'entries': [
            {'outcome': o, 'text': lang.pick(t), 'reason': messages.text(r)} for o, t, r in _entries
        ],
        **{k: _state.get(k) for k in ('stage', 'reason', 'rollback')},
    }
    with open(path, 'w', encoding='utf8', opener=lambda p, f: os.open(p, f, 0o600)) as out:
        json.dump(data, out, ensure_ascii=False)
