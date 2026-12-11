"""Host-side preparation and execution for the fixed web repair job."""

import contextlib
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import install as manager
from job_errors import CODES, JobError, failing_as
from provision_updater import properties, settings_path, unit_matches_host
from proxy_config import (
    DOMAIN_RE,
    KEYS,
    LEGACY_PRIVATE_DIRS,
    PRIVATE_DIR,
    PROTOCOL,
    TOKEN_RE,
    config_layout,
    directives,
    include_line,
    locate_route,
    private_header,
    root_owned,
    split_dump,
    tree,
    walk,
)
from repair_proxy import atomic_env, edit_env, parse_env, remove_env

ROOT = Path('/usr/local/lib/captcha-plus-proxy')
# Passwordless operations of the deployment user. revoke is deliberately
# absent: only the administrator's own sudo can remove the repair.
ACTIONS = ('check', 'status', 'apply', 'rollback', 'commit')
V1_ACTIONS = ('check', 'apply', 'rollback', 'commit')
MARK = '# Managed by Electerm Web CAPTCHA Plus fixed proxy repair'
# Installed in this order, so a partial upgrade never pairs a protocol 2
# helper with a protocol 1 module (the helper refuses that combination).
HELPER_FILES = (
    ('proxy_config.py', 'scripts/proxy_config.py', '0644'),
    ('helper', 'scripts/proxy-root.py', '0755'),
)
# SHA-256 -> protocol of every helper file a release installed. Files of the
# current PROTOCOL keep working; older ones are replaced only with the
# administrator's consent in the terminal; anything unlisted needs a person.
# tools/check-release.py requires every released file to be listed here.
RELEASED_HELPERS = {
    'helper': {
        'a501961b9a4494b34c2ade13766aa623c5a554028716c8cac76c0d1247119950': 1,  # v0.6.6, v0.6.7
    },
    'proxy_config.py': {
        'bf7a1eb30bc8fa40b1332ed9c1864538a2da66c50601c5ac32c4e68c90cc594e': 1,  # v0.6.6, v0.6.7
    },
}
USABLE = ('current', 'compatible')
JOURNAL = 'proxy-repair-journal.json'
HELPER_CODE = re.compile(r'Proxy helper failed: ([a-z-]+)\s*\Z')


class HelperFailed(manager.InstallError):
    """The root helper refused or failed, with its fixed code."""


def sha256(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def policy_for(helper):
    return Path('/etc/sudoers.d') / ('zz-captcha-plus-proxy-' + helper.parent.name)


def helper_state(helper):
    """State of the installed helper files.

    'current': this release's files. 'compatible': released files of the
    same protocol, usable as they are. 'upgradable': released files of an
    older protocol (needs one terminal re-authorization). 'unknown': files
    no release installed, or missing (needs a person).
    """
    protocols = []
    for name, src, _ in HELPER_FILES:
        try:
            installed, bundled = (
                sha256((helper.parent / name).read_bytes()),
                sha256((manager.ROOT / src).read_bytes()),
            )
        except OSError:
            return 'unknown'
        protocols.append(
            'bundled' if installed == bundled else RELEASED_HELPERS[name].get(installed)
        )
    if all(v == 'bundled' for v in protocols):
        return 'current'
    if None in protocols:
        return 'unknown'
    if all(v in ('bundled', PROTOCOL) for v in protocols):
        return 'compatible'
    return 'upgradable'


def identity(host, unit):
    return hashlib.sha256((str(host) + '\0' + unit).encode()).hexdigest()[:16]


def helper_for(host, unit):
    return ROOT / identity(host, unit) / 'helper'


def rule(user, helper, actions=ACTIONS):
    manager.require(
        re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user)
        and re.fullmatch(r'/usr/local/lib/captcha-plus-proxy/[a-f0-9]{16}/helper', str(helper)),
        'Invalid repair authorization',
    )
    return (
        MARK
        + '\n'
        + user
        + ' ALL=(root) NOPASSWD: '
        + ', '.join(str(helper) + ' ' + a for a in actions)
        + '\n'
    )


def live_env(host, unit):
    info = properties(unit)
    manager.require(
        info.get('User') == pwd.getpwuid(os.getuid()).pw_name and unit_matches_host(info, host),
        'Host service does not match deployment user',
    )
    path = host / '.env'
    manager.require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o022,
        'Private user-owned .env required',
    )
    text = path.read_text()
    env = parse_env(text)
    pid = info.get('MainPID', '')
    manager.require(pid.isdecimal() and int(pid) > 0, 'Electerm must be running')
    process = {}
    for part in (Path('/proc') / pid / 'environ').read_bytes().split(b'\0'):
        k, sep, v = part.partition(b'=')
        if sep and k in [n.encode() for n in (*KEYS, 'HOST', 'PORT', 'BASE_PATH', 'PUBLIC_ORIGIN')]:
            process[k.decode()] = v.decode()
    manager.require(
        not any(k in process for k in KEYS), 'Service-level IP overrides require manual review'
    )
    effective = {**env, **process}
    manager.require(
        effective.get('HOST') == '127.0.0.1' and not (effective.get('BASE_PATH') or '').strip('/'),
        'Loopback root-path source deployment required',
    )
    port = int(effective.get('PORT') or '5577')
    manager.require(1 <= port <= 65535, 'Invalid listener port')
    return path, text, effective, port


