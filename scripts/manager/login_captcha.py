"""Another sign-in CAPTCHA, from the host, when nobody can pass the one in use.

The console that changes the CAPTCHA is behind the sign-in it protects. The
administrator of the host, who can already stop, restore or remove the
deployment, replaces what cannot be passed by a CAPTCHA this server makes and
checks itself (ALTCHA). Only that one setting changes: password, second
factor, recovery codes, the stored keys of every provider and all other
settings stay, and so do other deployments. There is no way to switch the
CAPTCHA off here, and no way in over the network.

The extension's own scripts/login-captcha.js reads and changes the settings,
as the user the service runs as.
"""

import http.client
import json
import subprocess

from . import (
    backups,
    common,
    compose_registration,
    consent,
    lang,
    messages,
    report,
    restore,
    results,
)

SCRIPT = 'scripts/login-captcha.js'
# Made and checked by this server; nothing outside it can break them.
LOCAL = ('altcha', 'image', 'slider')
NAMES = {
    'altcha': 'ALTCHA 工作量证明 / ALTCHA proof of work',
    'image': '字符验证码 / Character CAPTCHA',
    'slider': '旧版滑块 / Legacy slider',
    'tianai': '天爱验证码 / Tianai CAPTCHA',
    'tencent': '腾讯云验证码 / Tencent Cloud CAPTCHA',
    'geetest': '极验四代验证码 / GeeTest GT4',
    'turnstile': 'Cloudflare Turnstile',
    'hcaptcha': 'hCaptcha',
    'recaptcha': 'Google reCAPTCHA',
}
ERRORS = {
    'no-settings': 'The security settings directory was not found',
    'settings-unreadable': 'The security database cannot be decrypted with its key',
    'settings-changed': 'The security settings changed meanwhile; run this again',
    'self-test-failed': 'The replacement CAPTCHA did not pass its own test; nothing was changed',
}


def names(types):
    return lang.t('、', ', ').join(lang.pick(NAMES.get(t, t)) for t in types)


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
        raise common.InstallError(
            'The sign-in CAPTCHA could not be read; is the service running?'
        ) from None
    if 'error' in answer:
        raise common.InstallError(ERRORS.get(answer['error'], 'Request refused'))
    return answer


def replacement(types, works, unusable=None):
    """The CAPTCHAs afterwards: those of this server that pass their own test,
    and ALTCHA. unusable: replace only these instead of everything that
    depends on somebody else."""
    gone = [
        t for t in types if (t in unusable if unusable else t not in LOCAL) or works.get(t) is False
    ]
    kept = [t for t in types if t not in gone]
    # What stays must be known to work, or nobody gets in afterwards either.
    return kept if kept and not gone else [*(t for t in kept if t != 'altcha'), 'altcha'], gone


def served(target):
    """The CAPTCHAs a visitor of the sign-in page gets now, or None when it
    cannot be asked from here."""
    listener = target.listener()
    if not listener:
        return None
    address, port, base = listener
    authority = f'[{address}]:{port}' if ':' in address else f'{address}:{port}'
    headers = {'Content-Type': 'application/json', 'Host': authority}
    headers['Origin'] = results.public_origin(target) or 'http://' + authority
    conn = http.client.HTTPConnection(address, port, timeout=10)
    try:
        conn.request('POST', base + '/api/login/challenge', '{"browser":true}', headers)
        response = conn.getresponse()
        if response.status != 200:
            return None
        data = json.loads(response.read(1024 * 1024))
        return [part.get('type') for part in data.get('challenges') or [data]]
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return None
    finally:
        conn.close()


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


