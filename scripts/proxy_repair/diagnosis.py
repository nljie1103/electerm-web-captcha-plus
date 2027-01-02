"""Detect and verify: everything the terminal can say about the proxy, read-only.

One pass over the running Nginx (as the installer and the root helper
identify it), every HTTPS site in front of the deployment, the repair
helper, the console's permission and the proxy trust. Where the private
proof is in place, each domain is proved end to end with real HTTPS requests
to this host's own Nginx, carrying forged forwarding headers. That is the
only thing ever called "verified", and it is recorded for the status screen
(verification.py); nothing else is written or changed.

What cannot be seen from here is said: a CDN or a visitor's own network is
never claimed to have been tested.
"""

import subprocess

import proxy_config
from manager import common, docker_host, lang, messages, overview

from . import nginx_route, repair_plan, root_helper, verification

FAILURES = (common.InstallError, OSError, ValueError, KeyError, subprocess.SubprocessError)
HELPER = {
    'current': ('ok', '本版本，完整性已核对 / from this release, integrity checked'),
    'outdated': (
        'warn',
        '来自旧版本，仍可使用；升级或下次修复时自动更新 / from an earlier release, still usable; '
        'updated by the next upgrade or repair',
    ),
    'incompatible': (
        'warn',
        '来自旧版本且不兼容；下次修复或授权时自动更新 / from an incompatible earlier release; '
        'updated by the next repair or authorization',
    ),
    'modified': (
        'error',
        '与任何发布版本都不一致，不会使用；请先检查，再恢复原始代理配置并重新修复 / matches no release '
        'and is not used; review it, then restore the original proxy configuration and repair again',
    ),
    'missing': ('error', '文件缺失 / files are missing'),
}


SILENT = {
    'proof-connect-failed': '在本机无法通过 HTTPS 连接到它 / it cannot be reached over HTTPS on this host',
    'proof-tls-failed': '无法与它建立 TLS 连接 / no TLS connection to it can be made',
    'proof-timeout': '它没有在规定时间内应答 / it does not answer in time',
}


def silent_text(why):
    """verification.silence()'s reason in words, 'Chinese / English'."""
    if (why or '').startswith('http-'):
        status = why.partition('-')[2]
        return f'Nginx 返回 HTTP {status} / Nginx answers with HTTP {status}'
    return SILENT.get(why) or '没有可用的应答 / it gives no usable answer'


# What a check that did not pass found out, and nothing more: the site answered,
# but not with a valid proof, or it gave the proof to both visitors. Why that is
# so (a panel, somebody's edit) cannot be seen from here. 'Chinese / English'.
FAILED = {
    'proxy-proof-failed': '站点能够应答，但没有得到有效的私有证明 / the site answers, but without a valid private proof',
    verification.NOT_DISTINCT: '真实访客 IP 验证未通过，未能确认两个来源可以被正确区分 / the real client address check '
    'did not pass; it could not be confirmed that two sources are told apart',
}


def helper_of(target):
    if target.kind == 'docker':
        from . import docker_job

        return docker_job.helper_for(target.path, target.service)
    return root_helper.helper_for(target.path, target.unit) if target.unit else None


def record_dir(target):
    """Where verification.py keeps this deployment's record, or None."""
    if target.kind == 'docker':
        return docker_host.agent_dir(target.home)
    return target.settings_dir()


def trust_of(target):
    from manager import backups

    return backups.proxy_trust(target) or {}


def live(target):
    """(environment, loopback port) of the running deployment."""
    if target.kind == 'docker':
        info = target.container()
        common.require(
            info and (info.get('State') or {}).get('Running'),
            'Expected one running Compose service',
        )
        env = docker_host.container_env(info)
        return env, docker_host.published_port(info, int(env.get('PORT') or 5577))
    _, _, env, port = repair_plan.live_env(target.path, target.unit)
    return env, port


def nginx_identity():
    """(environment label, binary, options, how the master was found)."""
    pid, how = nginx_route.nginx_master()
    binary, options = nginx_route.running_nginx()
    if str(binary).startswith('/www/server/nginx/'):
        kind = lang.t('宝塔/aaPanel', 'BaoTa/aaPanel')
    elif 'openresty' in str(binary):
        kind = 'OpenResty'
    else:
        kind = lang.t('标准 Linux', 'Standard Linux')
    return kind, binary, options, how, pid


def cdn_text(info):
    if not info:
        return (
            'warn',
            '未配置真实 IP 还原：若前面有 CDN 或负载均衡，所有访客会共用上游地址 / no real-IP restoration: '
            'behind a CDN or load balancer every visitor would share the upstream address',
        )
    return 'ok', nginx_route.real_ip_text(info)