def verify_domain(domain, env):
    manager.require(
        isinstance(domain, str) and DOMAIN_RE.fullmatch(domain), 'Specify the public HTTPS hostname'
    )
    manager.require(
        env.get('PUBLIC_ORIGIN', '') in ('', 'https://' + domain),
        'Hostname differs from PUBLIC_ORIGIN',
    )


def helper_call(helper, action, admin=False):
    """Run one fixed helper operation; return its output or raise HelperFailed(code).

    The deployment user's calls use a fresh, noninteractive sudo (no cached
    password, no tty, no environment or arbitrary arguments). admin=True is
    the administrator's own sudo, used only for revoke.
    """
    manager.require(
        action in (ACTIONS + ('revoke',) if admin else ACTIONS), 'Invalid repair action'
    )
    root_owned(helper)
    manager.require(helper.resolve() == helper, 'Invalid helper path')
    command = (
        ['/usr/bin/sudo', '--', str(helper), action]
        if admin
        else ['/usr/bin/sudo', '-k', '-n', '--', str(helper), action]
    )
    result = subprocess.run(
        command,
        stdin=None if admin else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode:
        match = HELPER_CODE.search(result.stderr)
        # No helper message means sudo itself refused: the grant is missing.
        code = (
            (match.group(1) if match.group(1) in CODES else 'helper-failed')
            if match
            else 'repair-not-authorized'
        )
        raise HelperFailed('Web repair helper: ' + code, code)
    return result.stdout


def fixed_sudo(helper, action):
    return helper_call(helper, action)


def helper_status(helper):
    status = json.loads(helper_call(helper, 'status'))
    manager.require(
        set(status) == {'protocol', 'pending'}
        and status['protocol'] == 2
        and isinstance(status['pending'], bool),
        'Unexpected helper status',
    )
    return status


def read_plan(settings):
    path = settings / 'proxy-repair.json'
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        manager.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == os.getuid()
            and s.st_nlink == 1
            and not s.st_mode & 0o077
            and s.st_size <= 4096,
            'Invalid private repair plan',
        )
        p = json.loads(f.read(4097))
    manager.require(
        set(p) == {'domain', 'port', 'token'}
        and DOMAIN_RE.fullmatch(p['domain'])
        and TOKEN_RE.fullmatch(p['token'])
        and type(p['port']) is int
        and 1 <= p['port'] <= 65535,
        'Invalid private repair plan',
    )
    return p


class RepairSkipped(Exception):
    """The administrator chose not to authorize web repair now."""


def nginx_binary():
    """Binary of the running nginx.service master.

    /proc/<pid>/exe of a root process is unreadable to the deployment user
    (Path.resolve would silently return the link itself), so it is read with
    the administrator's sudo, exactly as the root helper later checks it.
    """
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'nginx.service']).returncode:
        raise manager.InstallError('no active nginx.service')
    pid = manager.run(
        'systemctl', 'show', 'nginx.service', '-p', 'MainPID', '--value', capture=True
    ).strip()
    manager.require(pid.isdecimal() and int(pid) > 0, 'nginx.service has no main process')
    try:
        binary = manager.run(
            'sudo', 'readlink', '-e', '--', '/proc/' + pid + '/exe', capture=True
        ).strip()
    except subprocess.CalledProcessError:
        raise manager.InstallError(
            'cannot identify the running Nginx binary; reload Nginx after a package upgrade'
        ) from None
    manager.require(
        binary.startswith('/') and '\n' not in binary, 'cannot identify the running Nginx binary'
    )
    nginx = Path(binary)
    root_owned(nginx)
    return nginx


def origin_hostname(env):
    """Hostname of a canonical https:// PUBLIC_ORIGIN, else None."""
    origin = env.get('PUBLIC_ORIGIN') or ''
    parts = urlsplit(origin)
    host = (parts.hostname or '').lower()
    if (
        parts.scheme == 'https'
        and parts.port is None
        and origin == 'https://' + host
        and DOMAIN_RE.fullmatch(host)
    ):
        return host
    return None


