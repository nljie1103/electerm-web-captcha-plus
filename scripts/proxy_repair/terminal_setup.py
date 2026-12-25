"""Terminal authorization and repair, and migration of earlier terminal repairs."""

import hashlib
import json
import os
import pwd
import re
import secrets
import stat
import subprocess
import tempfile
from pathlib import Path

import provision_updater
import proxy_config
from manager import common, consent, deploy, host_env, lang, messages, report

from . import env_file, nginx_route, repair_plan, root_helper, sudo_rule, web_job


def assess(args, settings, domain=None, web=True):
    """What setting up repair would do on this host, without changing it.

    Returns a dict whose 'kind' is one of
      reuse       a usable helper and plan, verified now; nothing changes
      regrant     a usable helper whose passwordless rule is missing
      upgrade     helper files of an earlier release, replaced by this one
      sites       a usable helper whose sites changed in Nginx since
      migrate     an earlier terminal repair, taken over by the helper
      authorize   a new helper (and, for web, its passwordless rule)
      kept        proxy trust the installer did not configure; left alone
      unavailable no supported, verifiable Nginx site (see 'reason')
    and the facts an accepted plan binds the change to. settings may be
    None before a new installation's first start (no plan exists yet).
    Inspecting Nginx uses the administrator's sudo read-only.
    """
    host = host_env.detect_host(args.host)
    unit = args.systemd
    helper = root_helper.helper_for(host, unit)
    _, _, env, port = repair_plan.live_env(host, unit)
    planfile = settings / 'proxy-repair.json' if settings else None
    explicit = bool(domain) or not web
    base = {
        'helper': helper,
        'planfile': planfile,
        'port': port,
        'unit': unit,
        'web': web,
        'explicit': explicit,
        'stale': False,
    }
    if (
        planfile
        and (planfile.exists() or planfile.is_symlink())
        and not (helper.parent.exists() or helper.parent.is_symlink())
    ):
        # The helper was removed by hand: the private plan alone grants nothing.
        common.require(
            common.root_entry(root_helper.policy_for(helper)) is None,
            'Repair sudo rule without its helper requires administrator review',
        )
        base['stale'] = True
    if planfile and not base['stale'] and (planfile.exists() or planfile.is_symlink()):
        plan = repair_plan.read_plan(settings)
        common.require(
            port == plan['port'], 'Existing authorization is bound to another listener port'
        )
        state = root_helper.helper_state(helper)
        common.require(
            state != 'unknown',
            'Installed repair helper matches no release; administrator review required',
        )
        found = {**base, 'plan': plan, 'domain': plan['domain'], 'state': state}
        user = pwd.getpwuid(os.getuid()).pw_name
        found['rule'] = web or sudo_rule.existing_rule(helper, user)
        unattended = os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1'
        if not unattended:
            found.update(changed_sites(helper, plan, env, port, domain))
        if state not in root_helper.USABLE or (state != 'current' and not unattended):
            # Files of another protocol must be replaced; files of this
            # protocol from an earlier release keep working, and are brought
            # up to this release (for example BT/aaPanel Nginx units without a
            # main PID) whenever an administrator runs the installer.
            return {**found, 'kind': 'upgrade'}
        # The authorized domains cannot be repaired as Nginx is now: say why.
        if found.get('reason'):
            common.require(not explicit, found['reason'])
            return {**found, 'kind': 'unavailable'}
        usable = {**found, 'kind': 'sites' if found.get('sites') else 'reuse'}
        try:
            if not web:
                root_helper.helper_call(helper, 'check', admin=True)
                return usable
            root_helper.helper_status(helper)
            root_helper.fixed_sudo(helper, 'check')
            return usable
        except root_helper.HelperFailed as exc:
            # A missing or protocol 1 sudo rule is granted again.
            if exc.code != 'repair-not-authorized':
                explain(exc)
                raise
        return {**found, 'kind': 'regrant'}
    trusted = env.get(proxy_config.KEYS[0], 'disabled') not in ('', 'disabled') or bool(
        env.get(proxy_config.KEYS[2])
    )
    if trusted:
        try:
            legacy = legacy_terminal_repair(host, env, port, domain)
        except (common.InstallError, ValueError) as exc:
            legacy = None
            messages.say(
                'Web proxy repair: existing proxy trust not recognized (' + str(exc) + ').'
            )
        if not legacy:
            message = 'This host already trusts a proxy that the installer did not configure; it is kept unchanged.'
            common.require(not explicit, message)
            return {**base, 'kind': 'kept', 'reason': message}
        return {
            **base,
            'kind': 'migrate',
            'legacy': legacy,
            'domain': legacy['domain'],
            'nginx': legacy['nginx'],
            'config': legacy['config'],
            'layout': legacy['layout'],
            'token': env[proxy_config.KEYS[2]],
        }
    # Every HTTPS site in front of this deployment, in one plan: a domain
    # is never chosen as if it were a deployment of its own.
    try:
        found = nginx_route.detect_sites(env, port, domain)
    except (common.InstallError, ValueError) as exc:
        if explicit:
            raise
        return {**base, 'kind': 'unavailable', 'reason': str(exc)}
    first = found['sites'][0]
    return {
        **base,
        'kind': 'authorize',
        'domain': first['domain'],
        'domains': [s['domain'] for s in found['sites']],
        'sites': nginx_route.site_pairs(found),
        'ignored': [place for s in found['sites'] for place in s['ignored']],
        'skipped': found['skipped'],
        'source': found['source'],
        'real_ip': first['real_ip'],
        'nginx': found['nginx'],
        'config': first['config'],
        'layout': found['layout'],
    }


