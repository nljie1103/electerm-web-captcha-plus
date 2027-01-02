"""The comprehensive health and security check: read-only, evidence only.

Every line says what was looked at. Three things are kept apart:

  configured   the settings are complete
  healthy      the provider's own service answered a probe of the monitor
  verified     a real sign-in passed with the settings in force now

A probe never counts as a verification, and a provider nobody has signed in
with is "not tested". Nothing is started, woken, restarted or changed; the
one active test (the proxy, end to end) is Detect and Verify's.
"""

import contextlib
import ipaddress
import os
import subprocess
import time

from . import (
    captcha_diagnosis,
    components,
    compose_registration,
    docker_host,
    limits_status,
    nginx_sites,
    overview,
    persistence,
    signature,
    status,
)
from .target import READ_ERRORS

# isort: split
from proxy_repair import near_misses

SECTIONS = {
    'core': ('核心服务', 'Core Services'),
    'components': ('组件与授权', 'Components and Authorization'),
    'network': ('网络安全', 'Network Security'),
    'captcha': ('验证码与二次验证', 'CAPTCHA and MFA'),
    'limits': ('限流与资源保护', 'Rate Limits and Resource Protection'),
}
PROVIDERS = {
    'tencent': ('腾讯云验证码', 'Tencent Cloud CAPTCHA'),
    'geetest': ('极验', 'GeeTest'),
    'turnstile': ('Cloudflare Turnstile', 'Cloudflare Turnstile'),
    'hcaptcha': ('hCaptcha', 'hCaptcha'),
    'recaptcha': ('Google reCAPTCHA', 'Google reCAPTCHA'),
    'tianai': ('天爱验证码', 'Tianai CAPTCHA'),
    'altcha': ('ALTCHA', 'ALTCHA'),
    'image': ('图形字符验证码', 'Character CAPTCHA'),
    'slider': ('本地滑块验证码', 'Local slider CAPTCHA'),
}
# The health monitor's state of a provider (captcha/health.js). A healthy
# probe says that the vendor's service answers, nothing about a visitor.
PROBES = {
    'HEALTHY': ('ok', '探测正常（不等于真实验证）', 'probe healthy (not a real verification)'),
    'REACHABLE': (
        'ok',
        '可连接，核验功能无法确认',
        'reachable, its verification cannot be checked',
    ),
    'SLEEPING': ('ok', '空闲休眠', 'idle'),
    'STARTING': ('ok', '正在启动', 'starting'),
    'UNKNOWN': ('ok', '尚未探测', 'not probed yet'),
    'DEGRADED': ('warn', '探测偶有失败', 'some probes fail'),
    'RECOVERING': ('warn', '正在从故障恢复', 'recovering from an outage'),
    'UNAVAILABLE': ('error', '平台不可用', 'provider unavailable'),
    'CONFIG_ERROR': ('error', '配置被平台拒绝', 'configuration refused by the provider'),
    'RESTRICTED': ('error', '当前部署目录不支持', 'not supported in this deployment directory'),
}
COMMERCIAL = ('tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha')


# components.runtime_fault: the cause and what puts it right.
RUNTIME_FAULTS = {
    None: (
        '文件缺失或被修改，请执行“安装或修复”',
        'files missing or changed; use Install or Repair',
    ),
    'unrecorded': (
        'Java 的完整性记录缺失或损坏，无法核对其文件；请执行“安装或修复”，它只会用已验证的安装包重建 Java 运行时',
        'the integrity record of the Java files is missing or damaged, so they cannot be checked; use Install or '
        'Repair: it builds only the Java runtime again from the verified archive',
    ),
    'wrong-owner': (
        '属于其他用户，服务无法使用；请执行“安装或修复”，它会用已验证的安装包重建运行时，不改动其他文件的所有者',
        'belongs to another user, so the service cannot use it; use Install or Repair: it builds the '
        'runtime again from the verified archive and changes the owner of nothing else',
    ),
    'permissions': (
        '文件权限已被更改，服务无法使用；请执行“安装或修复”，它会用已验证的安装包重建运行时，不改动其他文件的权限',
        'its permissions were changed, so the service cannot use it; use Install or Repair: it builds '
        'the runtime again from the verified archive and changes the permissions of nothing else',
    ),
    'read-only': (
        '文件缺失或被修改，且此部署位于只读存储上；请先将存储改为可写，或移动部署，再执行“安装或修复”',
        'files missing or changed, and this deployment is on read-only storage; make it writable or '
        'move the deployment first, then use Install or Repair',
    ),
}