def tls_proxy_hostnames(files, port):
    """Exact hostnames of TLS server blocks whose location / proxies to the backend.

    Only proposes candidates; locate_route() still validates the chosen one
    strictly. Files this parser cannot read are skipped here.
    """
    backend = ([f'http://127.0.0.1:{port}'], [f'http://127.0.0.1:{port}/'])
    hosts = set()
    for text in files.values():
        if 'server_name' not in text:
            continue
        try:
            nodes = tree(text)
        except ValueError:
            continue
        for server in walk(nodes):
            if server['args'] != ['server'] or server['children'] is None:
                continue
            if not any(
                len(d['args']) >= 3
                and re.fullmatch(r'(?:.*:)?443', d['args'][1])
                and 'ssl' in d['args'][2:]
                for d in directives(server, 'listen')
            ):
                continue
            if not any(
                location['args'] in (['location', '/'], ['location', '^~', '/'])
                and any(p['args'][1:] in backend for p in directives(location, 'proxy_pass'))
                for location in directives(server, 'location')
            ):
                continue
            hosts.update(
                name.lower()
                for d in directives(server, 'server_name')
                for name in d['args'][1:]
                if DOMAIN_RE.fullmatch(name.lower())
            )
    return sorted(hosts)


def choose_hostname(reader, writer, hosts):
    writer.write('\n多个 HTTPS 站点指向本服务 / Several HTTPS sites proxy to this service:\n')
    for index, host in enumerate(hosts, 1):
        writer.write(f'  {index}. {host}\n')
    writer.write('选择编号或输入域名（直接回车跳过） / Number or hostname (blank skips): ')
    writer.flush()
    choice = reader.readline().strip().lower()
    if not choice:
        raise RepairSkipped()
    if choice.isdecimal() and 1 <= int(choice) <= len(hosts):
        return hosts[int(choice) - 1]
    return choice


def detect_route(env, port, domain=None, choose=None):
    """Find the HTTPS site to authorize: (domain, source, nginx, config, layout)."""
    nginx = nginx_binary()
    files = split_dump(manager.run('sudo', nginx, '-T', capture=True))
    if domain:
        source = '--domain'
    elif origin_hostname(env):
        domain, source = origin_hostname(env), 'PUBLIC_ORIGIN'
    else:
        hosts = tls_proxy_hostnames(files, port)
        manager.require(hosts, f'no HTTPS Nginx site proxies location / to 127.0.0.1:{port}')
        if len(hosts) == 1:
            domain, source = hosts[0], 'Nginx'
        else:
            domain, source = choose(hosts), 'selected'
    verify_domain(domain, env)
    name, _ = locate_route(files, domain, port)
    layout, config = config_layout(files, name)
    for name in files:
        file = Path(name)
        root_owned(file.parent.resolve())
        root_owned(file.resolve())
        manager.require(file.lstat().st_uid == 0, 'Untrusted configuration link')
    return domain, source, nginx, config, layout