def run(target, permission):
    """[(section, level, text)]; level is ok, warn, error or info.

    permission: (level, text) describing the console's permission, which
    each deployment type grants differently (manager/status.py).
    """
    out = []

    def add(section, level, text):
        out.append((section, level, lang.pick(text)))

    section = 'Nginx 实例 / Nginx instance'
    try:
        kind, binary, options, how, pid = nginx_identity()
        add(section, 'ok', f'{kind} · {binary} · PID {pid}')
        if how == 'daemon':
            add(
                section,
                'info',
                '不由 nginx.service 启动，按正在运行的主进程识别 / not started by nginx.service; identified by its running master',
            )
        files = nginx_route.loaded_files(binary, options)
    except FAILURES as exc:
        add(section, 'error', messages.explain(exc))
        add('修复授权 / Repair permission', *permission)
        return out, None
    main = next(iter(files), None)
    add(
        section,
        'ok',
        lang.t(
            f'生效配置：{main}（共 {len(files)} 个文件）',
            f'Effective configuration: {main} ({len(files)} files)',
        ),
    )
    helper = helper_of(target)
    trust = trust_of(target)
    try:
        env, port = live(target)
        add('后端 / Backend', 'ok', f'127.0.0.1:{port}')
        answer = target.answers()
        add(
            '后端 / Backend',
            {'loaded': 'ok', 'not-loaded': 'error'}.get(answer, 'error'),
            {
                'loaded': '可以连接，CAPTCHA Plus 已加载 / reachable, CAPTCHA Plus is loaded',
                'not-loaded': '可以连接，但没有加载 CAPTCHA Plus / reachable, but CAPTCHA Plus is not loaded',
            }.get(answer, '无法连接 / not reachable'),
        )
    except FAILURES as exc:
        add('后端 / Backend', 'error', messages.explain(exc))
        env = port = None
    found = {'sites': [], 'skipped': []}
    section = '站点与域名 / Sites and domains'
    if port:
        try:
            present = helper is not None and helper.parent.exists()
            found = nginx_route.detect_sites(env, port, helper=helper if present else None)
        except FAILURES as exc:
            add(section, 'error', messages.explain(exc))
    for site in found['sites']:
        listen = site['target']
        add(
            section,
            'ok',
            f'https://{site["domain"]} · {listen["address"]}:{listen["port"]}'
            + (' · PROXY protocol' if listen['proxy_protocol'] else '')
            + ' · '
            + ', '.join(str(c) for c in site['configs']),
        )
        level, text = cdn_text(site['real_ip'])
        add(section, level, f'{site["domain"]}: {lang.pick(text)}')
        for place in site['ignored']:
            add(
                section,
                'warn',
                f'{site["domain"]}: '
                + lang.t(
                    f'Nginx 忽略了 {place} 处重复的 server_name，不影响本站点',
                    f'Nginx ignores a duplicate server_name at {place}; this site is not affected',
                ),
            )
    for domain, reason in found['skipped']:
        add(section, 'warn', f'{domain}: ' + messages.text(reason))
    section = '修复器与授权 / Helper and permission'
    condition = 'absent'
    if helper is not None and (helper.parent.exists() or helper.parent.is_symlink()):
        condition = root_helper.helper_condition(helper)
        level, text = HELPER[condition]
        add(section, level, lang.t('修复器：', 'Repair helper: ') + lang.pick(text))
    else:
        add(section, 'info', '修复器：未安装 / Repair helper: not installed')
    add(section, *permission)
    section = '代理信任与真实 IP / Proxy trust and real client address'
    result = prove(target, helper, condition, trust, found, add, section)
    return out, result