class Check:
    """Collects the findings of one run."""

    def __init__(self, ui, target):
        self.ui, self.target = ui, target
        self.rows = []
        self.info = target.container() if target.kind == 'docker' else None
        self.env = self.environment()
        self.state = status.collect(target)
        self.summary = target.settings_summary()
        self.live = self.limits_file()

    def limits_file(self):
        """The running service's own status file while it is fresh, else None."""
        try:
            data = limits_status.read(self.target)
        except READ_ERRORS:
            return None
        age = limits_status.age(data) if isinstance(data, dict) else None
        return data if age is not None and age <= limits_status.STALE_SECONDS else None

    def add(self, section, level, zh, en):
        self.rows.append((section, level, self.ui.t(zh, en)))

    def shown(self, code):
        zh, en, _ = status.STATES.get(code, (code, code, None))
        return zh, en

    def environment(self):
        """The service's settings that matter here, with the proxy trust in force."""
        from . import backups

        env = {}
        with contextlib.suppress(*READ_ERRORS):
            if self.target.kind == 'docker':
                env = docker_host.container_env(self.info) if self.info else {}
            else:
                from proxy_repair import env_file

                env = env_file.parse_env((self.target.path / '.env').read_text())
        with contextlib.suppress(*READ_ERRORS):
            env = {**(backups.proxy_trust(self.target) or {}), **env}
        return env

    # Core ---------------------------------------------------------------

    def core(self):
        s, state, target = 'core', self.state, self.target
        running = state['service'] == 'running'
        self.add(
            s,
            'ok' if running else 'error',
            'Electerm Web 服务：' + self.shown(state['service'])[0],
            'Electerm Web service: ' + self.shown(state['service'])[1],
        )
        answer = state['extension']
        self.add(
            s,
            {'loaded': 'ok', 'not-loaded': 'error'}.get(answer, 'warn'),
            'CAPTCHA Plus 加载：' + self.shown(answer or 'not-installed')[0],
            'CAPTCHA Plus: ' + self.shown(answer or 'not-installed')[1],
        )
        auth = self.env.get('ENABLE_AUTH') in ('1', 'true')
        password = bool((self.env.get('SERVER_PASS') or '').strip())
        if self.env:
            self.add(
                s,
                'ok' if auth and password else 'error',
                '官方账户密码认证：'
                + ('已强制启用' if auth and password else '未启用或未设置密码（ENABLE_AUTH / SERVER_PASS）'),
                'Official password authentication: '
                + ('enforced' if auth and password else 'off or without a password (ENABLE_AUTH / SERVER_PASS)'),
            )  # fmt: skip
        else:
            self.add(
                s,
                'warn',
                '官方账户密码认证：无法读取服务设置',
                'Official password authentication: the service settings cannot be read',
            )
        self.add(
            s,
            'ok' if answer == 'loaded' else 'warn',
            '安全控制台：'
            + ('未登录的访问已被拒绝' if answer == 'loaded' else '未能确认会拒绝未登录的访问'),
            'Security console: '
            + (
                'requests without a session are refused'
                if answer == 'loaded'
                else 'could not confirm that requests without a session are refused'
            ),
        )
        self.database()
        self.registration()
        if state['listener'] is None and target.kind == 'docker':
            self.add(s, 'warn', '没有发布到宿主的端口', 'No port is published on the host')

    def database(self):
        summary = self.summary
        if summary is None:
            self.add(
                'core',
                'warn',
                '安全数据库：无法检查（服务未运行、权限不足，或扩展早于 v0.14.2）',
                'Security database: could not be checked (service not running, no permission, or a release before v0.14.2)',
            )
        elif not summary.get('present'):
            self.add(
                'core',
                'warn',
                '安全数据库：尚未创建（还没有保存过安全设置）',
                'Security database: not created yet (no security settings were ever saved)',
            )
        elif not summary.get('paired'):
            self.add(
                'core',
                'error',
                '安全数据库：已损坏，或密钥不匹配；请从备份恢复',
                'Security database: damaged, or its key does not belong to it; restore a backup',
            )
        else:
            self.add(
                'core',
                'ok',
                f'安全数据库：完整，可用其密钥解密（修订 {summary["revision"]}）',
                f'Security database: intact and decrypted with its key (revision {summary["revision"]})',
            )

    def registration(self):
        target, s = self.target, 'core'
        try:
            if target.kind == 'docker':
                state, _ = compose_registration.status(target.path, target.home)
                self.add(
                    s,
                    {'registered': 'ok', 'absent': 'error'}.get(state, 'warn'),
                    {
                        'registered': '部署注册：已写入部署文件，重建后仍会加载',
                        'absent': '部署注册：部署文件中没有 CAPTCHA Plus，按它重建的容器不会加载',
                    }.get(state, '部署注册：部署文件中 CAPTCHA Plus 的行被修改过'),
                    {
                        'registered': 'Registration: in the deployment file; recreations keep it',
                        'absent': 'Registration: missing from the deployment file; containers recreated from it run without CAPTCHA Plus',
                    }.get(state, 'Registration: the CAPTCHA Plus lines in the deployment file were edited'),
                )  # fmt: skip
                service = self.state['host_service']
                agent = (self.state['service_name'] or '').startswith('captcha-plus-agent-')
                good = agent and service == 'running'
                self.add(
                    s,
                    'ok' if good else 'warn',
                    '持久化保护（宿主代理）：' + ('运行中' if good else '未运行；面板改写部署文件后不会自动恢复'),
                    'Persistence protection (host agent): '
                    + ('running' if good else 'not running; a panel rewrite would not be repaired'),
                )  # fmt: skip
                return
            ok = (target.path / 'config.js').is_file()
            self.add(
                s,
                'ok' if ok else 'error',
                '部署注册：' + ('已写入宿主 config.js' if ok else '宿主 config.js 中没有 CAPTCHA Plus'),
                'Registration: ' + ('in the host config.js' if ok else 'missing from the host config.js'),
            )  # fmt: skip
            if not target.unit:
                self.add(
                    s,
                    'warn',
                    '持久化保护：没有 systemd 服务，因此没有启动检查',
                    'Persistence protection: no systemd service, so there is no startup guard',
                )
                return
            guard = persistence.state(target.unit, target.path, target.destination)
            self.add(
                s,
                'ok' if guard == 'current' else 'warn',
                '持久化保护（启动检查）：'
                + {'current': '已安装，没有 CAPTCHA Plus 不会启动', 'stale': '需要更新，请运行升级'}.get(guard, '未安装，请运行升级'),
                'Persistence protection (startup guard): '
                + {'current': 'installed; the service never starts without CAPTCHA Plus', 'stale': 'outdated; run the upgrade'}.get(guard, 'not installed; run the upgrade'),
            )  # fmt: skip
        except READ_ERRORS:
            self.add(s, 'warn', '部署注册：无法读取', 'Registration: cannot be read')

    # Components -----------------------------------------------------------

    def components(self):
        s, state, target = 'components', self.state, self.target
        if state['tianai'] == 'not-installed':
            self.add(s, 'info', '天爱运行时：未安装', 'Tianai runtime: not installed')
        elif state['tianai'] in components.UNUSABLE:
            self.unusable_runtime(s)
        elif state['tianai'] == 'extension-damaged':
            # The Java runtime is not judged: another one would not help.
            fault = components.service_fault(target.destination) or 'service-changed'
            what, remedy = components.service_text(fault)
            self.add(
                s,
                'error',
                what[0] + '。' + remedy[0],
                what[1][:1].upper() + what[1][1:] + '. ' + remedy[1],
            )
        else:
            whole = components.runtime_state(target.destination, deep=True) == 'installed'
            fault = None if whole else components.runtime_fault(target.destination)
            zh, en = ('文件完整', 'files intact') if whole else RUNTIME_FAULTS[fault]
            self.add(s, 'ok' if whole else 'error', '天爱运行时：' + zh, 'Tianai runtime: ' + en)
            self.add(
                s,
                'ok' if state['tianai'] in ('running', 'sleeping') else 'info',
                '天爱服务：' + self.shown(state['tianai'])[0],
                'Tianai service: ' + self.shown(state['tianai'])[1],
            )
        self.add(
            s,
            'warn' if state['update'] == 'unknown' else 'info',
            '在线更新授权：' + self.shown(state['update'])[0],
            'Online update permission: ' + self.shown(state['update'])[1],
        )
        service = state['host_service']
        self.add(
            s,
            {'running': 'ok', 'absent': 'info'}.get(service, 'warn'),
            '宿主服务：' + ('未安装' if service == 'absent' else self.shown(service)[0]),
            'Host service: ' + ('not installed' if service == 'absent' else self.shown(service)[1]),
        )
        key = signature.RELEASE_KEYS[-1][0]
        self.add(
            s,
            'ok',
            '发布签名校验：启用，信任的密钥 ' + signature.fingerprint(key),
            'Release signature verification: on, trusted key ' + signature.fingerprint(key),
        )
        helper = state['helper']
        self.add(
            s,
            {'current': 'ok', 'not-installed': 'info', 'modified': 'error', 'damaged': 'error'}.get(
                helper, 'warn'
            ),
            'Nginx 修复器：' + self.shown(helper)[0],
            'Nginx repair helper: ' + self.shown(helper)[1],
        )
        self.add(
            s,
            'warn' if state['repair'] in ('expired', 'consumed', 'unknown') else 'info',
            '网页一键修复授权：' + self.shown(state['repair'])[0],
            'Console repair permission: ' + self.shown(state['repair'])[1],
        )

    def unusable_runtime(self, section):
        """The private runtime where the deployment's directory rules it out:
        information, not a fault, and no repair is suggested. (A sign-in that
        requires it all the same is judged with the CAPTCHAs.)"""
        record = components.place(self.target.destination)
        fact, reason = components.unsupported_text(record)
        level = 'info' if self.state['tianai'] == 'unsupported' else 'warn'
        self.add(
            section,
            level,
            '天爱运行时：' + fact[0] + reason[0],
            'Tianai runtime: ' + fact[1] + ' ' + reason[1],
        )
        if components.runtime_files(self.target.destination):
            self.add(
                section,
                'info',
                '天爱运行时：磁盘上有未使用的运行时文件，不影响使用',
                'Tianai runtime: unused runtime files are on the disk; they do no harm',
            )

    # Network ----------------------------------------------------------------

    def nginx(self, s):
        """Nginx itself, and the sites in front of this deployment, as far as
        this user can see them. What cannot be seen is said to be unknown."""
        found = self.nginx_found = nginx_sites.presence()
        at = found['binary'] or ''
        level, zh, en = {
            'running': ('ok', f'Nginx：正在运行 {at}', f'Nginx: running {at}'),
            'stopped': (
                'warn',
                f'Nginx：已安装但没有运行（{at}）；域名暂时无法访问，请启动 Nginx',
                f'Nginx: installed but not running ({at}); its sites cannot be reached until it is started',
            ),
            'inaccessible': (
                'info',
                'Nginx：此主机上有 Nginx，但当前用户无权查看其状态；需要时用 sudo electerm-captcha doctor 检查',
                'Nginx: there is one on this host, but this user may not look at it; use sudo electerm-captcha doctor if you need to',
            ),
            'absent': (
                'info',
                'Nginx：没有找到（已检查系统目录、面板目录与运行中的进程）',
                'Nginx: not found (system and panel directories and the running processes were checked)',
            ),
        }[found['state']]
        self.add(s, level, zh.rstrip(), en.rstrip())
        state = self.state
        if found['state'] == 'running' and state.get('nginx') == 'unreadable':
            recorded = state.get('recorded_domains')
            self.add(
                s,
                'info',
                '站点：当前用户无法读取 Nginx 配置，未核对转发'
                + (f'；部署中的记录为 {", ".join(recorded)}' if recorded else ''),
                'Sites: this user cannot read the Nginx configuration, so the route is not verified'
                + (f'; the deployment has {", ".join(recorded)} on record' if recorded else ''),
            )
        for miss in state.get('other_sites') or ():
            (zh, en), (zh_do, en_do) = near_misses.KINDS[miss['kind']]
            self.add(
                s,
                'warn',
                f'{near_misses.label(miss)}：{zh}（{miss["place"]}）。{zh_do}',
                f'{near_misses.label(miss)}: {en} ({miss["place"]}). To change that: {en_do}',
            )

    def network(self):
        s, target, env = 'network', self.target, self.env
        self.nginx(s)
        exposed = None
        if target.kind == 'docker' and self.info:
            ports = ((self.info.get('NetworkSettings') or {}).get('Ports') or {}).values()
            hosts = {b.get('HostIp') or '0.0.0.0' for bindings in ports for b in bindings or []}
            exposed = any(not ipaddress.ip_address(h).is_loopback for h in hosts)
        own = (
            target.kind == 'source'
            or (self.info or {}).get('HostConfig', {}).get('NetworkMode') == 'host'
        )
        if own:
            # On this host itself: where it listens, or without HOST every interface.
            exposed = overview.exposed(self.state['backend'])
        if exposed is None:
            self.add(s, 'warn', '后端端口：无法确认', 'Backend port: could not be determined')
        else:
            self.add(
                s,
                'warn' if exposed else 'ok',
                '后端端口：'
                + (
                    '在非本机地址上监听，访客可能绕过 Nginx 与 HTTPS；请只发布在 127.0.0.1'
                    if exposed
                    else '只在本机地址上监听'
                ),
                'Backend port: '
                + (
                    'reachable on other addresses, so visitors may bypass Nginx and HTTPS; publish it on 127.0.0.1 only'
                    if exposed
                    else 'listening on loopback only'
                ),
            )
        source = env.get('PLUS_LOGIN_IP_SOURCE') or 'disabled'
        peers = [p for p in (env.get('PLUS_TRUSTED_PROXY_IPS') or '').split(',') if p]
        proof = bool(env.get('PLUS_TRUSTED_PROXY_TOKEN'))
        if source == 'trusted-proxy':
            wide = any('/' in p for p in peers)
            self.add(
                s,
                'error' if wide else 'ok',
                '可信代理：' + ('信任了整个网段，必须改为确切地址' if wide else '只信任确切地址 ' + ', '.join(peers)),
                'Trusted proxy: '
                + ('a whole network is trusted; name exact addresses' if wide else 'exact addresses only: ' + ', '.join(peers)),
            )  # fmt: skip
            self.add(
                s,
                'ok' if proof else 'error',
                '私有代理证明：' + ('必需，伪造的转发头不会被采信' if proof else '缺失，本机进程可伪造来源地址'),
                'Private proxy proof: '
                + ('required; forged forwarding headers are ignored' if proof else 'missing; a local process could forge the client address'),
            )  # fmt: skip
        else:
            self.add(
                s,
                'ok',
                '转发头：全部忽略，无法被伪造' + ('（直连模式）' if source == 'direct' else ''),
                'Forwarding headers: all ignored, so none can be forged'
                + (' (direct mode)' if source == 'direct' else ''),
            )
        state = self.state['real_ip']
        text = [status.real_ip_text(overview.Plain(name), self.state) for name in ('zh', 'en')]
        self.add(
            s,
            {
                'verified': 'ok',
                'failed': 'error',
                'stale': 'error',
                'direct': 'ok',
                'not-configured': 'info',
            }.get(state, 'warn'),
            '真实访客 IP：' + text[0],
            'Real client IP: ' + text[1],
        )
        advice = status.advice(self.state)
        if state == 'configured' and not advice:
            advice = [('check', '可用“检测与验证”验证。', 'Use Detect and Verify.')]
        for kind, zh, en in advice:
            more = status.IN_TERMINAL if kind == 'repair' else ('', '')
            self.add(s, 'error' if kind == 'repair' else 'warn', zh + more[0], en + more[1])
        if self.summary and self.summary.get('whitelist'):
            trusted = state in ('verified', 'partial', 'direct')
            self.add(
                s,
                'ok' if trusted else 'warn',
                'IP 白名单：已启用，只免除验证码与二次验证，账户密码始终需要'
                + ('' if trusted else '；真实 IP 尚未验证'),
                'IP whitelist: on; it skips only the CAPTCHA and second factor, never the password'
                + ('' if trusted else '; the real client IP is not verified'),
            )

    # CAPTCHA and MFA ----------------------------------------------------------

    def captcha(self):
        s, summary = 'captcha', self.summary
        if not summary or (summary.get('present') and not summary.get('paired')):
            self.add(
                s,
                'warn',
                '无法读取验证码与二次验证的配置，未作判断',
                'The CAPTCHA and MFA configuration could not be read; nothing is assumed',
            )
            return
        types = summary['captcha']['types']
        if not types:
            self.add(
                s,
                'warn',
                '警告：没有配置必需的登录验证码，登录只需要账户密码。请在安全控制台中选择并测试一种验证方式',
                'WARNING: no required sign-in CAPTCHA is configured; sign-in needs only the account password. Choose and test one in the security console',
            )
        change = summary.get('temporaryCaptchaChange')
        if change:
            until = status.when(change['expiresAt'] / 1000)
            off = [PROVIDERS[p] for p in change['providers'] if p in PROVIDERS]
            self.add(
                s,
                'warn',
                f'临时更改：{"、".join(p[0] for p in off)} 已停用，{until} 自动恢复；提前恢复：electerm-captcha --restore-captcha',
                f'Temporary change: {", ".join(p[1] for p in off)} switched off until {until}, then on again by itself; '
                'earlier: electerm-captcha --restore-captcha',
            )
        login = summary.get('login')
        for name, label in PROVIDERS.items():
            self.provider(name, label, name in types, login)
        if any(name in COMMERCIAL or name == 'tianai' for name in types):
            self.add(
                s,
                'info',
                '若登录验证码无法通过，请在宿主运行 electerm-captcha recover-captcha，改用本服务器自带的 ALTCHA（密码与二次验证不变）',
                "If nobody can pass the sign-in CAPTCHA, run electerm-captcha recover-captcha on this host to use the server's own "
                'ALTCHA instead (password and second factor stay)',
            )
        if types:
            fallback = summary['failover']
            self.add(
                s,
                'info',
                '备用验证码：' + ('已启用，仅在平台确认故障时替换' if fallback else '未启用'),
                'Fallback CAPTCHA: '
                + ('on, only for a confirmed provider outage' if fallback else 'off'),
            )
        mfa = summary.get('mfa')
        if mfa:
            for key, ready, zh, en in (
                ('email', mfa['emailReady'], '邮箱验证码', 'Email code'),
                ('totp', mfa['totpReady'], '身份验证器（TOTP）', 'Authenticator (TOTP)'),
            ):
                on = mfa[key]
                self.add(
                    s,
                    'error' if on and not ready else 'ok' if on else 'info',
                    f'{zh}：' + (('已启用' if ready else '已启用但配置不完整') if on else ('已配置，未启用' if ready else '未启用')),
                    f'{en}: ' + (('enabled' if ready else 'enabled but incomplete') if on else ('configured, not enabled' if ready else 'disabled')),
                )  # fmt: skip
            if mfa['totp'] and not mfa['recoveryCodes']:
                self.add(
                    s,
                    'warn',
                    '没有剩余的恢复代码；丢失身份验证器后将无法登录',
                    'No recovery codes are left; losing the authenticator would lock you out',
                )
        if login:
            at = status.when(login['at'] / 1000)
            self.add(
                s,
                'ok' if login['current'] else 'info',
                f'最近一次完整登录：{at}'
                + ('，使用当前设置' if login['current'] else '，当时的设置与现在不同'),
                f'Last complete sign-in: {at}'
                + (
                    ', with the settings in force now'
                    if login['current']
                    else ', with settings that have changed since'
                ),
            )
        elif summary.get('present'):
            self.add(
                s,
                'info',
                '没有完整登录的记录：当前验证方式未经真实登录验证',
                'No complete sign-in is on record: the current methods were not proved by a real sign-in',
            )

    def provider(self, name, label, enabled, login):
        """One provider: configured, enabled, healthy and verified are separate facts."""
        s, summary = 'captcha', self.summary
        configured = (summary.get('providers') or {}).get(name)
        if not enabled:
            if name in COMMERCIAL and configured in ('configured', 'incomplete'):
                self.add(
                    s,
                    'info',
                    f'{label[0]}：' + ('已配置' if configured == 'configured' else '配置不完整') + '，未启用',
                    f'{label[1]}: ' + ('configured' if configured == 'configured' else 'incomplete') + ', disabled',
                )  # fmt: skip
            return
        zh, en, level = [], [], 'ok'
        if name in COMMERCIAL:
            if configured != 'configured':
                self.add(
                    s,
                    'error',
                    f'{label[0]}：已启用，但凭据不完整',
                    f'{label[1]}: enabled, but its credentials are incomplete',
                )
                return
            zh.append('已配置')
            en.append('configured')
        zh.append('已启用')
        en.append('enabled')
        external = name == 'tianai' and summary['tianai']['external']
        if external:
            zh.append('外部服务')
            en.append('external service')
        elif name == 'tianai' and self.state['tianai'] in components.UNUSABLE:
            # A real risk, unlike the skipped component itself.
            level = 'error'
            zh.append(
                '但当前部署目录无法运行内置天爱，登录可能无法完成；请改用其他验证码（安全控制台，或 recover-captcha）'
            )
            en.append(
                'but the built-in Tianai cannot run in this deployment directory, so sign-in may not be possible; '
                'choose another CAPTCHA (security console, or recover-captcha)'
            )
        elif name == 'tianai' and self.state['tianai'] in ('running', 'sleeping'):
            zh.append(self.shown(self.state['tianai'])[0])
            en.append(self.shown(self.state['tianai'])[1].lower())
        elif name == 'tianai':
            level = 'error'
            own = self.state['tianai'] == 'extension-damaged'
            zh.append(('' if own else '运行时') + self.shown(self.state['tianai'])[0])
            en.append(('' if own else 'runtime ') + self.shown(self.state['tianai'])[1].lower())
        probe = ((self.live or {}).get('providers') or {}).get(name) or {}
        found = PROBES.get(probe.get('state'))
        if found:
            level = found[0] if found[0] != 'ok' else level
            zh.append(found[1])
            en.append(found[2])
        if login and login['current']:
            zh.append('当前设置下有真实登录通过')
            en.append('passed in a real sign-in under the current settings')
        else:
            level = 'warn' if level == 'ok' else level
            zh.append('未经真实登录验证')
            en.append('not tested by a real sign-in')
        found = ((self.live or {}).get('commercial') or {}).get(name)
        advice = captcha_diagnosis.ADVICE.get((found or {}).get('advice'))
        if advice and advice[0] != 'ok':
            level = advice[0] if level != 'error' else level
            zh.append(advice[1])
            en.append(advice[2])
        self.add(s, level, f'{label[0]}：' + '，'.join(zh), f'{label[1]}: ' + ', '.join(en))

    # Limits --------------------------------------------------------------------

    def limits(self):
        s, data = 'limits', self.live
        if data is None:
            self.add(
                s,
                'warn',
                '没有最新的限流状态（服务未运行，或尚未写入）',
                'No current rate-limit status (the service is not running or has not written it yet)',
            )
            return
        self.add(
            s,
            'ok',
            '限流：' + ('已启用' if data.get('enabled') else '仅强制上限'),
            'Rate limiting: ' + ('on' if data.get('enabled') else 'mandatory ceilings only'),
        )
        if data.get('severalProcesses'):
            self.add(s, 'error', *limits_status.SEVERAL)
        left = (data.get('sessions') or {}).get('notEnded')
        if left:
            self.add(
                s,
                'warn',
                f'有 {left} 个登录不符合当前安全策略但尚未能退出，正在重试；如需立即结束，请重启 Electerm Web',
                f'{left} signed-in browser(s) do not meet the policy and could not be signed out yet; this is retried. To end them at once, restart Electerm Web',
            )
        delay = limits_status.HOST_DELAY.get((data.get('hostDelay') or {}).get('mode'))
        if delay:
            self.add(s, *delay)
        if (data.get('pressure') or {}).get('saturated'):
            self.add(
                s,
                'warn',
                '负载较高：签发接近或达到上限',
                'Under pressure: issuance is near or at its limits',
            )

    def run(self):
        for part in (self.core, self.components, self.network, self.captcha, self.limits):
            part()
        return self.rows