def changed_sites(helper, plan, env, port, domain):
    """How the deployment's HTTPS sites differ from the authorized plan.

    {} when they do not; otherwise the new 'sites', 'domains', 'domain' and
    'config'; or 'reason' when Nginx now has no usable route at all.
    """
    try:
        found = nginx_route.planned_sites(env, port, domain, helper)
    except (common.InstallError, ValueError) as exc:
        return {'reason': str(exc)}
    # The plan's own first domain stays first while it exists.
    found['sites'].sort(key=lambda s: s['domain'] != plan['domain'])
    pairs = nginx_route.site_pairs(found)
    saved = json.loads(common.run('sudo', 'cat', '--', helper.parent / 'plan.json', capture=True))
    if pairs == (saved.get('sites') or [[saved['domain'], saved['config']]]):
        return {}
    first = found['sites'][0]
    return {
        'sites': pairs,
        'domains': [s['domain'] for s in found['sites']],
        'domain': first['domain'],
        'config': first['config'],
        'layout': found['layout'],
        'skipped': found['skipped'],
        'saved': saved,
    }


CHANGING = ('regrant', 'upgrade', 'sites', 'migrate', 'authorize')


def explain(exc):
    """Give a helper's bare nginx-unavailable the installer's precise reason.

    The root helper reports only a fixed code; the same read-only
    identification of the running master (nginx_route.nginx_master) says
    why, for example a master started outside nginx.service.
    """
    if exc.code != 'nginx-unavailable':
        return
    try:
        nginx_route.nginx_master()
    except common.InstallError as reason:
        raise common.InstallError(
            'Web proxy repair: Nginx is not running as the repair was authorized: ' + str(reason),
            'nginx-unavailable',
        ) from exc
    raise common.InstallError(
        'Web proxy repair: the running Nginx master could not be verified as the authorized one '
        '(its binary, configuration or namespace differ); nothing was changed. If you installed another '
        'Nginx on purpose, run revoke-repair and then authorize-repair',
        'nginx-unavailable',
    ) from exc