def run(args):
    import host_actions

    report.stage('requirements')
    target = host_actions.located(args)
    host_actions.installed(target)
    common.require(
        target.service if target.kind == 'docker' else target.unit,
        'Cannot determine the service of this deployment',
    )
    common.require(
        (target.destination / SCRIPT).is_file(),
        'The installed release cannot do this yet; upgrade CAPTCHA Plus first',
    )
    problem = backups.unavailable(target)
    common.require(not problem, problem)
    now = call(target, 'inspect')
    types, works = now['types'], now['works']
    unusable = list(dict.fromkeys(args.replace or ()))
    common.require(
        all(t in (types or ()) for t in unusable), 'Not a CAPTCHA of the sign-in of this deployment'
    )
    common.require(types != [], 'The sign-in has no CAPTCHA; there is nothing to replace')
    after, gone = replacement(types or [], works, unusable)
    common.require(works.get('altcha'), ERRORS['self-test-failed'])

    plan = consent.Plan('执行计划：更换登录验证码 / Execution plan: replace the sign-in CAPTCHA')
    host_actions.describe_target(plan, target)
    shown = names(types) if types else lang.t('无效的配置', 'an invalid setting')
    plan.note('detected', lang.t('当前登录验证码：', 'Sign-in CAPTCHA now: ') + shown)
    if types is not None and set(after) == set(types):
        plan.note(
            'detected',
            '这些验证码均由本服务器生成并通过自检，无需更换 / '
            'this server makes all of them itself and they pass their test; there is nothing to replace',
        )
        consent.accept(plan, args.yes)
        report.record('kept', '登录验证码 / Sign-in CAPTCHA', names(types))
        return True
    facts = {'path': str(target.path), 'revision': now['revision'], 'types': after}
    plan.need(
        'login-captcha',
        facts,
        'migrate',
        lang.t('登录验证码改为：', 'the sign-in CAPTCHA becomes: ')
        + names(after)
        + lang.t('（已通过自检）', ' (passed its test)'),
    )
    if gone:
        plan.note(
            'remove',
            names(gone)
            + lang.t(
                '：不再用于登录；已保存的密钥保留，修复后可在安全控制台重新启用',
                ': no longer asked for at sign-in; the saved keys stay, and the console can switch it on again once it works',
            ),
        )
    plan.note(
        'preserve',
        '登录密码、二次验证、恢复码、白名单、限流及其他全部设置；其他部署 / '
        'the password, the second factor, recovery codes, the allowlist, limits and every other setting; other deployments',
    )
    plan.note(
        'caution',
        'ALTCHA 不依赖外部平台，但防自动化能力弱于商业验证码，请在修复原平台后换回 / '
        'ALTCHA depends on nobody else, but stops automated sign-ins less well than a commercial CAPTCHA; '
        'switch back once the original one works',
    )
    plan.note(
        'restart',
        (target.service or target.unit)
        + ' · '
        + lang.t('重启一次；所有登录会话都会结束', 'restarted once; every session is signed out'),
    )
    plan.note(
        'safety',
        '先自动备份安全设置；任何一步失败都会恢复原验证码并重新验证 / '
        'the security settings are backed up first; if any step fails, the previous CAPTCHA is put back and checked',
    )
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('login-captcha', facts, lambda p: None), 'Not approved')
    before = results.snapshot(target)
    with results.watched(target, before), host_actions.locked(target):
        report.stage('backup')
        made = backups.create(target, 'before-captcha-recovery', copy_extension=False)
        backups.settings_only(target, made['id'])
        report.stage('switch')
        report.touched()
        changed = call(
            target, 'switch', '--revision', str(now['revision']), '--types', ','.join(after)
        )
        try:
            restart(target)
            report.stage('verify')
            found = served(target)
            common.require(
                found is None or sorted(found) == sorted(after),
                'The sign-in page does not offer the new CAPTCHA',
            )
        except BaseException:
            undo(target, changed['revision'])
            raise
    report.record('done', '登录验证码 / Sign-in CAPTCHA', names(after))
    if found is None:
        report.record(
            'skipped',
            '登录页检查 / Check of the sign-in page',
            '无法从本机访问登录接口，请在浏览器中确认 / the sign-in cannot be asked from here; look at it in a browser',
        )
    report.record('done', '自动备份 / Automatic backup', made['id'])
    login, console = results.urls(target, None, results.public_origin(target))
    report.fact('登录地址 / Sign-in address', login)
    report.fact('安全控制台 / Security console', console)
    report.finish(
        lang.t(
            '下一步：用原来的密码（以及已启用的二次验证）和新的验证码登录，在安全控制台“人机验证”页修正并测试原平台后再换回。',
            'Next: sign in with the same password (and second factor, if one is on) and the new CAPTCHA. Correct and test '
            "the original provider on the console's CAPTCHA page, then switch back.",
        )
    )
    return True


def undo(target, revision):
    """Back to the settings before the switch, loaded again. Whether that
    worked is what the inspection after a failure reports."""
    messages.say('Putting the previous sign-in CAPTCHA back...', flush=True)
    try:
        call(target, 'undo', '--revision', str(revision))
    finally:
        restart(target)
