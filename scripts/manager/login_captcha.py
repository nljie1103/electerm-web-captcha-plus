"""The sign-in CAPTCHAs, from the host terminal.

recover-captcha   nobody can pass the ones in use: ALTCHA, which this server
                  makes and checks itself, takes the place of those that need
                  somebody else, or only of the ones named
enable-captcha    switch one provider on, with the credentials already saved
disable-captcha   switch one off; with a number of minutes one or more, and
                  the running service itself puts them back when they are over
restore-captcha   take the last enable or disable back

The console that changes the CAPTCHAs is behind the sign-in they protect. The
administrator of the host, who can already stop, restore or remove the
deployment, changes this one choice here: password, second factor, recovery
codes, the stored keys of every provider and all other settings stay, and so
do other deployments. The last CAPTCHA cannot be switched off here, and there
is no way in over the network.

What a request means and whether it is allowed is decided by the extension's
own scripts/login-captcha.js, run as the user the service runs as: asked once
for the plan and once more, for exactly that plan, to carry it out.
"""

import contextlib
import http.client
import json
import os
import pwd
import subprocess
import time

from . import (
    backups,
    common,
    compose_registration,
    consent,
    lang,
    limits_status,
    messages,
    progress,
    report,
    restore,
    results,
)
from .target import READ_ERRORS

SCRIPT = 'scripts/login-captcha.js'
PROTOCOL = 2
# Of a temporary change (settings/captcha-change.js temporaryMinutes).
MINUTES = (5, 1440)
# The first release whose service ends a temporary change. With an earlier one
# it would stay in force for good.
SINCE = 'v0.16.1'
# Made and checked by this server; nothing outside it can break them.
LOCAL = ('altcha', 'image', 'slider')
NAMES = {
    'turnstile': 'Cloudflare Turnstile',
    'recaptcha': 'Google reCAPTCHA',
    'hcaptcha': 'hCaptcha',
    'tencent': '腾讯云验证码 / Tencent Cloud CAPTCHA',
    'geetest': '极验四代验证码 / GeeTest GT4',
    'altcha': 'ALTCHA 工作量证明 / ALTCHA proof of work',
    'image': '字符验证码 / Character CAPTCHA',
    'slider': '旧版滑块 / Legacy slider',
    'tianai': '天爱验证码 / Tianai CAPTCHA',
}
ACTIONS = ('recover-captcha', 'enable-captcha', 'disable-captcha', 'restore-captcha')
ERRORS = {
    'no-settings': 'The security settings directory was not found',
    'settings-unreadable': 'The security database cannot be decrypted with its key',
    'settings-changed': 'The security settings changed meanwhile; run this again',
    'plan-changed': 'The security settings changed meanwhile; run this again',
    'self-test-failed': 'The replacement CAPTCHA did not pass its own test; nothing was changed',
    'not-selected': 'Not a CAPTCHA of the sign-in of this deployment',
    'no-captcha': 'The sign-in has no CAPTCHA; there is nothing to replace',
    'not-written': 'The security settings could not be saved; nothing was changed',
}
OLD_RELEASE = 'The installed release cannot do this yet; upgrade CAPTCHA Plus first'
# What the monitor of the running service has confirmed (captcha/health.js).
FAILING = {
    'UNAVAILABLE': ('不可用', 'unavailable'),
    'CONFIG_ERROR': ('平台拒绝了配置', 'its configuration was refused'),
    'RESTRICTED': ('当前部署目录不支持', 'not supported in this deployment directory'),
}


def name(provider):
    return lang.pick(NAMES.get(provider, provider))


def names(types):
    return lang.t('、', ', ').join(name(t) for t in types)


def when(milliseconds):
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(milliseconds / 1000))


def shortcoming(found):
    """Why a provider cannot be used, from its state; field names, no values."""
    state = found['state']
    fields = ', '.join(found.get('missing') or ())
    return {
        'none': lang.t('没有保存任何凭据', 'no credentials are saved'),
        'incomplete': lang.t(f'缺少 {fields}', f'{fields} missing'),
        'invalid': lang.t('已保存的凭据格式无效', 'the saved credentials are not valid'),
        'failed': lang.t('没有通过自检', 'it did not pass its own test'),
        'not-installed': lang.t('天爱运行时未安装或无法使用', 'its runtime is not installed or not usable'),
        'not-supported-here': lang.t(
            '当前部署目录不支持内置天爱', 'not supported in this deployment directory'
        ),
    }.get(state, state)  # fmt: skip