def facts(found):
    """What consent to a repair change is bound to; any difference stops the run."""
    return {
        'kind': found['kind'],
        'domain': found.get('domain'),
        'domains': found.get('domains') or ([found['domain']] if found.get('domain') else []),
        'config': str(found.get('config') or ''),
        'nginx': str(found.get('nginx') or ''),
        'port': found['port'],
        'unit': found['unit'],
        'helper': str(found['helper']),
        'web': found['web'],
    }


def describe(found, plan):
    """Add this repair assessment to an execution plan."""
    kind, web = found['kind'], found['web']
    name = lang.t('后台一键 IP 修复', 'Web IP repair') if web else lang.t('IP 修复', 'IP repair')
    origin = f' ({found["source"]})' if found.get('source') else ''
    shown = ', '.join(found.get('domains') or [str(found.get('domain'))])
    for skipped, reason in found.get('skipped') or ():
        plan.note(
            'caution',
            f'{skipped}: '
            + lang.t('不在本计划中，保持不变：', 'not in this plan, left unchanged: ')
            + messages.text(reason),
        )
    repair_plan.recommend_one_domain(plan, found.get('domains'))
    for place in found.get('ignored') or ():
        plan.note(
            'caution',
            lang.t(
                'Nginx 忽略了重复的 server_name（conflicting server name），不影响本次修复：',
                'Nginx ignores a duplicate server_name; it does not affect this repair: ',
            )
            + str(place),
        )
    route = f'{shown}{origin} → 127.0.0.1:{found["port"]} · {found["unit"]}' + (
        f' · {found["config"]} ({found["layout"]})' if found.get('config') else ''
    )
    if 'real_ip' in found:
        route += ' · ' + nginx_route.real_ip_text(found['real_ip'])
    helper = lang.t(
        'root 修复器（仅可对本服务的站点执行 check/status/inspect/apply/rollback/commit 固定操作）',
        'root-owned helper limited to check/status/inspect/apply/rollback/commit on the sites of this service',
    )
    rule = lang.t(
        'sudo：部署用户可无密码运行上述修复器固定操作（控制台“立即修复”）',
        'the deployment user may run only those helper operations without a password (console Repair now)',
    )
    if kind == 'reuse':
        plan.note('reuse', name + ': ' + route + '（' + lang.t('已验证', 'verified') + '）')
        return
    if kind in ('kept', 'unavailable'):
        plan.note(
            'preserve' if kind == 'kept' else 'unavailable',
            name + ': ' + messages.text(found['reason']),
        )
        return
    texts = {
        'regrant': [('grant', rule + ' · ' + route)],
        'upgrade': [
            (
                'upgrade',
                helper
                + ' · '
                + lang.t(
                    '替换为本版本文件，仍只能执行这些固定操作',
                    "replaced with this release's files; still only these fixed operations",
                )
                + ' · '
                + route,
            )
        ]
        + ([('reuse', rule)] if found.get('rule') else []),
        'sites': [
            (
                'upgrade',
                lang.t(
                    '修复计划改为 Nginx 中当前的站点（凭证与权限不变）',
                    'the repair plan follows the sites Nginx has now; same proof, same permissions',
                )
                + ' · '
                + route,
            )
        ],
        'migrate': [
            (
                'migrate',
                lang.t(
                    '终端 IP 修复改由修复器管理，沿用现有代理凭证与 .env（日后可完整撤销）',
                    'earlier terminal repair taken over by the helper, keeping its proxy proof and .env (fully removable later)',
                )
                + ' · '
                + route,
            ),
            ('install', helper),
        ]
        + ([('grant', rule)] if web else []),
        'authorize': [('install', helper + ' · ' + route)] + ([('grant', rule)] if web else []),
    }[kind]
    first, *rest = texts
    plan.need('repair', facts(found), first[0], first[1])
    for section, text in rest:
        plan.note(section, text)
    if kind == 'authorize':
        plan.note(
            'safety',
            'Nginx 前面有 CDN 或负载均衡时，须先在该站点配置真实 IP 还原（set_real_ip_from、real_ip_header），否则所有访客共用上游地址；不会自动启用白名单 / '
            'behind a CDN or load balancer, first restore the visitor address in this site (set_real_ip_from, real_ip_header), or all visitors share the upstream address; never enables the allowlist',
        )


