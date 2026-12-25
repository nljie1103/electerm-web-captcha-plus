"""What an installer run left behind, looked up again once it is finished.

The facts shown with a result come from the running deployment, never from
what the run intended; after a failure they decide whether the rollback
counts as verified.
"""

import time
from contextlib import contextmanager

from . import backups, command, lang, messages, report, status
from .target import READ_ERRORS

WAIT_SECONDS = 60


class Plain:
    """status.py's texts without colors, for a result that is also logged."""

    def t(self, zh, en):
        return lang.t(zh, en)

    def paint(self, _color, text):
        return text


def snapshot(target):
    """What identifies the state a rollback must return to."""
    registered = target.registered()
    return {
        'version': target.installed() if registered else None,
        'registered': registered,
        'answers': target.answers(),
    }


def settled(target, wanted, seconds=WAIT_SECONDS):
    """answers(), once it equals wanted or time is up (a service that was just
    started again needs a moment)."""
    deadline = time.monotonic() + seconds
    while True:
        found = target.answers()
        if found == wanted or time.monotonic() >= deadline:
            return found
        time.sleep(1)


def rollback_state(target, before):
    """'not-applicable' when the deployment was never touched, 'verified' when an
    inspection finds the earlier version, registration and behaviour again."""
    if not report.was_touched():
        return 'not-applicable'
    if before is None:
        return 'failed'
    try:
        after = snapshot(target)
        if before['answers'] != 'unreachable':
            after['answers'] = settled(target, before['answers'])
        else:
            after['answers'] = 'unreachable'
        return 'verified' if after == before else 'failed'
    except READ_ERRORS:
        return 'failed'


def service_text(target):
    plain = Plain()
    code = status.SERVICE.get(target.state(), 'unknown')
    text = status.shown(plain, code)
    if target.registered():
        text += ' · CAPTCHA Plus: ' + status.shown(plain, target.answers())
    return text


@contextmanager
def watched(target, before, unattended=False):
    """Run the changing part of an operation; a failure is recorded with what
    an inspection of the deployment finds afterwards, then raised."""
    try:
        yield
    except (Exception, KeyboardInterrupt) as exc:
        try:
            version = target.installed() if target.registered() else None
            report.fail(
                messages.explain(exc),
                rollback=None if unattended else rollback_state(target, before),
                version='v' + version
                if version
                else '未安装 CAPTCHA Plus / CAPTCHA Plus is not installed',
                service=service_text(target),
            )
        except READ_ERRORS:
            report.fail(messages.explain(exc), rollback='failed' if report.was_touched() else None)
        raise


def urls(target, domains=None, origin=None):
    """(sign-in, console) addresses of this deployment, from its own settings:
    PUBLIC_ORIGIN, the HTTPS site in front of it, else its local listener."""
    listener = target.listener()
    base = listener[2] if listener else ''
    if not origin and domains:
        origin = 'https://' + domains[0]
    if not origin and listener:
        host = f'[{listener[0]}]' if ':' in listener[0] else listener[0]
        origin = f'http://{host}:{listener[1]}'
    if not origin:
        return None, None
    return origin + base + '/', origin + base + '/captcha-settings/'


def public_origin(target):
    from . import docker_host

    try:
        if target.kind == 'docker':
            env = docker_host.container_env(target.container())
        else:
            from proxy_repair import env_file

            env = env_file.parse_env((target.path / '.env').read_text())
        return (env.get('PUBLIC_ORIGIN') or '').rstrip('/') or None
    except READ_ERRORS:
        return None


def deployment_facts(target):
    """The facts of a finished installation, upgrade or restore."""
    plain = Plain()
    found = status.collect(target)
    report.fact('CAPTCHA Plus', 'v' + found['version'] if found['version'] else None)
    report.fact('Electerm Web', found['electerm'] or lang.t('未知', 'unknown'))
    report.fact('服务状态 / Service state', status.shown(plain, found['service']))
    report.fact(
        '扩展加载 / Extension loading', status.shown(plain, found['extension'] or 'unknown')
    )
    report.fact(
        '真实访客 IP / Real client IP',
        status.real_ip_text(plain, found),
    )
    login, console = urls(target, found['domains'], public_origin(target))
    report.fact('登录地址 / Sign-in address', login)
    report.fact('安全控制台 / Security console', console)
    report.fact('管理命令 / Management command', command.NAME)
    next_steps(target, found)
    return found


def next_steps(target, found):
    summary = target.settings_summary()
    if summary is not None and not summary.get('captcha', {}).get('types'):
        report.finish(
            lang.t(
                '下一步：尚未配置登录验证码，目前登录只需要账户密码。请登录后打开安全控制台，选择验证方式，先测试成功再保存启用。',
                'Next: no sign-in CAPTCHA is configured yet, so sign-in needs only the account password. Sign in, open '
                'the security console, choose a verification method, test it successfully, then save and enable it.',
            )
        )
    if found['real_ip'] == 'not-configured' and found['domains']:
        report.finish(
            lang.t(
                '真实访客 IP 尚未配置：在“组件管理 → Nginx 反向代理管理”中执行“立即修复”。',
                'The real client IP is not configured: use Component Management → Nginx Reverse Proxy Management → Repair Now.',
            )
        )


def backup_note(data):
    return data['id'] + ' · ' + lang.pick(backups.REASONS[data['reason']])