def explain(answer):
    """A refusal in words; it holds names of providers and fields, no values."""
    code, t = answer['error'], lang.t
    provider = answer.get('provider')
    if code == 'not-ready':
        why = shortcoming(answer)
        if answer['state'] in ('none', 'incomplete', 'invalid'):
            return t(
                f'{name(provider)} 不能启用：{why}。请登录网页安全控制台，在“人机验证”页填写并测试后再启用；'
                '不要把密钥写在命令中。未做任何更改',
                f"{name(provider)} cannot be switched on: {why}. Enter and test it on the web security console's "
                'CAPTCHA page first; never put a key into a command. Nothing was changed',
            )
        return t(
            f'{name(provider)} 不能启用：{why}。未做任何更改',
            f'{name(provider)} cannot be switched on: {why}. Nothing was changed',
        )
    if code == 'others-unusable':
        listed = t('；', '; ').join(
            f'{name(o["provider"])}{t("：", ": ")}{shortcoming(o)}' for o in answer['others']
        )
        return t(
            f'仍会保留的验证码无法使用（{listed}），登录会继续被挡住，因此没有执行，也没有改动它们。'
            '请先处理，或用不带平台名称的 electerm-captcha recover-captcha 一次更换全部依赖外部的验证码',
            f'What would stay cannot be used ({listed}), so nobody could sign in afterwards either; nothing was '
            'changed. Correct it first, or run electerm-captcha recover-captcha without a provider to replace '
            'everything that depends on somebody else',
        )
    if code == 'last-captcha':
        return t(
            '这会关闭登录的最后一个验证码，已拒绝；请先启用另一个，例如 electerm-captcha --enable-captcha altcha',
            'That would switch the last CAPTCHA of the sign-in off, so it is refused; switch another one on first, '
            'e.g. electerm-captcha --enable-captcha altcha',
        )
    if code == 'temporary-active':
        return t(
            '此部署已有临时验证码更改，不能再叠加。请先运行 electerm-captcha --restore-captcha，或等待其到期',
            'A temporary CAPTCHA change is already in force in this deployment, and a second one cannot be put on top. '
            'Run electerm-captcha --restore-captcha first, or wait for its end',
        )
    if code == 'superseded':
        return t(
            '在那次终端更改之后，登录验证码已被另行修改（例如在网页安全控制台中），以较新的选择为准，没有恢复。'
            '如需调整，请使用网页安全控制台，或 --enable-captcha、--disable-captcha',
            'The sign-in CAPTCHAs were chosen anew after that change (in the web security console, for example); the '
            'newer choice stands and nothing was restored. Use the console, or --enable-captcha and --disable-captcha',
        )
    if code == 'invalid-policy':
        return t(
            '当前保存的登录验证码选择无效；请先运行 electerm-captcha recover-captcha',
            'The saved choice of sign-in CAPTCHAs is not valid; run electerm-captcha recover-captcha first',
        )
    if code == 'invalid-minutes':
        return minutes_text()
    if code == 'one-at-a-time':
        return t(
            '一次只能停用一个验证码；要同时停用几个，请加 --temporary 分钟数',
            'One CAPTCHA can be switched off at a time; add --temporary MINUTES to switch several off together',
        )
    return ERRORS.get(code, 'Request refused')


def minutes_text():
    low, high = MINUTES
    return lang.t(
        f'--temporary 需要 {low} 到 {high} 之间的整数（分钟，最长 24 小时）',
        f'--temporary takes a whole number of minutes from {low} to {high} (24 hours)',
    )


# The extension's script -------------------------------------------------------


class NoAnswer(common.InstallError):
    """The script could not be run or was cut off: whether it wrote is unknown."""