def apply(found):
    """Carry out an assessed and approved repair change. Returns True when repair is usable."""
    kind, helper, web = found['kind'], found['helper'], found['web']
    if found['stale']:
        found['planfile'].unlink()
    if kind == 'reuse':
        print(
            lang.t(
                'Nginx 修复授权：沿用现有授权，已验证',
                'Web proxy repair: existing fixed authorization reused and verified',
            )
        )
        return True
    if kind in ('kept', 'unavailable'):
        messages.say('Web proxy repair: not offered on this host (' + found['reason'] + ').')
        return False
    common.require(found['planfile'] is not None, 'Private extension settings directory required')
    user = pwd.getpwuid(os.getuid()).pw_name
    if kind in ('regrant', 'upgrade', 'sites'):
        if found.get('sites'):
            private = {
                **found['saved'],
                'domain': found['domain'],
                'config': str(found['config']),
                'sites': found['sites'],
            }
            if kind == 'upgrade':
                # The new files first: an earlier helper reads older plans only.
                root_helper.install_helper_files(helper)
            sudo_rule.update_plan(helper, private)
            env_file.atomic_env(
                found['planfile'],
                json.dumps(
                    {**found['plan'], 'domain': found['domain'], 'domains': found['domains']}
                ),
            )
        done = sudo_rule.reauthorize(
            helper, found['plan'], upgrade=kind == 'upgrade', rule=found['rule']
        )
        # The host task service remembers a refusal for a while, per version of
        # this file: let it look again now.
        os.utime(found['planfile'])
        return done
    legacy = found.get('legacy')
    token = found['token'] if legacy else secrets.token_hex(32)
    plan = {'domain': found['domain'], 'port': found['port'], 'token': token}
    private = {
        **plan,
        'nginx': str(found['nginx']),
        'config': str(found['config']),
        'identity': helper.parent.name,
    }
    if found.get('sites') and not legacy:
        # All sites of the deployment; the user's plan names their domains.
        private['sites'] = found['sites']
        plan['domains'] = [s[0] for s in found['sites']]
    sudo_rule.install_authorization(helper, private, user, web)
    if legacy:
        try:
            migrate_terminal_repair(helper, legacy, found['port'])
        except BaseException:
            sudo_rule.remove_authorization(helper)
            raise
    env_file.atomic_env(found['planfile'], json.dumps(plan))
    if legacy:
        print(lang.t('旧版终端修复已迁移', 'Web proxy repair: terminal repair migrated'))
    elif web:
        print(lang.t('网页一键修复已授权', 'Web proxy repair: authorized'))
    return True


def configure(args, settings, domain=None, web=True):
    """Set up repair for this host: reuse, upgrade, migrate or authorize.

    web=True grants the deployment user's passwordless helper rule, so the
    console's Repair now works. web=False (terminal repair-ip) installs only
    the helper and its plan; the administrator's own sudo runs it. A change
    needs the administrator's consent: the run's accepted plan, or one
    confirmation of a plan for this operation alone. Returns True when a
    usable helper and plan are in place.
    """
    found = assess(args, settings, domain, web)
    if found['kind'] in CHANGING and not consent.approved(
        'repair', facts(found), lambda plan: describe(found, plan)
    ):
        common.require(not found['explicit'], 'Repair authorization declined')
        print(
            'Web proxy repair: not authorized; authorize later with the authorize-repair command.'
        )
        return False
    return apply(found)


# The exact line terminal repair-ip wrote before v0.7.1 (v0.6.4 kept the
# include under /etc/nginx, later releases under PRIVATE_DIR).
LEGACY_LINE = re.compile(
    r'\n        include ((?:/etc/captcha-plus-nginx|/etc/nginx/captcha-plus-private)/([a-f0-9]{16})\.conf); # Electerm Web CAPTCHA Plus\n'
)


