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
from manager import common, deploy, host_env

from . import admin_prompt, env_file, nginx_route, repair_plan, root_helper, sudo_rule, web_job


def configure(args, settings, domain=None, web=True):
    """Set up repair for this host: reuse, upgrade, migrate or authorize once.

    web=True grants the deployment user's passwordless helper rule, so the
    console's Repair now works. web=False (terminal repair-ip) installs only
    the helper and its plan; the administrator's own sudo runs it. Returns
    True when a usable helper and plan are in place.
    """
    host = host_env.detect_host(args.host)
    unit = args.systemd
    helper = root_helper.helper_for(host, unit)
    path, original, env, port = repair_plan.live_env(host, unit)
    planfile = settings / 'proxy-repair.json'
    explicit = bool(domain) or not web
    if (planfile.exists() or planfile.is_symlink()) and not (
        helper.parent.exists() or helper.parent.is_symlink()
    ):
        # The helper was removed by hand: the private plan alone grants nothing.
        common.require(
            not root_helper.policy_for(helper).exists()
            and not root_helper.policy_for(helper).is_symlink(),
            'Repair sudo rule without its helper requires administrator review',
        )
        planfile.unlink()
    if planfile.exists() or planfile.is_symlink():
        plan = repair_plan.read_plan(settings)
        repair_plan.verify_domain(plan['domain'], env)
        common.require(
            port == plan['port'] and (not domain or domain == plan['domain']),
            'Existing authorization is bound to another route',
        )
        state = root_helper.helper_state(helper)
        common.require(
            state != 'unknown',
            'Installed repair helper matches no release; administrator review required',
        )
        if state in root_helper.USABLE:
            if not web:
                root_helper.helper_call(helper, 'check', admin=True)
                return True
            try:
                root_helper.helper_status(helper)
                root_helper.fixed_sudo(helper, 'check')
                print('Web proxy repair: existing fixed authorization reused and verified')
                return True
            except root_helper.HelperFailed as exc:
                # A missing or protocol 1 sudo rule is re-granted below.
                if exc.code != 'repair-not-authorized':
                    raise
        return sudo_rule.reauthorize(helper, plan, explicit, web)
    trusted = env.get(proxy_config.KEYS[0], 'disabled') not in ('', 'disabled') or bool(
        env.get(proxy_config.KEYS[2])
    )
    # Only an administrator at the host terminal can grant this authority.
    terminal = admin_prompt.open_terminal()
    if terminal is None:
        if explicit:
            raise common.InstallError('Host terminal required for repair authorization')
        return False
    reader, writer = terminal
    user = pwd.getpwuid(os.getuid()).pw_name
    with reader, writer:
        if trusted:
            try:
                legacy = legacy_terminal_repair(host, env, port, domain)
            except (common.InstallError, ValueError) as exc:
                legacy = None
                print('Web proxy repair: existing proxy trust not recognized (' + str(exc) + ').')
            if not legacy:
                message = 'This host already trusts a proxy that the installer did not configure; it is kept unchanged.'
                if explicit:
                    raise common.InstallError(message)
                print('Web proxy repair: ' + message)
                return False
            domain = legacy['domain']
            if not admin_prompt.ask(
                reader,
                writer,
                '\n迁移终端 IP 修复 / Migrate terminal IP repair\n'
                f'  域名 / Domain:   {domain}\n'
                f'  站点 / Site:     {legacy["config"]}  ({legacy["layout"]})\n'
                f'  后端 / Backend:  127.0.0.1:{port} · {unit}\n'
                '  沿用现有代理凭证与 .env，改由固定修复器管理，日后可完整撤销。\n'
                '  Keeps the existing proxy proof and .env; the fixed helper manages them from now on and can remove them.\n'
                + admin_prompt.grant_lines(web)
                + '迁移？ / Migrate? (y/N) [N]: ',
            ):
                if explicit:
                    raise common.InstallError('Migration declined')
                print(
                    'Web proxy repair: terminal repair kept unchanged; migrate later with the authorize-repair command.'
                )
                return False
            token = env[proxy_config.KEYS[2]]
            nginx, config = legacy['nginx'], legacy['config']
        else:
            try:
                domain, source, nginx, config, layout = nginx_route.detect_route(
                    env,
                    port,
                    domain,
                    lambda hosts: nginx_route.choose_hostname(reader, writer, hosts),
                )
            except nginx_route.RepairSkipped:
                print(
                    'Web proxy repair: skipped; authorize later with the authorize-repair command.'
                )
                return False
            except (common.InstallError, ValueError) as exc:
                if explicit:
                    raise
                # Installation and online updates are unaffected; explain and move on.
                print('Web proxy repair: not offered on this host (' + str(exc) + ').')
                return False
            origin = {
                'PUBLIC_ORIGIN': 'PUBLIC_ORIGIN',
                'Nginx': '唯一 Nginx HTTPS 站点 / the only Nginx HTTPS site',
                'selected': '已选择 / selected',
                '--domain': '--domain',
            }[source]
            if not admin_prompt.ask(
                reader,
                writer,
                ('\n后台一键 IP 修复 / Web IP repair\n' if web else '\nIP 修复 / IP repair\n')
                + f'  域名 / Domain:   {domain}  ({origin})\n'
                f'  站点 / Site:     {config}  ({layout})\n'
                f'  后端 / Backend:  127.0.0.1:{port} · {unit}\n'
                + admin_prompt.grant_lines(web)
                + '仅限 Nginx 直接接收访客连接（无 CDN/上游代理）；不会自动启用白名单。\n'
                'Only for Nginx receiving visitors directly (no CDN or upstream proxy). Never enables the allowlist.\n'
                '授权？ / Authorize? (y/N) [N]: ',
            ):
                if explicit:
                    raise common.InstallError('Repair authorization declined')
                print(
                    'Web proxy repair: not authorized; authorize later with the authorize-repair command.'
                )
                return False
            token = secrets.token_hex(32)
            legacy = None
    plan = {'domain': domain, 'port': port, 'token': token}
    private = {**plan, 'nginx': str(nginx), 'config': str(config), 'identity': helper.parent.name}
    sudo_rule.install_authorization(helper, private, user, web)
    if legacy:
        try:
            migrate_terminal_repair(helper, legacy, port)
        except BaseException:
            sudo_rule.remove_authorization(helper)
            raise
    env_file.atomic_env(planfile, json.dumps(plan))
    if legacy:
        print('Web proxy repair: terminal repair migrated / 终端修复已迁移')
    elif web:
        print('Web proxy repair: authorized / 后台一键 IP 修复已授权')
    return True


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
    nginx = nginx_route.nginx_binary()
    files = proxy_config.split_dump(common.run('sudo', nginx, '-T', capture=True))
    found = [(name, match) for name, text in files.items() for match in LEGACY_LINE.finditer(text)]
    if len(found) != 1:
        return None
    name, match = found[0]
    line = match.group(0)
    sanitized = {n: (t.replace(line, '', 1) if n == name else t) for n, t in files.items()}
    names = [domain] if domain else nginx_route.tls_proxy_hostnames(sanitized, port)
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
            print('Migration failed; the terminal repair was restored.')
            raise
    if include != old_include:
        common.run('sudo', 'rm', '-f', '--', old_include)
    # v0.6.4 kept its include in a directory of its own.
    if old_include.parent != proxy_config.PRIVATE_DIR:
        subprocess.run(
            ['sudo', 'rmdir', '--', str(old_include.parent)], stderr=subprocess.DEVNULL, check=False
        )


def terminal_repair(args):
    """`source repair-ip`: the console's repair job, run now from the host terminal.

    Same root helper, same job, same rollback. A host without a helper gets
    one (with one confirmation) but no passwordless rule: the helper runs
    with the administrator's own sudo. authorize-repair additionally enables
    Repair now in the console.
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
    if not configure(args, settings, args.domain, web=False):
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
    stages = {
        'backup': 'backing up .env',
        'install': 'applying the Nginx change and restarting',
        'health': 'verifying the HTTPS route',
    }
    web_job.repair_job(
        settings,
        destination,
        command,
        lambda phase: print('Repair:', stages.get(phase, phase), flush=True),
        admin=True,
    )
    print(
        'Proxy repair complete. Refresh Access protection and confirm the displayed IP before adding it to the whitelist.'
    )