def call(target, *args):
    """One answer of the extension's script; raises InstallError with its reason."""
    if target.kind == 'docker':
        command = [*target.compose_cmd(), 'exec', '-T', target.service, 'node']
        command += [compose_registration.MOUNT + '/' + SCRIPT, *args]
    else:
        command = ['node', str(target.destination / SCRIPT), *args]
        command += ['--dir', str(target.settings_dir()), '--env-file', str(target.path / '.env')]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=60)
        answer = json.loads(done.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise NoAnswer('The sign-in CAPTCHA could not be read; is the service running?') from None
    if 'error' in answer:
        raise common.InstallError(explain(answer))
    return answer


def by():
    """Who asked, for the record in the deployment's own settings."""
    user = pwd.getpwuid(os.geteuid()).pw_name
    sudo = os.environ.get('SUDO_USER')
    return f'{user}/{sudo}' if sudo and sudo != user else user


def confirm(target, request, planned):
    """Carry out exactly what the script answered to the same request before."""
    return call(
        target,
        *request,
        '--revision',
        str(planned['revision']),
        '--expect',
        ','.join(planned['after']),
        '--by',
        by(),
    )


class Current:
    """The script of the installed release, 0.16.1 and later."""

    @staticmethod
    def plan(target, request):
        return call(target, *request)

    confirm = staticmethod(confirm)

    @staticmethod
    def undo(target, revision):
        call(target, 'undo', '--revision', str(revision), '--by', by())


class Earlier:
    """That of v0.16.0, which knows the recovery only, and only results made of
    this server's own CAPTCHAs."""

    @staticmethod
    def plan(target, request):
        now = call(target, 'inspect')
        types, works = now['types'], now['works']
        common.require(types != [], ERRORS['no-captcha'])
        common.require(works.get('altcha'), ERRORS['self-test-failed'])
        asked = list(request[2::2])
        common.require(all(t in (types or ()) for t in asked), ERRORS['not-selected'])
        gone = [
            t
            for t in types or ()
            if (t in asked if asked else t not in LOCAL) or works.get(t) is False
        ]
        after = [t for t in types or () if t not in gone]
        if gone or not after:
            after = after if 'altcha' in after else [*after, 'altcha']
        common.require(all(t in LOCAL for t in after), OLD_RELEASE)
        out = {'revision': now['revision'], 'types': types, 'after': after, 'removed': gone}
        return {**out, 'nothing': 'nothing-to-replace'} if types is not None and set(after) == set(types) else out  # fmt: skip

    @staticmethod
    def confirm(target, request, planned):
        revision, after = str(planned['revision']), ','.join(planned['after'])
        return call(target, 'switch', '--revision', revision, '--types', after)

    @staticmethod
    def undo(target, revision):
        call(target, 'undo', '--revision', str(revision))


def script_of(target, recovery):
    """How the installed release is asked."""
    path = target.destination / SCRIPT
    common.require(path.is_file(), OLD_RELEASE)
    if f'const protocol = {PROTOCOL}' in path.read_text(encoding='utf8'):
        return Current
    common.require(recovery, OLD_RELEASE)
    return Earlier


def request_of(args):
    """The script's own arguments for this run."""
    if args.action == 'recover-captcha':
        return ['recover', *(x for t in dict.fromkeys(args.replace or ()) for x in ('--remove', t))]
    if args.action == 'restore-captcha':
        return ['restore']
    option = '--enable' if args.action == 'enable-captcha' else '--disable'
    common.require(args.provider, 'Specify --provider')
    request = ['change', *(x for t in args.provider for x in (option, t))]
    return request + (['--minutes', args.temporary] if args.temporary is not None else [])


# What is in force -------------------------------------------------------------


def visitors(target, item):
    """[(Host, Origin)] with which the sign-in page can be asked from here: a
    visitor's own where they are known, since a provider may be refused on any
    other hostname; the loopback address last."""
    listener = target.listener()
    if not listener:
        return []
    address, port, _ = listener
    authority = f'[{address}]:{port}' if ':' in address else f'{address}:{port}'
    origin = results.public_origin(target)
    if origin:
        return [(authority, origin)]
    names = item.get('domains') or item.get('recorded_domains') or []
    return [*((name, 'https://' + name) for name in names[:4]), (authority, 'http://' + authority)]


def served(target, item=None):
    """The CAPTCHAs a visitor of the sign-in page gets now, in order, or None
    when it cannot be asked from here."""
    for authority, origin in visitors(target, item or {}):
        found = _asked(target.listener(), authority, origin)
        if found is not None:
            return found
    return None


def _asked(listener, authority, origin):
    address, port, base = listener
    headers = {'Content-Type': 'application/json', 'Host': authority, 'Origin': origin}
    conn = http.client.HTTPConnection(address, port, timeout=10)
    try:
        conn.request('POST', base + '/api/login/challenge', '{"browser":true}', headers)
        response = conn.getresponse()
        if response.status != 200:
            return None
        data = json.loads(response.read(1024 * 1024))
        if data.get('ipWhitelisted'):
            # This host's own address skips the CAPTCHAs: that says nothing.
            return None
        parts = data.get('challenges') or [data]
        # A provider that is down may be stood in for; it is still the one
        # selected. Tianai may ask for several of its kinds.
        return list(dict.fromkeys(p.get('original') or p.get('type') for p in parts))
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def loaded(target):
    """{'revision', 'captcha'} the running service itself says it enforces, if
    it wrote that within the last minutes (limits/status-file.js), else None."""
    try:
        data = limits_status.read(target)
        found = data['signIn']
        return found if limits_status.age(data) <= limits_status.STALE_SECONDS else None
    except READ_ERRORS:
        return None


def health(target):
    """{provider: state} of the running service's own monitor."""
    try:
        found = limits_status.read(target)['providers']
        return {provider: seen.get('state') for provider, seen in found.items()}
    except READ_ERRORS:
        return {}


def verify(target, revision, after, item=None, wait=20):
    """'page' when the sign-in page asks for exactly these, 'service' when only
    the service itself could be asked, None when neither can be. Raises when
    something else is in force. revision: of the settings, None for any."""
    began = time.monotonic()
    while True:
        found = served(target, item)
        waited = time.monotonic() - began
        if found is not None:
            common.require(found == after, 'The sign-in page does not offer the new CAPTCHA')
            return 'page'
        # The page is the better proof; give a service that just started time.
        policy = loaded(target) if waited > wait / 4 or not target.listener() else None
        if policy and revision in (None, policy.get('revision')):
            common.require(
                policy.get('captcha') == after, 'The sign-in page does not offer the new CAPTCHA'
            )
            return 'service'
        if waited >= wait:
            return None
        time.sleep(1)


def restart(target):
    if target.kind == 'docker':
        from proxy_repair import docker_job

        docker_job.restart(target.deployment())
        from . import docker_install

        docker_install.check_http(target.deployment().cmd, target.service, True)
        return
    service = restore.Service(target)
    service.stop()
    service.start()
    service.check()


# A temporary change and other operations ----------------------------------------


class Unreadable(common.InstallError):
    """Whether a temporary change is in force cannot be found out."""


def temporary(target, installed=None):
    """{'providers', 'expiresAt', 'due'} of a temporary change in force, None
    when there is none. Raises Unreadable: not knowing is not the same."""
    installed = installed or target.installed()
    if installed and predates('v' + installed):
        return None
    return settings_now(target).get('temporaryCaptchaChange')


def settings_now(target):
    """inspect-settings.js's summary, also while the service does not run."""
    summary = target.settings_summary()
    if not summary or summary.get('paired') is False:
        # Not from the running container: from a copy, as a backup reads it.
        try:
            summary = backups.look(target)
        except READ_ERRORS as exc:
            raise Unreadable(messages.explain(exc)) from None
        if summary.get('paired') is False:
            raise Unreadable(ERRORS['settings-unreadable'])
    return summary


def predates(version):
    from .preflight import version_tuple

    return version_tuple(version) < version_tuple(SINCE)


def keep_enforced(plan, version, read):
    """For an upgrade, rollback or restore: version is the release afterwards,
    read() the temporary change its settings will hold."""
    try:
        change = read()
    except Unreadable as exc:
        # A release that ends temporary changes finds one by itself.
        common.require(
            not predates(version),
            lang.t(
                f'无法确认是否有进行中的临时验证码更改（{messages.explain(exc)}），而 {version} 不会使其到期恢复，已停止，未做任何更改。',
                f'Whether a temporary CAPTCHA change is in force cannot be found out ({messages.explain(exc)}), and '
                f'{version} would never end it; stopped, nothing was changed',
            ),
        )
        return
    if not change:
        return
    common.require(
        not predates(version),
        lang.t(
            f'此部署有进行中的临时验证码更改，而 {version} 不会使其到期恢复，已停止，未做任何更改。'
            '请先运行 electerm-captcha --restore-captcha',
            f'A temporary CAPTCHA change is in force in this deployment, and {version} would never end it; stopped, '
            'nothing was changed. Run electerm-captcha --restore-captcha first',
        ),
    )
    if plan:
        plan.note(
            'preserve',
            lang.t(
                f'进行中的临时验证码更改，仍在 {when(change["expiresAt"])} 到期恢复',
                f'the temporary CAPTCHA change in force; it still ends at {when(change["expiresAt"])}',
            ),
        )


TEMPORARY = '临时验证码更改 / Temporary CAPTCHA change'


def before_uninstall(target):
    """For a standard uninstallation, which keeps the settings: the temporary
    change it has to end first, or None. Without the extension nothing ends
    one, and whoever installs again meets the kept settings as they are. So
    where it cannot be told, nothing is uninstalled either."""
    try:
        return temporary(target)
    except Unreadable as exc:
        raise common.InstallError(
            lang.t(
                f'无法确认是否有进行中的临时验证码更改（{messages.explain(exc)}），已停止，未卸载任何内容。',
                f'Whether a temporary CAPTCHA change is in force cannot be found out ({messages.explain(exc)}); '
                'stopped, nothing was uninstalled. ',
            )
            + way_out()
        ) from None


def way_out():
    return lang.t(
        '请先让服务正常运行（electerm-captcha restart，或在菜单“备份与恢复”中恢复备份），用 electerm-captcha '
        '--captcha-status 查看，再重新卸载。不需要保留安全设置时，可改用菜单中的“完全卸载”，它会删除这些设置',
        'Get the service to run first (electerm-captcha restart, or restore a backup from the menu, Backup and '
        'Recovery), look at electerm-captcha --captcha-status, then uninstall again. If the security settings need '
        'not be kept, the complete uninstallation in the menu deletes them',
    )


def plan_uninstall(plan, change):
    if change:
        plan.note(
            'migrate',
            lang.t(
                f'先结束进行中的临时验证码更改（原定 {when(change["expiresAt"])}）：保留的安全设置恢复为原来的登录验证码；'
                '不能确认已恢复时停止，不卸载任何内容',
                f'the temporary CAPTCHA change in force (due at {when(change["expiresAt"])}) ends first: the settings '
                'that are kept hold the original sign-in CAPTCHAs; if that cannot be confirmed, nothing is uninstalled',
            ),
        )


def end_before_uninstall(target):
    """End the temporary change for good and prove it, or raise: the settings
    are read again whatever the script answered, because an answer that was
    lost says nothing about what was written. The service is restarted by the
    uninstallation itself, or by reload_kept() when that fails before."""
    problem = None
    for _ in range(3):
        problem = None
        try:
            planned = call(target, 'restore')
            if not planned.get('nothing'):
                confirm(target, ['restore'], planned)
        except (common.InstallError, OSError) as exc:
            # Refused because of a newer choice, saved meanwhile, or cut off:
            # what is in the settings now decides.
            problem = exc
        change, state, types = read_back(target)
        if not change:
            how = (
                lang.t(
                    '已由较新的选择取代，保留较新的选择', 'replaced by a newer choice, which stays'
                )
                if state == 'superseded'
                else lang.t('已结束并读回确认', 'ended, and read back')
            )
            report.touched()
            report.record(
                'done',
                TEMPORARY,
                how + lang.t('；登录验证码：', '; sign-in CAPTCHA: ') + names(types),
            )
            return
        if isinstance(problem, NoAnswer):
            break
    raise common.InstallError(
        lang.t(
            '进行中的临时验证码更改没有结束'
            + (f'（{messages.explain(problem)}）' if problem else '')
            + '，已停止，未卸载任何内容；它与之前一样，到期前仍然有效。',
            'The temporary CAPTCHA change in force did not end'
            + (f' ({messages.explain(problem)})' if problem else '')
            + '; stopped, nothing was uninstalled. It is in force until its time, as before. ',
        )
        + lang.t(
            '请运行 electerm-captcha --restore-captcha，成功后再卸载',
            'Run electerm-captcha --restore-captcha, then uninstall again',
        )
    )


def read_back(target):
    """(temporary change or None, state of the last change, CAPTCHAs) as the
    settings hold them now; raises when they cannot be read."""
    try:
        now = call(target, 'inspect')
        change = now.get('change') or {}
        active = change.get('state') == 'active' and change.get('expiresAt')
        return change if active else None, change.get('state'), now['types'] or ()
    except (common.InstallError, OSError):
        pass
    try:
        summary = settings_now(target)
        return summary.get('temporaryCaptchaChange'), None, summary['captcha']['types']
    except (Unreadable, KeyError) as exc:
        raise common.InstallError(
            lang.t(
                f'无法读回安全设置，不能确认临时验证码更改是否已结束（{messages.explain(exc)}），已停止，未卸载任何内容。',
                f'The security settings cannot be read back, so whether the temporary CAPTCHA change ended is not '
                f'known ({messages.explain(exc)}); stopped, nothing was uninstalled. ',
            )
            + way_out()
        ) from None


def instance(target):
    """Which process serves the deployment now: another one after a restart."""
    if target.kind == 'docker':
        state = (target.container() or {}).get('State') or {}
        return [state.get('Pid'), state.get('StartedAt')]
    if not target.unit:
        return None
    return common.run(
        'systemctl', 'show', target.unit, '-p', 'MainPID', '-p', 'ExecMainStartTimestampMonotonic', capture=True
    )  # fmt: skip


@contextlib.contextmanager
def ended_for_uninstall(target, planned):
    """The unregistration of a standard uninstallation: after the temporary
    change, if there is one, has ended for good. When it then fails and CAPTCHA
    Plus stays, the service enforces what the settings say, restarted if need
    be. planned: the change the confirmed plan showed, or None."""
    if not before_uninstall(target):
        yield
        return
    if not planned:
        # Made while the question was open.
        raise consent.PlanChanged(
            lang.t(
                '显示计划之后此部署有了新的临时验证码更改，已停止，未卸载任何内容；请重新运行。',
                'A temporary CAPTCHA change was made after the plan was shown; stopped, nothing was uninstalled. '
                'Run this again.',
            )
        )
    before = instance(target)
    end_before_uninstall(target)
    try:
        yield
    except BaseException:
        reload_kept(target, before)
        raise


def reload_kept(target, before):
    """Restart the service unless something has since instance() was `before`."""
    if target.kind == 'source' and not target.unit:
        # Stopped, which an uninstallation without a unit asks for.
        return
    try:
        if target.registered() and instance(target) == before:
            restart(target)
    except (common.InstallError, OSError, subprocess.SubprocessError) as exc:
        report.record(
            'failed',
            TEMPORARY,
            lang.t(
                '已在安全设置中结束，但服务没有重新加载；请运行 electerm-captcha restart：',
                'ended in the security settings, but the service has not loaded them; run electerm-captcha restart: ',
            )
            + messages.explain(exc),
        )


# One change -------------------------------------------------------------------

TITLES = {
    'recover-captcha': '执行计划：更换登录验证码 / Execution plan: replace the sign-in CAPTCHA',
    'enable-captcha': '执行计划：启用登录验证码 / Execution plan: switch a sign-in CAPTCHA on',
    'disable-captcha': '执行计划：停用登录验证码 / Execution plan: switch a sign-in CAPTCHA off',
    'restore-captcha': '执行计划：恢复更改前的登录验证码 / Execution plan: the sign-in CAPTCHAs as before the last change',
}
NOTHING = {
    'nothing-to-replace': '这些验证码均由本服务器生成并通过自检，无需更换 / '
    'this server makes all of them itself and they pass their test; there is nothing to replace',
    'already-enabled': '所选验证码已经启用，无需更改 / it is already switched on; there is nothing to change',
    'already-disabled': '所选验证码本来就没有启用，无需更改 / it is not switched on; there is nothing to change',
    'already-restored': '最近一次终端更改已经恢复过，无需更改 / '
    'the last change from the terminal has already been taken back; there is nothing to change',
    'no-change': '没有可以恢复的终端更改 / there is no change from the terminal to take back',
}


def ends(change):
    """When and to what a temporary change goes back, in one line."""
    return lang.t(
        f'{when(change["expiresAt"])} 自动恢复为 {names(change["before"])}',
        f'ends by itself at {when(change["expiresAt"])}: {names(change["before"])}',
    )


def describe_change(plan, args, target, planned):
    """Everything the confirmation covers beyond the deployment itself."""
    after, minutes = planned['after'], planned.get('minutes')
    recovery = args.action == 'recover-captcha'
    plan.need(
        'login-captcha',
        {'path': str(target.path), 'revision': planned['revision'], 'types': after},
        'migrate',
        lang.t('登录验证码改为：', 'the sign-in CAPTCHA becomes: ')
        + names(after)
        + (lang.t('（已通过自检）', ' (passed its test)') if after == ['altcha'] else ''),
    )
    if planned['removed']:
        plan.note(
            'remove',
            names(planned['removed'])
            + lang.t(
                '：不再用于登录；已保存的密钥保留，修复后可在安全控制台重新启用',
                ': no longer asked for at sign-in; the saved keys stay, and the console can switch it on again once it works',
            )
            if recovery
            else names(planned['removed'])
            + lang.t('：不再用于登录；已保存的密钥保留', ': no longer asked for at sign-in; the saved keys stay'),
        )  # fmt: skip
    change = planned.get('change') or {}
    if minutes:
        low = time.time() * 1000 + minutes * 60_000
        plan.note(
            'safety',
            lang.t(
                f'临时更改，{minutes} 分钟（约 {when(low)}）后由服务自动恢复为 {names(planned["types"])}：'
                '不依赖此终端，服务重启或容器重建后仍然有效，到期时服务未运行则在下次启动、接受登录之前恢复。'
                '提前恢复：electerm-captcha --restore-captcha',
                f'temporary: after {minutes} minutes (about {when(low)}) the service itself goes back to '
                f'{names(planned["types"])}. That does not need this terminal and survives restarts and a recreated '
                'container; if the service is stopped at that time, it happens when it starts, before anybody can sign '
                'in. Earlier: electerm-captcha --restore-captcha',
            ),
        )
    elif not recovery and args.action != 'restore-captcha':
        plan.note(
            'safety',
            '撤销这次更改：electerm-captcha --restore-captcha / '
            'to take this change back: electerm-captcha --restore-captcha',
        )
    if recovery and change.get('state') == 'active' and change.get('expiresAt'):
        plan.note(
            'caution',
            lang.t(
                f'进行中的临时更改随之结束，{names(change["providers"])} 不会再自动恢复',
                f'the temporary change in force ends with this: {names(change["providers"])} will not come back by itself',
            ),
        )
    for provider in planned.get('left') or ():
        plan.note(
            'caution',
            lang.t(
                f'{name(provider)} 的凭据在此期间已被移除，无法恢复启用',
                f'{name(provider)} is not switched on again: its credentials were removed meanwhile',
            ),
        )
    for found in planned.get('blocked') or ():
        plan.note(
            'caution',
            lang.t(
                f'{name(found["provider"])} 目前无法使用（{shortcoming(found)}），恢复后可能挡住登录',
                f'{name(found["provider"])} cannot be used now ({shortcoming(found)}) and may keep everybody out',
            ),
        )


def caution_health(plan, target, after):
    """What the running service knows about the ones that would be left."""
    seen = {t: s for t, s in health(target).items() if t in after and s in FAILING}
    listed = lang.t('；', '; ').join(
        f'{name(t)}{lang.t("：", ": ")}{lang.t(*FAILING[s])}' for t, s in seen.items()
    )
    common.require(
        len(seen) < len(after),
        lang.t(
            f'更改后没有任何可用的验证码（{listed}），已拒绝，未做任何更改',
            f'No working CAPTCHA would be left ({listed}); refused, nothing was changed',
        ),
    )
    if seen:
        plan.note(
            'caution',
            lang.t(f'服务监控显示：{listed}', f'the monitor of the service reports: {listed}'),
        )


def run(args):
    import host_actions

    report.stage('requirements')
    target = host_actions.located(args)
    host_actions.installed(target)
    common.require(
        target.service if target.kind == 'docker' else target.unit,
        'Cannot determine the service of this deployment',
    )
    recovery, restoring = args.action == 'recover-captcha', args.action == 'restore-captcha'
    script = script_of(target, recovery)
    problem = backups.unavailable(target)
    common.require(not problem, problem)
    request = request_of(args)
    planned = script.plan(target, request)
    types = planned['types']

    plan = consent.Plan(TITLES[args.action])
    item = host_actions.describe_target(plan, target)
    shown = names(types) if types else lang.t('无效的配置', 'an invalid setting')
    if types == []:
        shown = lang.t('无', 'none')
    plan.note('detected', lang.t('当前登录验证码：', 'Sign-in CAPTCHA now: ') + shown)
    if planned.get('nothing'):
        plan.note('detected', NOTHING[planned['nothing']])
        change = planned.get('change') or {}
        if change.get('state') == 'active' and change.get('expiresAt'):
            plan.note('detected', lang.t('临时更改：', 'Temporary change: ') + ends(change))
        consent.accept(plan, args.yes)
        report.record('kept', '登录验证码 / Sign-in CAPTCHA', shown)
        return True
    after = planned['after']
    if not recovery and not restoring:
        caution_health(plan, target, after)
    describe_change(plan, args, target, planned)
    plan.note(
        'preserve',
        '登录密码、二次验证、恢复码、白名单、限流及其他全部设置；其他部署 / '
        'the password, the second factor, recovery codes, the allowlist, limits and every other setting; other deployments',
    )
    if recovery:
        plan.note(
            'caution',
            'ALTCHA 不依赖外部平台，但防自动化能力弱于商业验证码，请在修复原平台后换回 / '
            'ALTCHA depends on nobody else, but stops automated sign-ins less well than a commercial CAPTCHA; '
            'switch back once the original one works',
        )
    elif any(t not in LOCAL for t in planned.get('added') or ()):
        plan.note(
            'caution',
            '只检查了已保存的配置，没有向平台发起验证；能否通过请在浏览器中确认 / '
            'only the saved configuration was checked and the provider was not asked; see in a browser that it can be passed',
        )
    plan.note(
        'restart',
        (target.service or target.unit)
        + ' · '
        + lang.t(
            '重启一次，期间无法登录；所有登录会话都会结束',
            'restarted once, sign-in is unavailable meanwhile; every session is signed out',
        ),
    )
    plan.note(
        'safety',
        '先自动备份安全设置；任何一步失败都会恢复原验证码并重新验证 / '
        'the security settings are backed up first; if any step fails, the previous CAPTCHA is put back and checked',
    )
    if not consent.accept(plan, args.yes):
        return False
    facts = {'path': str(target.path), 'revision': planned['revision'], 'types': after}
    common.require(consent.approved('login-captcha', facts, lambda p: None), 'Not approved')
    before = results.snapshot(target)
    progress.endure()
    undone = []
    watched = results.watched(target, before, also=lambda: all(undone))
    with watched, host_actions.locked(target):
        report.stage('backup')
        reason = 'before-captcha-recovery' if recovery else 'before-captcha-change'
        made = backups.create(target, reason, copy_extension=False)
        backups.settings_only(target, made['id'])
        report.stage('switch')
        report.touched()
        changed = None
        try:
            changed = script.confirm(target, request, planned)
            restart(target)
            report.stage('verify')
            proof = verify(target, changed['revision'], after, item)
            # A recovery is the way out: it is not taken back for want of an
            # address to look at it from.
            common.require(
                proof or recovery, 'The CAPTCHAs in force could not be checked after the change'
            )
        except BaseException as exc:
            # A refusal wrote nothing. Cut off, it may have.
            if changed or isinstance(exc, NoAnswer) or not isinstance(exc, common.InstallError):
                undone.append(False)
                undone[0] = undo(target, script, planned['revision'] + 1, types or [], made, item)
            raise
    finish(target, args, planned, changed, proof, made)
    return True


def finish(target, args, planned, changed, proof, made):
    recovery = args.action == 'recover-captcha'
    report.record('done', '登录验证码 / Sign-in CAPTCHA', names(planned['after']))
    report.record(
        *{
            'page': ('done', '登录页检查 / Check of the sign-in page', '实际要求的验证码与计划一致 / it asks for exactly these'),
            'service': (
                'done',
                '生效策略检查 / Check of the policy in force',
                '服务自身报告的策略与计划一致；登录页无法从本机访问 / '
                'the service itself reports exactly these; the sign-in page cannot be asked from here',
            ),
            None: (
                'skipped',
                '登录页检查 / Check of the sign-in page',
                '无法从本机访问登录接口，请在浏览器中确认 / the sign-in cannot be asked from here; look at it in a browser',
            ),
        }[proof]
    )  # fmt: skip
    report.record('done', '自动备份 / Automatic backup', made['id'])
    backups.prune(target)
    change = changed.get('change') or {}
    if change.get('state') == 'active' and change.get('expiresAt'):
        report.fact('临时更改 / Temporary change', ends(change))
    login, console = results.urls(target, None, results.public_origin(target))
    report.fact('登录地址 / Sign-in address', login)
    report.fact('安全控制台 / Security console', console)
    if recovery:
        report.finish(
            lang.t(
                '下一步：用原来的密码（以及已启用的二次验证）和新的验证码登录，在安全控制台“人机验证”页修正并测试原平台后再换回。',
                'Next: sign in with the same password (and second factor, if one is on) and the new CAPTCHA. Correct and test '
                "the original provider on the console's CAPTCHA page, then switch back.",
            )
        )


def undo(target, script, revision, types, made, item):
    """Back to the settings before the change, loaded again. Returns whether
    those CAPTCHAs were seen to be in force again, and says so."""
    messages.say('Putting the previous sign-in CAPTCHA back...', flush=True)
    proof = None
    try:
        try:
            script.undo(target, revision)
        except NoAnswer:
            # A container that does not start runs no script. Nobody can have
            # saved anything since: the backup made a moment ago is the state.
            service = restore.Service(target)
            service.stop()
            restore.replace_settings(target, backups.store(target) / made['id'] / 'settings')
        except common.InstallError as exc:
            # Nothing of this change was written, or the settings were changed
            # again: neither is put back.
            messages.say(messages.explain(exc), flush=True)
        restart(target)
        proof = verify(target, None, types, item) if types else None
    except (common.InstallError, OSError, subprocess.SubprocessError) as exc:
        messages.say(messages.explain(exc), flush=True)
    if proof:
        report.record(
            'done',
            '原来的登录验证码已重新生效 / The previous sign-in CAPTCHAs are in force again',
            names(types),
        )
    else:
        report.record(
            'failed',
            '原来的登录验证码 / The previous sign-in CAPTCHAs',
            '无法确认是否生效；请运行 electerm-captcha --captcha-status / '
            'not confirmed to be in force; run electerm-captcha --captcha-status',
        )
    return bool(proof)