def legacy_terminal_repair(host, env, port, domain=None):
    """The repair terminal repair-ip made before v0.7.1 on this host, if exactly one.

    .env must trust 127.0.0.1 with a token; the live Nginx configuration must
    hold exactly one include line written by terminal repair, whose identity
    binds this host to the domain; without that line the site must be a
    route locate_route accepts; and the include file must hold the same
    token. Returns what the migration needs, or None.
    """
    token = env.get(proxy_config.KEYS[2], '')
    if (
        env.get(proxy_config.KEYS[0]) != 'trusted-proxy'
        or env.get(proxy_config.KEYS[1]) != '127.0.0.1'
        or not proxy_config.TOKEN_RE.fullmatch(token)
    ):
        return None
    nginx, options = nginx_route.running_nginx()
    files = nginx_route.loaded_files(nginx, options)
    found = [(name, match) for name, text in files.items() for match in LEGACY_LINE.finditer(text)]
    if len(found) != 1:
        return None
    name, match = found[0]
    line = match.group(0)
    sanitized = {n: (t.replace(line, '', 1) if n == name else t) for n, t in files.items()}
    names = [domain] if domain else proxy_config.candidate_hostnames(sanitized, port)
    names = [
        d
        for d in names
        if proxy_config.DOMAIN_RE.fullmatch(d or '')
        and hashlib.sha256((str(host) + '\0' + d).encode()).hexdigest()[:16] == match.group(2)
    ]
    if len(names) != 1:
        return None
    domain = names[0]
    repair_plan.verify_domain(domain, env)
    route, _ = proxy_config.locate_route(sanitized, domain, port)
    common.require(
        Path(route).resolve() == Path(name).resolve(),
        'Terminal repair is not in the site that serves this domain',
    )
    layout, config = proxy_config.config_layout(sanitized, route)
    private = {str(directory) for directory in proxy_config.LEGACY_PRIVATE_DIRS}
    for file in files:
        # Includes in the root-only private directories cannot even be
        # inspected by this user; the proof's content is compared through
        # sudo below instead.
        if str(Path(file).parent) in private:
            continue
        proxy_config.root_owned(Path(file).parent.resolve())
        proxy_config.root_owned(Path(file).resolve())
    include = Path(match.group(1))
    common.require(
        common.run('sudo', 'cat', '--', include, capture=True)
        == proxy_config.private_header(token),
        'Terminal repair proof differs from .env',
    )
    return {
        'domain': domain,
        'include': include,
        'line': line,
        'config': config,
        'layout': layout,
        'nginx': nginx,
        'token': token,
        'text': files[name],
    }


def install_root_file(source, target, mode, gid=0):
    """Replace a root-owned file atomically (staged beside it, then renamed)."""
    staged = target.parent / ('.' + target.name + '.captcha-plus-new')
    common.run('sudo', 'install', '-o', 'root', '-g', str(gid), '-m', mode, source, staged)
    common.run('sudo', 'mv', '-f', '-T', '--', staged, target)