def tools(ui):
    """Versions of what the installer uses on this host."""
    out = []
    for name, cmd in (
        ('Docker', ['docker', '--version']),
        ('Compose', ['docker', 'compose', 'version']),
        ('systemd', ['systemctl', '--version']),
        ('Node.js', ['node', '--version']),
    ):
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            text = ((result.stdout or result.stderr).strip().splitlines() or ['-'])[0]
        except (OSError, subprocess.SubprocessError):
            text = ui.t('未找到', 'not found')
        out.append((name, text))
    # Its state and the reason why it may be unknown are in the check itself.
    found = nginx_sites.presence()
    text = found['version'] or {
        'absent': ui.t('未找到', 'not found'),
        'inaccessible': ui.t('当前用户无权查看', 'not visible to this user'),
    }.get(found['state'], ui.t('版本未知', 'version unknown'))
    out.insert(3, ('Nginx', text + (f' ({found["binary"]})' if found['binary'] else '')))
    return out


def show(ui, target):
    """Run the check and write it. Returns (errors, warnings)."""
    ui.title(ui.t('全面健康与安全检查', 'Comprehensive Health and Security Check'))
    ui.write(
        '  '
        + ui.t(
            '只读检查，不会修改配置，也不会唤醒休眠的组件。',
            'Read-only: it changes no configuration and wakes no sleeping component.',
        )
    )
    if target.kind == 'docker' and os.geteuid() != 0:
        ui.warn(
            ui.t(
                '部分项目需要 root 才能读取，将显示为未知。',
                'Some items need root to be read and are shown as unknown.',
            )
        )
    rows = Check(ui, target).run()
    for key, label in SECTIONS.items():
        mine = [(level, text) for section, level, text in rows if section == key]
        if not mine:
            continue
        ui.write('')
        ui.write(ui.paint('1', ui.t(*label)))
        for level, text in mine:
            {'ok': ui.ok, 'warn': ui.warn, 'error': ui.error}.get(
                level, lambda line: ui.write('- ' + line)
            )(text)
    ui.write('')
    ui.write(ui.paint('1', ui.t('环境', 'Environment')))
    ui.write('  ' + status.system())
    for name, text in tools(ui):
        ui.write(f'  {name}: {text}')
    errors = sum(level == 'error' for _, level, _ in rows)
    warned = sum(level == 'warn' for _, level, _ in rows)
    ui.write('')
    ui.write(
        ui.t(
            f'检查完成（{time.strftime("%H:%M:%S")}）：{errors} 个错误，{warned} 个警告。',
            f'Checked ({time.strftime("%H:%M:%S")}): {errors} errors, {warned} warnings.',
        )
    )
    return errors, warned