def prove(target, helper, condition, trust, found, add, section):
    """The end-to-end check of every domain that carries the proof."""
    source, address, token = proxy_config.KEYS
    if trust.get(source) != 'trusted-proxy':
        add(
            section,
            'info',
            '未配置：不信任任何转发头，IP 白名单与按来源的限制不可用 / not configured: no forwarding header is '
            'trusted; the IP whitelist and per-visitor limits are not available',
        )
        return None
    peers = [p for p in (trust.get(address) or '').split(',') if p]
    add(section, 'ok', lang.t('只信任：', 'Trusted proxy: ') + ', '.join(peers))
    if any('/' in p for p in peers):
        add(
            section,
            'error',
            '信任了整个网段，任何该网段的主机都可伪造来源 / a whole network is trusted; any host in it can forge the source',
        )
    if not trust.get(token):
        add(
            section,
            'error',
            '没有私有代理证明，本机任何进程都可伪造来源 / there is no private proof; any local process can forge the source',
        )
        return None
    if condition not in ('current', 'outdated'):
        add(
            section,
            'warn',
            '无法核对私有证明（修复器不可用），未验证 / the private proof cannot be checked without the helper; not verified',
        )
        return None
    domains = [s['domain'] for s in found['sites']]
    try:
        sites = nginx_route.survey_domains(domains, helper, admin=True)
    except FAILURES as exc:
        add(section, 'error', messages.explain(exc))
        return None
    result = {'verified': [], 'refused': [], 'unanswered': [], 'silent': {}, 'gone': [], 'untrusted': [], 'ignored': [], 'targets': {}}  # fmt: skip
    targets = {s['domain']: s['target'] for s in found['sites']}
    # Their sites lead here too, in a way the repair leaves alone; why is said
    # with the sites above.
    result['refused'] += list((found.get('refusals') or {}).items())
    named = {*sites, *(domain for domain, _ in found['skipped'])}
    for domain in overview.names_in_front(target) or ():
        if domain not in named:
            # Its site leads to another address of the service than the one the
            # repair looks for; without this it would seem never to be checked.
            result['refused'].append((domain, 'nginx-route-unsupported'))
            add(section, 'warn', f'{domain}: ' + messages.code('nginx-route-unsupported'))
    for domain, site in sites.items():
        if site['refused']:
            result['refused'].append((domain, site['refused']))
            add(section, 'error', f'{domain}: ' + messages.code(site['refused']))
            continue
        try:
            target_now = site['target'] or targets.get(domain)
            nginx_route.proof_check(domain, target_now)
        except nginx_route.ProofFailed as exc:
            code = exc.code or 'proxy-proof-failed'
            why = verification.silence(exc)
            if why:
                result['unanswered'].append(domain)
                result['silent'][domain] = why
                # Asked there again by whoever shows the state.
                result['targets'][domain] = nginx_route.listener(target_now or {})
                add(
                    section,
                    'warn',
                    f'{domain}: '
                    + lang.t(
                        '当前无法确认：',
                        'cannot be confirmed now: ',
                    )
                    + lang.pick(silent_text(why))
                    + lang.t(
                        '。这不代表需要重新修复，请检查此站点与 Nginx 后再次检测',
                        '. This is no reason to repair again: look at this site and Nginx, then check again',
                    ),
                )
                continue
            result['refused'].append((domain, code))
            zh, _, en = FAILED.get(code, FAILED['proxy-proof-failed']).partition(' / ')
            add(
                section,
                'error',
                f'{domain}: '
                + lang.t(
                    f'未通过：{zh}。可用“在终端立即修复”重新写入代理配置',
                    f'failed: {en}; Repair Now from the Terminal writes the proxy configuration again',
                ),
            )
            continue
        result['verified'].append(domain)
        result['targets'][domain] = nginx_route.listener(target_now or {})
        add(
            section,
            'ok',
            f'{domain}: '
            + lang.t(
                '已验证：两个不同来源附带伪造的转发头经 HTTPS 访问，被正确区分',
                'verified: two sources with forged forwarding headers were told apart correctly over HTTPS',
            ),
        )
    directory = record_dir(target)
    before = verification.load(directory) if directory is not None else None
    if sites and verification.state(trust, before) in ('verified', 'partial'):
        # Counted until now, and nothing asks for them from here on.
        known = {*sites, *(domain for domain, _ in found['skipped'])}
        result['gone'] = [d for d in before['verified'] if d not in known]
    for domain in result['gone']:
        add(
            section,
            'warn',
            f'{domain}: '
            + lang.t(
                '此前已验证，但当前 Nginx 中已没有以此域名指向本部署的站点，不再计入。如非有意移除，请恢复该站点，再执行“在终端立即修复”',
                'verified before, but no site of this Nginx leads to this deployment under this name any more; it is '
                'no longer counted. If that was not intended, bring the site back, then use Repair Now from the Terminal',
            ),
        )
    if directory is not None and any(result[k] for k in ('verified', 'refused', 'unanswered')):
        verification.save(directory, trust, result, 'check')
    add(
        section,
        'info',
        '以上检查从本机发起；CDN 与外部网络的实际链路需从真实访客网络访问控制台确认 / these checks run on this host; '
        'the real path through a CDN or an outside network has to be confirmed by opening the console from a visitor’s network',
    )
    return result