def migrate_terminal_repair(helper, legacy, port):
    """Point the terminal repair's include line at the helper's own include.

    Same proof token, same .env: only the include path changes, so the
    helper recognizes the repair as its own (and can later remove it). The
    administrator's sudo performs it; any failure restores the site.
    """
    config, old_include = legacy['config'], legacy['include']
    include = proxy_config.PRIVATE_DIR / (helper.parent.name + '.conf')
    old = common.run('sudo', 'cat', '--', config, capture=True)
    common.require(
        old.rstrip('\n') == legacy['text'].rstrip('\n') and old.count(legacy['line']) == 1,
        'Nginx site changed during migration; retry',
    )
    st = config.stat()
    mode, gid = format(stat.S_IMODE(st.st_mode), '04o'), st.st_gid
    changed = False
    with tempfile.TemporaryDirectory(prefix='captcha-plus-migrate-') as work:
        work = Path(work)
        (work / 'proof').write_text(proxy_config.private_header(legacy['token']))
        (work / 'proof').chmod(0o600)
        (work / 'site').write_text(
            old.replace(legacy['line'], proxy_config.include_line(include), 1)
        )
        (work / 'original').write_text(old)
        try:
            if not proxy_config.PRIVATE_DIR.exists():
                common.run(
                    'sudo',
                    'install',
                    '-d',
                    '-o',
                    'root',
                    '-g',
                    'root',
                    '-m',
                    '0700',
                    proxy_config.PRIVATE_DIR,
                )
            install_root_file(work / 'proof', include, '0600')
            install_root_file(work / 'site', config, mode, gid)
            changed = True
            common.run('sudo', legacy['nginx'], '-t')
            common.run('sudo', 'systemctl', 'reload', 'nginx.service')
            nginx_route.proof_check(legacy['domain'])
        except BaseException:
            if changed:
                install_root_file(work / 'original', config, mode, gid)
                subprocess.run(['sudo', 'systemctl', 'reload', 'nginx.service'], check=False)
            if include != old_include:
                subprocess.run(['sudo', 'rm', '-f', '--', str(include)], check=False)
            messages.say('Migration failed; the terminal repair was restored.')
            raise
    if include != old_include:
        common.run('sudo', 'rm', '-f', '--', old_include)
    # v0.6.4 kept its include in a directory of its own.
    if old_include.parent != proxy_config.PRIVATE_DIR:
        subprocess.run(
            ['sudo', 'rmdir', '--', str(old_include.parent)], stderr=subprocess.DEVNULL, check=False
        )


def private_settings_dir(host):
    """The host's private extension settings directory (it exists once the extension has started)."""
    settings = provision_updater.settings_path(
        env_file.parse_env((host / '.env').read_text()), host
    )
    common.require(
        settings.is_dir()
        and not settings.is_symlink()
        and settings.stat().st_uid == os.getuid()
        and not settings.stat().st_mode & 0o077,
        'Private extension settings directory required; start the service once after installing',
    )
    return settings


PHASES = {
    'checking': '核对授权路由 / checking the route',
    'backup': '备份当前配置 / backing up the configuration',
    'install': '写入 Nginx 修改并重启服务 / applying the Nginx change and restarting',
    'health': '经 HTTPS 验证真实访客地址 / verifying the real client address over HTTPS',
}


def show_progress(phase):
    print(
        lang.t('修复：', 'Repair: ') + lang.pick(PHASES.get(phase, phase)),
        flush=True,
    )


def record_result(result):
    """What the end-to-end check proved, one result per domain."""
    name = '真实访客地址 / Real client address'
    # A site may need several: each is said.
    notes = {}
    for domain in result['untrusted']:
        notes.setdefault(domain, []).append(
            lang.t(
                '证书不受本机信任（CDN 源站证书属正常情况）',
                'the certificate is not one this host trusts (normal for a CDN origin certificate)',
            )
        )
    for domain, place in result['ignored']:
        notes.setdefault(domain, []).append(
            lang.t(
                f'Nginx 忽略了 {place} 处重复的 server_name，不影响本次修复',
                f'Nginx ignores a duplicate server_name at {place}; this repair is not affected',
            )
        )
    for domain in result['verified']:
        report.record(
            'done',
            name + '：' + domain if lang.current() == 'zh' else name + ': ' + domain,
            ' · '.join(
                [lang.t('已通过 HTTPS 验证', 'Verified over HTTPS'), *notes.get(domain, ())]
            ),
        )
    for domain, code in result['refused']:
        report.record(
            'failed',
            name + '：' + domain if lang.current() == 'zh' else name + ': ' + domain,
            lang.t('未修复，保持原样：', 'NOT repaired, left as it was: ') + messages.code(code),
        )
    report.finish(
        lang.t(
            '请刷新安全控制台的“访问保护”，确认显示的 IP 是您自己的地址后，再把它加入白名单。',
            'Refresh Access protection in the security console and confirm the displayed IP before adding it to the whitelist.',
        )
    )


