"""`electerm-captcha --captcha-status`: the sign-in CAPTCHAs of one deployment.

Four things that are easily taken for one another are told apart: what is
saved (the choice and the credentials), what the running service enforces,
what its own monitor has seen of a provider, and whether anybody has really
passed them, which only a completed sign-in shows. Reads what the extension
and the service already know; no provider is asked, nothing is written, and
no value of a credential is shown.
"""

import time

from . import captcha_diagnosis, common, limits_status, login_captcha, messages, overview
from .target import READ_ERRORS

# captcha/health.js, for a provider that is monitored.
MONITOR = {
    'HEALTHY': ('探测正常', 'the last probe succeeded', '32'),
    'REACHABLE': ('可连接，核验功能无法确认', 'reached, its verification cannot be checked', '33'),
    'SLEEPING': ('休眠，登录需要时唤醒', 'sleeping until a sign-in needs it', '32'),
    'STARTING': ('启动中', 'starting', '33'),
    'RECOVERING': ('恢复中', 'recovering', '33'),
    'DEGRADED': ('最近的探测失败', 'recent probes failed', '33'),
    **{code: (zh, en, '31') for code, (zh, en) in login_captcha.FAILING.items()},
}
SETTING = {
    'ready': ('配置完整', 'completely configured'),
    'none': ('未配置', 'not configured'),
    # What a release before 0.16.1 says of the rest.
    'own': ('本服务器自带', "this server's own"),
    'unknown': ('无法确定是否可用', 'not known whether it can be used'),
}
USABLE = ('ready', 'own')


def monitor_text(ui, seen):
    found = MONITOR.get((seen or {}).get('state'))
    if not found:
        return ui.t('未探测', 'not probed')
    zh, en, color = found
    return ui.paint(color, ui.t(zh, en))


def provider_text(ui, provider, found, selected, change, seen):
    """One provider: switched on or not, its settings, what the monitor saw."""
    t = ui.t
    state = found['state']
    setting = t(*SETTING[state]) if state in SETTING else login_captcha.shortcoming(found)
    if found.get('local') and state == 'ready':
        setting = t('本服务器自带，已通过自检', "this server's own, passed its test")
    elif provider == 'tianai' and state == 'ready':
        setting = t('运行时可用', 'its runtime is usable')
    if provider in selected:
        color = '32' if state in USABLE else '33' if state == 'unknown' else '31'
        text = ui.paint(color, t('已启用', 'on')) + t('，', ', ') + setting
        if not found.get('local'):
            text += t('；服务监控：', '; monitor: ') + monitor_text(ui, seen)
        return text
    if provider in ((change or {}).get('providers') or ()) and change.get('expiresAt'):
        return ui.paint('33', t('临时停用', 'off for a limited time')) + t('，', ', ') + setting
    if state == 'none':
        return setting
    return t('未启用', 'off') + t('，', ', ') + setting