def open_terminal():
    """Return (reader, writer) for the controlling terminal, or None without one.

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


def ask(reader, writer, text):
    writer.write(text)
    writer.flush()
    return reader.readline().strip().lower() in ('y', 'yes')


def grant_lines(web):
    if web:
        return (
            '  授权 / Grants:   root 修复器仅可对此站点执行 check/status/apply/rollback/commit 固定操作\n'
            '                   a root-owned helper limited to check/status/apply/rollback/commit on this site\n'
        )
    return (
        '  安装 / Installs: 仅供此站点使用的 root 修复器，只能以你本人的 sudo 运行（不授予免密规则）\n'
        '                   a root-owned helper for this site, run only with your own sudo (no passwordless rule)\n'
    )


def configure(args, settings, domain=None, web=True):
    """Set up repair for this host: reuse, upgrade, migrate or authorize once.

    web=True grants the deployment user's passwordless helper rule, so the
    console's Repair now works. web=False (terminal repair-ip) installs only
    the helper and its plan; the administrator's own sudo runs it. Returns
    True when a usable helper and plan are in place.
    """
    host = manager.detect_host(args.host)
    unit = args.systemd
    helper = helper_for(host, unit)
    path, original, env, port = live_env(host, unit)
    planfile = settings / 'proxy-repair.json'
    explicit = bool(domain) or not web
    if (planfile.exists() or planfile.is_symlink()) and not (
        helper.parent.exists() or helper.parent.is_symlink()
    ):
        # The helper was removed by hand: the private plan alone grants nothing.
        manager.require(
            not policy_for(helper).exists() and not policy_for(helper).is_symlink(),
            'Repair sudo rule without its helper requires administrator review',
        )
        planfile.unlink()
    if planfile.exists() or planfile.is_symlink():
        plan = read_plan(settings)
        verify_domain(plan['domain'], env)
        manager.require(
            port == plan['port'] and (not domain or domain == plan['domain']),
            'Existing authorization is bound to another route',
        )
        state = helper_state(helper)
        manager.require(
            state != 'unknown',
            'Installed repair helper matches no release; administrator review required',
        )
        if state in USABLE:
            if not web:
                helper_call(helper, 'check', admin=True)
                return True
            try:
                helper_status(helper)
                fixed_sudo(helper, 'check')
                print('Web proxy repair: existing fixed authorization reused and verified')
                return True
            except HelperFailed as exc:
                # A missing or protocol 1 sudo rule is re-granted below.
                if exc.code != 'repair-not-authorized':
                    raise
        return reauthorize(helper, plan, explicit, web)
    trusted = env.get(KEYS[0], 'disabled') not in ('', 'disabled') or bool(env.get(KEYS[2]))
    # Only an administrator at the host terminal can grant this authority.
    terminal = open_terminal()
    if terminal is None:
        if explicit:
            raise manager.InstallError('Host terminal required for repair authorization')
        return False
    reader, writer = terminal
    user = pwd.getpwuid(os.getuid()).pw_name
    with reader, writer:
        if trusted:
            try:
                legacy = legacy_terminal_repair(host, env, port, domain)
            except (manager.InstallError, ValueError) as exc:
                legacy = None
                print('Web proxy repair: existing proxy trust not recognized (' + str(exc) + ').')
            if not legacy:
                message = 'This host already trusts a proxy that the installer did not configure; it is kept unchanged.'
                if explicit:
                    raise manager.InstallError(message)
                print('Web proxy repair: ' + message)
                return False
            domain = legacy['domain']
            if not ask(
                reader,
                writer,
                '\n迁移终端 IP 修复 / Migrate terminal IP repair\n'
                f'  域名 / Domain:   {domain}\n'
                f'  站点 / Site:     {legacy["config"]}  ({legacy["layout"]})\n'
                f'  后端 / Backend:  127.0.0.1:{port} · {unit}\n'
                '  沿用现有代理凭证与 .env，改由固定修复器管理，日后可完整撤销。\n'
                '  Keeps the existing proxy proof and .env; the fixed helper manages them from now on and can remove them.\n'
                + grant_lines(web)
                + '迁移？ / Migrate? (y/N) [N]: ',
            ):
                if explicit:
                    raise manager.InstallError('Migration declined')
                print(
                    'Web proxy repair: terminal repair kept unchanged; migrate later with the authorize-repair command.'
                )
                return False
            token = env[KEYS[2]]
            nginx, config = legacy['nginx'], legacy['config']
        else:
            try:
                domain, source, nginx, config, layout = detect_route(
                    env, port, domain, lambda hosts: choose_hostname(reader, writer, hosts)
                )
            except RepairSkipped:
                print(
                    'Web proxy repair: skipped; authorize later with the authorize-repair command.'
                )
                return False
            except (manager.InstallError, ValueError) as exc:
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
            if not ask(
                reader,
                writer,
                ('\n后台一键 IP 修复 / Web IP repair\n' if web else '\nIP 修复 / IP repair\n')
                + f'  域名 / Domain:   {domain}  ({origin})\n'
                f'  站点 / Site:     {config}  ({layout})\n'
                f'  后端 / Backend:  127.0.0.1:{port} · {unit}\n'
                + grant_lines(web)
                + '仅限 Nginx 直接接收访客连接（无 CDN/上游代理）；不会自动启用白名单。\n'
                'Only for Nginx receiving visitors directly (no CDN or upstream proxy). Never enables the allowlist.\n'
                '授权？ / Authorize? (y/N) [N]: ',
            ):
                if explicit:
                    raise manager.InstallError('Repair authorization declined')
                print(
                    'Web proxy repair: not authorized; authorize later with the authorize-repair command.'
                )
                return False
            token = secrets.token_hex(32)
            legacy = None
    plan = {'domain': domain, 'port': port, 'token': token}
    private = {**plan, 'nginx': str(nginx), 'config': str(config), 'identity': helper.parent.name}
    install_authorization(helper, private, user, web)
    if legacy:
        try:
            migrate_terminal_repair(helper, legacy, port)
        except BaseException:
            remove_authorization(helper)
            raise
    atomic_env(planfile, json.dumps(plan))
    if legacy:
        print('Web proxy repair: terminal repair migrated / 终端修复已迁移')
    elif web:
        print('Web proxy repair: authorized / 后台一键 IP 修复已授权')
    return True


def install_authorization(helper, private, user, web):
    """Create the helper directory, code and plan; with web, also the sudo rule.

    Only creates a directory that did not exist, and removes it again if a
    step fails. Nothing in Nginx has changed at this point.
    """
    manager.require(
        not helper.parent.exists() and not helper.parent.is_symlink(),
        'An earlier web repair helper exists without its plan; remove it with "install.sh source revoke-repair" first',
    )
    manager.require(
        not policy_for(helper).exists() and not policy_for(helper).is_symlink(),
        'Existing repair sudoers rule requires review',
    )
    root_owned(ROOT.parent)
    if ROOT.exists() or ROOT.is_symlink():
        manager.require(not ROOT.is_symlink(), 'Invalid helper directory')
        root_owned(ROOT)
    else:
        manager.run('sudo', 'install', '-d', '-o', 'root', '-g', 'root', '-m', '0755', ROOT)
    manager.run('sudo', 'install', '-d', '-o', 'root', '-g', 'root', '-m', '0755', helper.parent)
    try:
        root_owned(helper.parent)
        with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
            plan = Path(work) / 'plan.json'
            plan.write_text(json.dumps(private))
            plan.chmod(0o600)
            for name, src, mode in HELPER_FILES:
                manager.run(
                    'sudo',
                    'install',
                    '-o',
                    'root',
                    '-g',
                    'root',
                    '-m',
                    mode,
                    manager.ROOT / src,
                    helper.parent / name,
                )
            manager.run(
                'sudo',
                'install',
                '-o',
                'root',
                '-g',
                'root',
                '-m',
                '0600',
                plan,
                helper.parent / 'plan.json',
            )
        if web:
            install_rule(helper, user)
            fixed_sudo(helper, 'check')
        else:
            helper_call(helper, 'check', admin=True)
    except BaseException:
        remove_authorization(helper)
        print('Repair authorization incomplete; retry from the host terminal.')
        raise


def remove_authorization(helper):
    """Undo install_authorization: the rule and the directory it created."""
    subprocess.run(['sudo', 'rm', '-f', '--', str(policy_for(helper))], check=False)
    subprocess.run(['sudo', 'rm', '-rf', '--', str(helper.parent)], check=False)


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
    token = env.get(KEYS[2], '')
    if (
        env.get(KEYS[0]) != 'trusted-proxy'
        or env.get(KEYS[1]) != '127.0.0.1'
        or not TOKEN_RE.fullmatch(token)
    ):
        return None
    nginx = nginx_binary()
    files = split_dump(manager.run('sudo', nginx, '-T', capture=True))
    found = [(name, match) for name, text in files.items() for match in LEGACY_LINE.finditer(text)]
    if len(found) != 1:
        return None
    name, match = found[0]
    line = match.group(0)
    sanitized = {n: (t.replace(line, '', 1) if n == name else t) for n, t in files.items()}
    names = [domain] if domain else tls_proxy_hostnames(sanitized, port)
    names = [
        d
        for d in names
        if DOMAIN_RE.fullmatch(d or '')
        and hashlib.sha256((str(host) + '\0' + d).encode()).hexdigest()[:16] == match.group(2)
    ]
    if len(names) != 1:
        return None
    domain = names[0]
    verify_domain(domain, env)
    route, _ = locate_route(sanitized, domain, port)
    manager.require(
        Path(route).resolve() == Path(name).resolve(),
        'Terminal repair is not in the site that serves this domain',
    )
    layout, config = config_layout(sanitized, route)
    private = {str(directory) for directory in LEGACY_PRIVATE_DIRS}
    for file in files:
        # Includes in the root-only private directories cannot even be
        # inspected by this user; the proof's content is compared through
        # sudo below instead.
        if str(Path(file).parent) in private:
            continue
        root_owned(Path(file).parent.resolve())
        root_owned(Path(file).resolve())
    include = Path(match.group(1))
    manager.require(
        manager.run('sudo', 'cat', '--', include, capture=True) == private_header(token),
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
    manager.run('sudo', 'install', '-o', 'root', '-g', str(gid), '-m', mode, source, staged)
    manager.run('sudo', 'mv', '-f', '-T', '--', staged, target)


def proof_check(domain):
    """The real HTTPS route must overwrite forged headers with the private proof."""
    result = manager.run(
        'curl',
        '--silent',
        '--show-error',
        '--fail',
        '--max-time',
        '10',
        '--noproxy',
        '*',
        '--interface',
        '127.0.0.2',
        '--resolve',
        domain + ':443:127.0.0.1',
        '--header',
        'X-Electerm-Client-IP: 203.0.113.254',
        '--header',
        'X-Electerm-Proxy-Token: invalid-probe',
        '--output',
        '/dev/null',
        '--write-out',
        '%{http_code}',
        'https://' + domain + '/captcha-settings/proxy-check',
        capture=True,
    )
    manager.require(result.strip() == '204', 'HTTPS proxy proof check failed')


def migrate_terminal_repair(helper, legacy, port):
    """Point the terminal repair's include line at the helper's own include.

    Same proof token, same .env: only the include path changes, so the
    helper recognizes the repair as its own (and can later remove it). The
    administrator's sudo performs it; any failure restores the site.
    """
    config, old_include = legacy['config'], legacy['include']
    include = PRIVATE_DIR / (helper.parent.name + '.conf')
    old = manager.run('sudo', 'cat', '--', config, capture=True)
    manager.require(
        old.rstrip('\n') == legacy['text'].rstrip('\n') and old.count(legacy['line']) == 1,
        'Nginx site changed during migration; retry',
    )
    st = config.stat()
    mode, gid = format(stat.S_IMODE(st.st_mode), '04o'), st.st_gid
    changed = False
    with tempfile.TemporaryDirectory(prefix='captcha-plus-migrate-') as work:
        work = Path(work)
        (work / 'proof').write_text(private_header(legacy['token']))
        (work / 'proof').chmod(0o600)
        (work / 'site').write_text(old.replace(legacy['line'], include_line(include), 1))
        (work / 'original').write_text(old)
        try:
            if not PRIVATE_DIR.exists():
                manager.run(
                    'sudo', 'install', '-d', '-o', 'root', '-g', 'root', '-m', '0700', PRIVATE_DIR
                )
            install_root_file(work / 'proof', include, '0600')
            install_root_file(work / 'site', config, mode, gid)
            changed = True
            manager.run('sudo', legacy['nginx'], '-t')
            manager.run('sudo', 'systemctl', 'reload', 'nginx.service')
            proof_check(legacy['domain'])
        except BaseException:
            if changed:
                install_root_file(work / 'original', config, mode, gid)
                subprocess.run(['sudo', 'systemctl', 'reload', 'nginx.service'], check=False)
            if include != old_include:
                subprocess.run(['sudo', 'rm', '-f', '--', str(include)], check=False)
            print('Migration failed; the terminal repair was restored.')
            raise
    if include != old_include:
        manager.run('sudo', 'rm', '-f', '--', old_include)
    # v0.6.4 kept its include in a directory of its own.
    if old_include.parent != PRIVATE_DIR:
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
    manager.require(os.geteuid() != 0, 'Run as the existing deployment user, not root')
    host = manager.detect_host(args.host)
    unit = args.systemd
    destination = (
        Path(args.extension_dir).expanduser().absolute()
        if args.extension_dir
        else host.parent / 'electerm-web-captcha-plus-installed'
    )
    manager.require(
        manager.managed(destination)
        and tuple(map(int, manager.version(destination).split('.'))) >= (0, 6, 6),
        'Upgrade the installed extension to v0.6.6 or later first',
    )
    settings = settings_path(parse_env((host / '.env').read_text()), host)
    manager.require(
        settings.is_dir()
        and not settings.is_symlink()
        and settings.stat().st_uid == os.getuid()
        and not settings.stat().st_mode & 0o077,
        'Private extension settings directory required; start the service once after installing',
    )
    if not configure(args, settings, args.domain, web=False):
        raise manager.InstallError('Repair not configured')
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
    repair_job(
        settings,
        destination,
        command,
        lambda phase: print('Repair:', stages.get(phase, phase), flush=True),
        admin=True,
    )
    print(
        'Proxy repair complete. Refresh Access protection and confirm the displayed IP before adding it to the whitelist.'
    )


def install_helper_files(helper):
    """Replace the helper code atomically, file by file; plan and backups are kept."""
    for name, src, mode in HELPER_FILES:
        staged = helper.parent / ('.' + name + '.new')
        manager.run(
            'sudo', 'install', '-o', 'root', '-g', 'root', '-m', mode, manager.ROOT / src, staged
        )
        manager.run('sudo', 'mv', '-f', '-T', '--', staged, helper.parent / name)
    manager.require(helper_state(helper) == 'current', 'Helper upgrade did not complete')


def existing_rule(helper, user):
    """True if an installer-written rule (either protocol) exists; refuse anything else."""
    policy = policy_for(helper)
    if not policy.exists() and not policy.is_symlink():
        return False
    manager.require(not policy.is_symlink(), 'Existing custom repair policy preserved')
    root_owned(policy)
    manager.require(
        manager.run('sudo', 'cat', policy, capture=True)
        in (rule(user, helper), rule(user, helper, V1_ACTIONS)),
        'Existing custom repair policy preserved',
    )
    return True


def install_rule(helper, user):
    policy = policy_for(helper)
    existing_rule(helper, user)
    visudo = shutil.which('visudo') or '/usr/sbin/visudo'
    with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
        candidate = Path(work) / policy.name
        candidate.write_text(rule(user, helper))
        candidate.chmod(0o440)
        manager.run('sudo', visudo, '-cf', candidate)
        # sudo ignores sudoers.d names containing '.', so the staged copy is inert.
        staged = policy.parent / ('.' + policy.name + '.new')
        manager.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440', candidate, staged)
        manager.run('sudo', 'mv', '-f', '-T', '--', staged, policy)
    manager.run('sudo', visudo, '-c')


def reauthorize(helper, plan, explicit, web=True):
    """Terminal-only, consented upgrade of an earlier helper, or a grant for an existing one.

    Upgrades replace protocol 1 files (v0.6.6, v0.6.7) and keep any sudo rule
    current; web additionally grants the passwordless rule. Returns True when
    repair is usable afterwards.
    """
    upgrade = helper_state(helper) not in USABLE
    terminal = open_terminal()
    if terminal is None:
        print(
            'Web proxy repair: re-authorization required; run "install.sh source authorize-repair --domain '
            + plan['domain']
            + '" in the host terminal once.'
        )
        if explicit:
            raise manager.InstallError('Host terminal required for repair re-authorization')
        return False
    reader, writer = terminal
    user = pwd.getpwuid(os.getuid()).pw_name
    rule_wanted = web or existing_rule(helper, user)
    with reader, writer:
        if upgrade:
            text = (
                '\n后台一键 IP 修复：特权修复器升级 / Web IP repair: privileged helper upgrade\n'
                f'  域名 / Domain:   {plan["domain"]}\n'
                '  新版在 Nginx 解析前校验每个配置文件及其目录归 root 所有，并增加只读状态查询与中断恢复。\n'
                '  The new helper checks that every Nginx file and directory is root-owned before Nginx parses it,\n'
                '  and adds a read-only status operation used to recover interrupted repairs.\n'
                + grant_lines(rule_wanted)
                + '升级？ / Upgrade? (y/N) [N]: '
            )
        else:
            text = (
                '\n后台一键 IP 修复 / Web IP repair\n'
                f'  域名 / Domain:   {plan["domain"]}  (已安装的修复器 / existing helper)\n'
                + grant_lines(True)
                + '授权？ / Authorize? (y/N) [N]: '
            )
        if not ask(reader, writer, text):
            if explicit:
                raise manager.InstallError('Repair re-authorization declined')
            print(
                'Web proxy repair: not re-authorized; web repair stays unavailable until authorize-repair is run.'
            )
            return False
    if upgrade:
        install_helper_files(helper)
    if rule_wanted:
        install_rule(helper, user)
        helper_status(helper)
        fixed_sudo(helper, 'check')
    else:
        helper_call(helper, 'check', admin=True)
    print(
        'Web proxy repair: helper upgraded and re-authorized / 网页修复器已升级并重新授权'
        if upgrade
        else 'Web proxy repair: authorized / 后台一键 IP 修复已授权'
    )
    return True


ENV_BACKUP_PREFIX = '.captcha-plus-proxy-backup-'


def prune_env_backups(host, keep):
    """After a verified repair, keep the newest `keep` private .env copies."""
    backups = []
    for entry in host.iterdir():
        if (
            entry.name.startswith(ENV_BACKUP_PREFIX)
            and not entry.is_symlink()
            and entry.is_dir()
            and entry.stat().st_uid == os.getuid()
        ):
            backups.append((entry.stat().st_mtime_ns, entry))
    for _, entry in sorted(backups, reverse=True)[max(1, keep) :]:
        shutil.rmtree(entry)


def repair_job(settings, destination, command, progress, admin=False):
    """The fixed repair: back up .env, apply through the helper, restart, prove, commit.

    The worker runs it with the deployment user's passwordless rule;
    terminal repair-ip runs it with the administrator's own sudo (admin).
    """

    def helper_op(action):
        return helper_call(helper, action, admin=admin)

    if command[:2] != ['source', 'upgrade']:
        raise JobError('repair-not-authorized')
    host = Path(command[command.index('--host') + 1]).resolve()
    unit = command[command.index('--systemd') + 1]
    helper = helper_for(host, unit)
    if helper_state(helper) not in USABLE:
        raise JobError('helper-upgrade-required')
    with failing_as('repair-plan-invalid'):
        plan = read_plan(settings)
    domain = plan['domain']
    with contextlib.ExitStack() as stack:
        with failing_as('installer-busy'):
            stack.enter_context(manager.operation_lock(host / '.captcha-plus-install.lock'))
        with failing_as('host-config-changed'):
            path, original, env, port = live_env(host, unit)
            verify_domain(domain, env)
            manager.require(port == plan['port'], 'Listener changed since authorization')
            expected = dict(zip(KEYS, ('trusted-proxy', '127.0.0.1', plan['token'])))
            manager.require(
                (env.get(KEYS[0], 'disabled') in ('', 'disabled') and not env.get(KEYS[2]))
                or all(env.get(k) == v for k, v in expected.items()),
                'Existing trust differs from authorized plan',
            )
        with failing_as('env-update-failed'):
            new = edit_env(original, expected, parse_env)
        progress('backup')
        with failing_as('env-update-failed'):
            backup = Path(tempfile.mkdtemp(prefix=ENV_BACKUP_PREFIX, dir=host))
            atomic_env(backup / 'env', original)
            # Lets a restarted worker undo exactly this job (recover_repair).
            atomic_env(
                settings / JOURNAL,
                json.dumps(
                    {'backup': backup.name, 'original': sha256(original), 'updated': sha256(new)}
                ),
            )
        control = manager.SystemdControl(unit)
        changed = False
        attempted = False
        applied = False
        try:
            progress('install')
            with failing_as('helper-check-failed'):
                helper_op('check')
            with failing_as('helper-apply-failed'):
                helper_op('apply')
            applied = True
            if path.read_text() != original:
                raise JobError('host-config-changed')
            if not all(env.get(k) == v for k, v in expected.items()):
                with failing_as('env-update-failed'):
                    atomic_env(path, new)
                    changed = True
                attempted = True
                with failing_as('service-restart-failed'):
                    control.command('stop')
                    control.command('start')
            progress('health')
            with failing_as('health-check-failed'):
                manager.check_source_http(unit, ('127.0.0.1', port, ''))
            with failing_as('proxy-proof-failed'):
                proof_check(domain)
            with failing_as('helper-apply-failed'):
                helper_op('commit')
        except BaseException as exc:
            failures = []

            def recover(fn):
                try:
                    fn()
                except Exception as e:
                    failures.append(type(e).__name__)

            if changed:
                recover(lambda: atomic_env(path, original))
            if applied:
                recover(lambda: helper_op('rollback'))
            if attempted:
                recover(lambda: control.command('stop'))
                recover(lambda: control.command('start'))
            if failures:
                print('Proxy repair rollback incomplete; inspect host logs and backups', flush=True)
                if isinstance(exc, Exception):
                    raise JobError('rollback-incomplete') from exc
            else:
                (settings / JOURNAL).unlink(missing_ok=True)
            raise
        (settings / JOURNAL).unlink(missing_ok=True)
        prune_env_backups(host, manager.keep_backups())


def read_journal(settings):
    path = settings / JOURNAL
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        manager.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == os.getuid()
            and not s.st_mode & 0o077
            and s.st_size <= 4096,
            'Invalid repair journal',
        )
        record = json.loads(f.read(4097))
    manager.require(
        set(record) == {'backup', 'original', 'updated'}
        and re.fullmatch(re.escape(ENV_BACKUP_PREFIX) + r'[A-Za-z0-9_]+', record['backup'])
        and all(re.fullmatch(r'[a-f0-9]{64}', record[k]) for k in ('original', 'updated')),
        'Invalid repair journal',
    )
    return record


def recover_repair(settings, command):
    """Undo a repair-ip job the worker was running when it died.

    Called by a restarted worker before it accepts new jobs. Returns
    'completed' when the job had already committed, otherwise 'recovered'.
    The helper restores the site only while its own journal is pending, and
    only if the site still matches the digests it recorded; .env is restored
    only if it still holds exactly what this job wrote.
    """
    if command[:2] != ['source', 'upgrade']:
        raise JobError('repair-not-authorized')
    host = Path(command[command.index('--host') + 1]).resolve()
    unit = command[command.index('--systemd') + 1]
    helper = helper_for(host, unit)
    with failing_as('repair-plan-invalid'):
        record = read_journal(settings)
    if helper_state(helper) not in USABLE:
        raise JobError('helper-upgrade-required')
    with failing_as('helper-check-failed'):
        pending = helper_status(helper)['pending']
    if pending:
        with failing_as('rollback-incomplete'):
            fixed_sudo(helper, 'rollback')
    outcome = 'recovered'
    control = manager.SystemdControl(unit)
    if record:
        path = host / '.env'
        with failing_as('rollback-incomplete'):
            current = sha256(path.read_text())
            if current == record['updated'] and not pending:
                outcome = 'completed'
            elif current == record['updated']:
                saved = (host / record['backup'] / 'env').read_text()
                manager.require(sha256(saved) == record['original'], 'Repair backup changed')
                atomic_env(path, saved)
                control.command('stop')
            else:
                manager.require(current == record['original'], '.env changed outside the repair')
        (settings / JOURNAL).unlink()
    with failing_as('service-restart-failed'):
        control.command('start')
    return outcome


def revoke(args):
    """Remove the web repair completely: sudo rule, helper, site change and plan.

    Used by uninstall and by `source revoke-repair`. The sudo rule goes
    first, so nothing new can start; the helper then undoes the Nginx change
    with the administrator's own sudo (refusing a site edited since the
    repair) and deletes itself. .env loses the proxy keys only if they still
    hold the authorized values. Returns True if .env changed.
    """
    if not args.systemd:
        return False
    host = manager.detect_host(args.host)
    unit = args.systemd
    helper = helper_for(host, unit)
    user = pwd.getpwuid(os.getuid()).pw_name
    if existing_rule(helper, user):
        manager.run('sudo', 'rm', '--', policy_for(helper))
        print('Web proxy repair: passwordless helper rule removed')
    if helper.parent.exists() or helper.parent.is_symlink():
        manager.require(not helper.parent.is_symlink(), 'Invalid helper directory')
        root_owned(helper.parent)
        state = helper_state(helper)
        manager.require(
            state != 'unknown',
            'Installed repair helper matches no release; it was left for administrator review',
        )
        # Protocol 1 helpers cannot revoke; the known files are replaced first.
        if state == 'upgradable':
            install_helper_files(helper)
        helper_call(helper, 'revoke', admin=True)
        print('Web proxy repair: Nginx site restored; helper, plan and backups removed')
    envfile = host / '.env'
    settings = settings_path(parse_env(envfile.read_text()), host)
    planfile = settings / 'proxy-repair.json'
    changed = False
    if planfile.exists() or planfile.is_symlink():
        plan = read_plan(settings)
        text = envfile.read_text()
        env = parse_env(text)
        if all(
            env.get(k) == v for k, v in zip(KEYS, ('trusted-proxy', '127.0.0.1', plan['token']))
        ):
            atomic_env(envfile, remove_env(text, KEYS, parse_env))
            changed = True
            print('Web proxy repair: proxy trust removed from .env')
        planfile.unlink()
        (settings / JOURNAL).unlink(missing_ok=True)
    return changed