def describe_kept(plan):
    plan.note(
        'preserve',
        '已修复的 Nginx 配置、私有代理证明、代理信任与真实 IP 识别；在线更新授权；持久化保护 / '
        'the repaired Nginx configuration, its private proof, the proxy trust and real-IP extraction; '
        'the online update permission; the persistence protection',
    )


def record_kept(place, update, trust, guard):
    """After the console's permission alone was withdrawn: what is still in force."""
    report.record(
        'kept',
        '现有 Nginx 配置与真实 IP 识别 / Existing Nginx configuration and real-IP extraction',
        '' if trust else '未配置代理信任 / no proxy trust is configured',
    )
    report.record(
        'kept',
        '在线更新授权 / Online update permission',
        '已授权 / granted' if update else '未授权（保持不变） / not granted (unchanged)',
    )
    report.record(
        'kept',
        '持久化保护 / Persistence protection',
        '运行中 / running' if guard else '未运行 / not running',
    )


def describe_restore(plan):
    plan.note(
        'safety',
        '只移除 CAPTCHA Plus 写入的内容；若管理员之后改过相关位置，会在修改任何内容之前停止并说明冲突 / '
        'only what CAPTCHA Plus wrote is removed; if an administrator changed the same place since, it '
        'stops before changing anything and explains the conflict',
    )
    plan.note(
        'preserve',
        '在线更新授权、持久化保护与无关的 Nginx 站点 / '
        'the online update permission, the persistence protection and unrelated Nginx sites',
    )


def record_restored(update, present):
    if not present:
        report.record(
            'kept',
            'Nginx 配置 / Nginx configuration',
            '没有由 CAPTCHA Plus 修改的内容 / CAPTCHA Plus had changed nothing',
        )
        return
    report.record(
        'done',
        '原始代理配置已恢复 / Original proxy configuration restored',
        '修复器、私有证明、代理信任与网页修复授权已移除 / '
        'helper, private proof, proxy trust and console repair permission removed',
    )
    report.record(
        'kept',
        '在线更新授权 / Online update permission',
        '已授权 / granted' if update else '未授权（保持不变） / not granted (unchanged)',
    )
    report.finish(
        lang.t(
            '真实访客地址不再可用：依赖它的 IP 白名单与单 IP 限制将按未知来源处理，直到再次修复。',
            'The real client address is no longer available: the IP whitelist and per-IP limits treat visitors as '
            'unknown until the proxy is repaired again.',
        )
    )


def terminal_repair(args, domain=None):
    """`source repair-ip`: the console's repair job, run now from the host terminal.

    Same root helper, same job, same rollback. A host without a helper gets
    one but no passwordless rule: the helper runs with the administrator's
    own sudo. authorize-repair additionally enables Repair now in the
    console. install.py shows the plan and asks once before calling this.
    """
    common.require(os.geteuid() != 0, 'Run as the existing deployment user, not root')
    host = host_env.detect_host(args.host)
    unit = args.systemd
    destination = (
        Path(args.extension_dir).expanduser().absolute()
        if args.extension_dir
        else host.parent / 'electerm-web-captcha-plus-installed'
    )
    common.require(
        deploy.managed(destination)
        and tuple(map(int, deploy.version(destination).split('.'))) >= (0, 6, 6),
        'Upgrade the installed extension to v0.6.6 or later first',
    )
    settings = private_settings_dir(host)
    if not configure(args, settings, domain or args.domain, web=False):
        raise common.InstallError('Repair not configured')
    command = [
        'source',
        'upgrade',
        '--host',
        str(host),
        '--systemd',
        unit,
        '--extension-dir',
        str(destination),
    ]
    result = web_job.repair_job(settings, destination, command, show_progress, admin=True)
    record_result(result)
