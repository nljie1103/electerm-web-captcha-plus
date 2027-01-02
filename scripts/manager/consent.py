"""One execution plan and one confirmation for each installer run.

install.py first inspects the host without changing it (the administrator's
sudo may be used to read root-owned state; that is not consent to change
anything), collects every operation of the run into one Plan, shows it and
asks once. Code that performs a planned operation then calls approved()
with the facts it is about to act on: an operation outside the accepted
plan is not performed, and facts that differ from the plan stop the run,
because the host changed after the administrator read the plan. Nothing is
asked a second time.

Called outside a planned run (a module used on its own), approved() shows a
plan for that one operation and asks once; without a terminal it declines.
"""

import contextlib
import os
import termios

from . import common, lang, progress

SECTIONS = (
    ('detected', '检测结果 / Detected'),
    ('caution', '注意 / Caution'),
    ('preserve', '保留不变 / Kept as is'),
    ('reuse', '沿用已有授权 / Existing permissions reused'),
    ('install', '安装 / To install'),
    ('upgrade', '升级 / To upgrade'),
    ('grant', '新增授权 / New permissions'),
    ('migrate', '迁移 / Migrations'),
    ('remove', '移除 / To remove'),
    ('restart', '服务重启 / Service restarts'),
    ('safety', '备份、验证与恢复 / Backup, verification and recovery'),
    ('unavailable', '不可用 / Not available'),
)
CHANGES = ('install', 'upgrade', 'grant', 'migrate', 'remove', 'restart')
CANCELLED = '已取消，未做任何更改 / Cancelled; nothing was changed.'
PROMPT = (
    '执行以上全部操作？输入 y 确认，其他任意输入取消。\n'
    'Apply everything above? Type y to continue; anything else cancels. (y/N): '
)


class PlanChanged(common.InstallError):
    """The host no longer matches the accepted plan."""


class Plan:
    def __init__(self, title):
        self.title = title
        self.lines = {key: [] for key, _ in SECTIONS}
        self.items = {}
        # Whether the deployment is still the one the plan was made for
        # (overview.describe); asked again right after the confirmation.
        self.still = None

    def note(self, section, text):
        self.lines[section].append(text)

    def need(self, key, facts, section, *texts):
        """An operation that needs the administrator's consent, for exactly these facts."""
        self.items[key] = dict(facts)
        self.lines[section].extend(texts)

    def changes(self):
        return bool(self.items) or any(self.lines[key] for key in CHANGES)

    def render(self):
        out = ['', '== ' + lang.pick(self.title) + ' ==']
        for key, label in SECTIONS:
            if self.lines[key]:
                out.append(lang.pick(label) + ':')
                out.extend('  - ' + lang.pick(line) for line in self.lines[key])
        return '\n'.join(out) + '\n'


_accepted = None


def reset():
    global _accepted
    _accepted = None


def terminal():
    """(reader, writer) on the controlling terminal, or None without one.

    The caller closes both, normally with `with reader, writer:`.
    """
    try:
        reader = open('/dev/tty', encoding='utf8')  # noqa: SIM115 - closed by the caller
    except OSError:
        return None
    try:
        writer = open('/dev/tty', 'w', encoding='utf8')  # noqa: SIM115 - closed by the caller
    except OSError:
        reader.close()
        return None
    return reader, writer


def prompt(word=None):
    if word:
        # A removal: the word itself, once, instead of y.
        return lang.t(
            f'确认执行以上全部操作，请输入 {word}；其他任意输入取消：',
            f'To carry out everything above, type {word}; anything else cancels: ',
        )
    if lang.current() == 'zh':
        return '执行以上全部操作？输入 y 确认，其他任意输入取消。(y/N): '
    if lang.current() == 'en':
        return 'Apply everything above? Type y to continue; anything else cancels. (y/N): '
    return PROMPT


def ask(reader, writer, text, word=None):
    """Keys pressed before the question was there do not answer it: an Enter
    from waiting would cancel, and nobody can have accepted an unseen plan."""
    with contextlib.suppress(OSError, ValueError, AttributeError, termios.error):
        termios.tcflush(reader.fileno(), termios.TCIFLUSH)
    writer.write(text + prompt(word))
    writer.flush()
    answer = reader.readline()
    if not answer:
        writer.write('\n')
    return answer


def accept(plan, assume_yes=False, tty=None, word=None):
    """Show the plan and ask once. True when it may be applied.

    Only an explicit y on the controlling terminal accepts a plan that
    changes anything; any other answer, closed input or no terminal cancels.
    assume_yes is the administrator's --yes on the command line. A plan that
    changes nothing is shown and accepted without a question. tty is the
    quick setup's open terminal (readline/write/flush), used instead of
    opening /dev/tty again. word (UNINSTALL, PURGE) must be typed exactly
    instead of y.
    """
    global _accepted
    text = plan.render()
    if not plan.changes():
        print(text, end='')
        _accepted = plan
        return True
    if assume_yes:
        print(text + lang.pick('已由 --yes 确认 / Accepted with --yes.'))
        _accepted = plan
        return True
    if tty is not None:
        with progress.waiting(tty):
            answer = ask(tty, tty, text, word)
    elif os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1' or (opened := terminal()) is None:
        print(
            text
            + lang.pick(
                '没有可确认的终端，未做任何更改 / No terminal to confirm on; nothing was changed.'
            )
        )
        return False
    else:
        reader, writer = opened
        with reader, writer, progress.waiting(writer):
            answer = ask(reader, writer, text, word)
    given = answer.strip()
    if given != word if word else given.lower() not in ('y', 'yes'):
        print(lang.pick(CANCELLED))
        return False
    # The question may have been open for hours.
    if plan.still is not None and not plan.still():
        raise PlanChanged(
            lang.t(
                '此部署在显示计划之后已发生变化（被移动、重建、更新或移除），已停止，未做任何更改；请重新运行。',
                'This deployment changed after the plan was shown (moved, recreated, updated or removed); stopped, '
                'nothing was changed. Run this again.',
            )
        )
    _accepted = plan
    return True


def unattended():
    """Accept that an unattended run (the online update worker) changes nothing that needs consent."""
    global _accepted
    _accepted = Plan('unattended')


def approved(key, facts, describe):
    """Whether the operation key may run now for these facts.

    describe(plan) adds the operation to a plan; it is used only when no
    plan was accepted in this run.
    """
    if _accepted is None:
        plan = Plan('CAPTCHA Plus')
        describe(plan)
        if key not in plan.items:
            return False
        if not accept(plan):
            return False
    planned = _accepted.items.get(key)
    if planned is None:
        return False
    changed = sorted(
        name for name in set(planned) | set(facts) if planned.get(name) != facts.get(name)
    )
    if changed:
        raise PlanChanged(
            lang.t(
                f'主机状态在确认计划后发生变化，已停止（{key}：{"、".join(changed)}）；没有再做其他更改，请重新运行安装器。',
                f'The host changed after the plan was accepted ({key}: {", ".join(changed)}); '
                'nothing more was changed. Run the installer again.',
            )
        )
    return True


def planned(key):
    return _accepted is not None and key in _accepted.items