def remaining(ui, milliseconds):
    minutes = max(0, int(milliseconds // 60_000))
    if minutes >= 60:
        return ui.t(
            f'{minutes // 60} 小时 {minutes % 60} 分钟', f'{minutes // 60} h {minutes % 60} min'
        )
    return ui.t(f'{minutes} 分钟', f'{minutes} min') if minutes else ui.t('不到 1 分钟', 'less than 1 min')  # fmt: skip


def change_lines(ui, change, now):
    """The last change made from the terminal: in force, and until when, or how
    it ended."""
    t, names, when = ui.t, login_captcha.names, login_captcha.when
    if not change:
        return [t('终端更改：无', 'Changes from the terminal: none')]
    verb = {
        'enable': t('启用', 'switched on'),
        'disable': t('停用', 'switched off'),
        'recover': t('紧急更换', 'replaced in an emergency'),
    }[change['op']]
    made = f'{when(change["at"])} · {change["by"]} · {verb} {names(change["providers"])}'
    if change['state'] == 'active' and change.get('expiresAt'):
        until, back = when(change['expiresAt']), names(change['before'])
        out = [t('临时更改：', 'Temporary change: ') + made]
        if change.get('due'):
            return [
                *out,
                ui.paint(
                    '31',
                    t(
                        f'  已于 {until} 到期，但尚未写回：服务未运行时在下次启动、接受登录之前恢复为 {back}；'
                        '服务运行时原策略已生效并会继续重试保存',
                        f'  over since {until}, but not written back yet: a stopped service goes back to {back} when it '
                        'starts, before anybody can sign in; a running one already enforces that and tries to save it',
                    ),
                ),
            ]
        return [
            *out,
            ui.paint(
                '33',
                t(
                    f'  到期时间 {until}（剩余 {remaining(ui, change["expiresAt"] - now)}），到期自动恢复为 {back}；'
                    '提前恢复：electerm-captcha --restore-captcha',
                    f'  ends at {until} ({remaining(ui, change["expiresAt"] - now)} left) and goes back to {back}; '
                    'earlier: electerm-captcha --restore-captcha',
                ),
            ),
        ]
    ended = when(change['endedAt']) if change.get('endedAt') else t('时间未知', 'time unknown')
    result = {
        'active': t('仍然有效', 'still in force')
        + (
            t('；撤销：electerm-captcha --restore-captcha', '; to take it back: electerm-captcha --restore-captcha')
            if change['op'] != 'recover'
            else ''
        ),
        'restored': t(f'已于 {ended} 手动恢复', f'taken back at {ended}'),
        'expired': t(f'已于 {ended} 到期并自动恢复', f'ended by itself at {ended}'),
        'superseded': t('此后登录验证码已被另行修改，以较新的选择为准', 'the CAPTCHAs were chosen anew since; the newer choice stands'),
    }[change['state']]  # fmt: skip
    out = [t('最近的终端更改：', 'Last change from the terminal: ') + made, '  ' + result]
    if change.get('left'):
        out.append(
            ui.paint(
                '33',
                t(
                    f'  未能恢复：{names(change["left"])}（凭据在此期间已被移除）',
                    f'  not switched on again: {names(change["left"])} (their credentials were removed meanwhile)',
                ),
            )
        )
    return out


def running_text(ui, found, service):
    """Whether the running service enforces the saved choice."""
    t = ui.t
    policy = (service or {}).get('signIn')
    age = limits_status.age(service) if service else None
    if found.get('earlier'):
        return t(f'无法确认（{login_captcha.SINCE} 之前的版本不报告）', f'not known (releases before {login_captcha.SINCE} do not report it)')  # fmt: skip
    if not policy or age is None or age > limits_status.STALE_SECONDS:
        return t('无法确认（服务未运行，或没有最近的状态）', 'not known (the service is not running or has no recent status)')  # fmt: skip
    if policy.get('captcha') == found['types'] and policy.get('revision') == found['revision']:
        return ui.paint('32', t('与已保存的选择一致', 'the same as saved'))
    names = login_captcha.names(policy.get('captcha') or ()) or t('无', 'none')
    return ui.paint(
        '31',
        t(
            f'与已保存的不同，当前为：{names}；重启服务后生效（electerm-captcha restart）',
            f'not what is saved, but: {names}; the saved choice takes effect with a restart (electerm-captcha restart)',
        ),
    )


def evidence_text(ui, summary):
    """What shows that they can really be passed."""
    t = ui.t
    login = (summary or {}).get('login')
    if not login:
        return t('没有成功登录的记录', 'no completed sign-in on record')
    at = login_captcha.when(login['at'])
    if login.get('current'):
        return t(
            f'{at} 有人在当前设置下完成登录，当时启用的验证码均已真实通过',
            f'somebody signed in at {at} with the present settings and really passed every CAPTCHA that was on',
        ) + (
            t(
                '（已开启备用验证：不可用的平台可能由字符验证码代替）',
                ' (fallback is on: a character CAPTCHA may have stood in for a provider that was down)',
            )
            if summary.get('failover')
            else ''
        )
    return t(
        f'最近一次成功登录在 {at}，早于当前设置，不能证明现在的选择可以通过',
        f'the last completed sign-in, at {at}, was before the present settings and proves nothing about them',
    )


def stale(service):
    age = limits_status.age(service) if service else None
    return age is None or age > limits_status.STALE_SECONDS


def read(target):
    """inspect of the installed release; for one before 0.16.1 what its
    read-only summary knows, with 'earlier'."""
    try:
        script = login_captcha.script_of(target, False)
    except (common.InstallError, OSError):
        script = None
    if script:
        return login_captcha.call(target, 'inspect')
    summary = target.settings_summary()
    common.require(
        summary and summary.get('paired', summary.get('present') is False),
        'The sign-in CAPTCHA could not be read; is the service running?',
    )
    states = {'configured': 'ready'}
    return {
        'earlier': True,
        'revision': summary.get('revision'),
        'types': summary['captcha']['types'],
        'providers': {
            **{
                name: {'state': states.get(state, state)}
                for name, state in (summary.get('providers') or {}).items()
            },
            **{name: {'state': 'own'} for name in login_captcha.LOCAL},
        },
        'change': None,
    }


def show(ui, target):
    """The report of one deployment; one that cannot be read says why."""
    t = ui.t
    for line in overview.aligned(overview.headline(ui, overview.read(target)), 2):
        ui.write('  ' + line)
    ui.write('')
    if not target.installed():
        ui.write('  ' + t('此部署没有安装 CAPTCHA Plus。', 'CAPTCHA Plus is not installed in this deployment.'))  # fmt: skip
        return
    try:
        found = read(target)
    except (*READ_ERRORS,) as exc:
        ui.write('  ' + ui.paint('33', t('登录验证码：未知。', 'Sign-in CAPTCHAs: unknown. ') + messages.explain(exc, ui.lang)))  # fmt: skip
        return
    try:
        service = limits_status.read(target)
    except READ_ERRORS:
        service = None
    summary, change = target.settings_summary(), found['change']
    selected = found['types']
    if selected is None:
        text = ui.paint('31', t('保存的选择无效', 'the saved choice is not valid'))
    else:
        text = login_captcha.names(selected) or ui.paint('31', t('无（登录只受密码保护）', 'none (password-only sign-in)'))  # fmt: skip
    if len(selected or ()) > 1:
        text += t('（登录时全部需要）', ' (all of them are asked for)')
    lines = [
        t('登录验证码：', 'Sign-in CAPTCHAs: ') + text,
        t('运行中的服务：', 'Running service: ') + running_text(ui, found, service),
        *change_lines(ui, change, found.get('now') or time.time() * 1000),
        t('真实验证：', 'Really passed: ') + evidence_text(ui, summary),
    ]
    for line in lines:
        ui.write('  ' + line)
    ui.write('')
    seen = (service or {}).get('providers') or {}
    order = [*(selected or ()), *(n for n in found['providers'] if n not in (selected or ()))]
    pairs = [
        (
            f'{login_captcha.name(n)} [{n}]',
            provider_text(ui, n, found['providers'].get(n) or {'state': 'unknown'}, selected or (), change, seen.get(n)),
        )
        for n in order
    ]  # fmt: skip
    for line in overview.aligned(pairs, 2):
        ui.write('  ' + line)
    ui.write('')
    commercial = {} if stale(service) else (service.get('commercial') or {})
    for n in (n for n in selected or () if n in commercial):
        ui.write('  ' + login_captcha.name(n))
        ui.write('    ' + captcha_diagnosis.facts(ui, commercial[n]))
        ui.write('    ' + t('建议：', 'Next: ') + captcha_diagnosis.advice(ui, commercial[n]))
    if commercial:
        ui.write('')
    ui.write(
        '  '
        + t(
            '以上只检查已保存的配置与服务自身的记录，没有向任何平台发起请求；更深入的检查：electerm-captcha doctor',
            'Only the saved configuration and the records of the service were looked at; no provider was asked. '
            'More: electerm-captcha doctor',
        )
    )
    if found.get('earlier'):
        ui.write(
            '  '
            + t(
                f'此部署的 CAPTCHA Plus 早于 {login_captcha.SINCE}：启用、停用与临时更改需先升级',
                f'CAPTCHA Plus of this deployment is older than {login_captcha.SINCE}: upgrade it before switching '
                'CAPTCHAs on or off from here',
            )
        )
