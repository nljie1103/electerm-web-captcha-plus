"""Find the Nginx site that proxies the public hostname to the host."""

import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import proxy_config
from manager import common, lang

from . import repair_plan


class RepairSkipped(Exception):
    """The administrator chose not to authorize web repair now."""


# Chinese wording of proxy_config's refusals (the English is the exception text).
REFUSALS = {
    'real-ip-trust-broad': (
        '真实 IP 还原信任了任何人都能连接的地址',
        '只信任 CDN 公布的地址段（Cloudflare 见 https://www.cloudflare.com/ips/）、负载均衡器的确切地址或本机代理',
    ),
    'real-ip-trusts-probe': (
        '真实 IP 还原信任了修复检查所用的本机地址',
        '按确切地址信任本机代理（例如 set_real_ip_from 127.0.0.1;），不要信任整个地址段',
    ),
    'real-ip-recursive-cdn': (
        '对 Cloudflare 递归解析 X-Forwarded-For，可经由 Cloudflare 本身伪造',
        '改用 real_ip_header CF-Connecting-IP（或设置 real_ip_recursive off）',
    ),
    'real-ip-header-forgeable': (
        'Cloudflare 会原样转发客户端发来的这个请求头',
        '对 Cloudflare 使用 real_ip_header CF-Connecting-IP（未设置 real_ip_header 时 Nginx 读取 X-Real-IP）',
    ),
    'inherit-changed': (
        '所选 location 的请求头继承规则被修改',
        '从本站点的作用域中移除该指令，或手动配置代理证明',
    ),
    'proxy-protocol-socket': (
        '本站点的 HTTPS 监听端口通过 PROXY protocol 接收连接',
        '让站点使用不带 proxy_protocol 的监听端口，或手动配置代理证明（自动检查连接时不发送 PROXY 头）',
    ),
    'nested-block': (
        '代理 location 中的嵌套块可能改变转发的请求头',
        '把它移出 location /，或手动配置代理证明',
    ),
    'location-include': (
        '代理 location 引入了其他文件',
        '把引入的指令直接写进该 location，或手动配置代理证明',
    ),
    'headers-inherited': (
        '代理 location 继承上级的请求头；在其中添加请求头会终止这种继承',
        '把继承的 proxy_set_header 行复制到 location / 中，再运行修复',
    ),
    'headers-missing': (
        '代理 location 没有设置任何 proxy_set_header',
        '在 location / 中至少加入 proxy_set_header Host $host;，再运行修复',
    ),
    'proof-exists': (
        '代理 location 已经设置了代理证明请求头',
        '删除手动添加的 X-Electerm-* 行，或保留手动配置',
    ),
    'route-ambiguous': (
        '无法唯一确定该域名转发到本服务的 location /',
        '让该站点只保留一个转发到后端的 HTTPS location /',
    ),
    'route-missing': (
        '没有找到该域名转发到本服务的 HTTPS location /',
        '站点需要一个 HTTPS server 块（listen 443 ssl），其 location / 转发到后端回环端口',
    ),
}
SCOPES = {'http': 'http', 'server': 'server', 'location': 'location', 'socket': '监听端口'}


def describe(exc, language=None):
    """An actionable, localized explanation of a refused route (no secrets: directives are redacted)."""
    d = exc.detail
    language = language or lang.current()
    zh, zh_remedy = REFUSALS.get(d['kind'], (None, None))
    if d.get('line'):
        place_en = f'{d["file"]} line {d["line"]}'
        place_zh = f'{d["file"]} 第 {d["line"]} 行'
    else:
        place_en = place_zh = d.get('file') or '-'
    scope = d.get('scope')
    if scope:
        place_en += f' ({scope} level{", inherited by the selected location" if d.get("inherited") else ""})'
        place_zh += f'（{SCOPES.get(scope, scope)} 级{"，被所选 location 继承" if d.get("inherited") else ""}）'
    en = (
        'Automatic proxy repair is not possible: ' + exc.args[0] + '\n'
        f'  Directive: `{d["directive"]}`\n  Location: {place_en}\n  Remedy: {d["remedy"]}'
    )
    if not zh:
        return en
    zh_text = (
        '无法自动完成反向代理修复：' + zh + '\n'
        f'  指令：`{d["directive"]}`\n  位置：{place_zh}\n  处理：{zh_remedy}'
    )
    return zh_text if language == 'zh' else en if language == 'en' else zh_text + '\n' + en


def real_ip_text(info):
    """The real-IP restoration analyze_route found, for the plan."""
    if not info:
        return '真实 IP：未还原（直接连接方即访客） / real IP: not restored (the connecting peer is the visitor)'
    names = {
        'cloudflare': ('Cloudflare', 'Cloudflare'),
        'local': ('本机或内网代理', 'local or private proxies'),
        'proxy': ('指定代理地址', 'exact proxy addresses'),
    }
    kinds = [names[k] for k in ('cloudflare', 'local', 'proxy') if k in info['trusted']]
    header = info['header'] + (' (recursive)' if info['recursive'] else '')
    return (
        f'真实 IP：信任{"、".join(k[0] for k in kinds)}发送的 {header}（{info["scope"]} 级） / '
        f'real IP: {header} from {", ".join(k[1] for k in kinds)} ({info["scope"]} level)'
    )


def route(files, domain, port):
    """proxy_config.analyze_route, with refusals explained for the administrator."""
    try:
        return proxy_config.analyze_route(files, domain, port)
    except proxy_config.ConfigError as exc:
        if exc.detail:
            raise common.InstallError(describe(exc), exc.code) from None
        raise


def nginx_master():
    """(pid, how) of the running nginx.service master, as the root helper selects it.

    A native unit names its master as MainPID; a unit systemd generates from
    an init script (BT/aaPanel) has none, and its master is the only root
    Nginx master in the unit's control group (proxy_config.select_master).
    """
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'nginx.service']).returncode:
        raise common.InstallError('no active nginx.service')
    show = dict(
        line.split('=', 1)
        for line in common.run(
            'systemctl',
            'show',
            'nginx.service',
            '-p',
            'MainPID',
            '-p',
            'ControlGroup',
            capture=True,
        ).splitlines()
        if '=' in line
    )
    pid = show.get('MainPID', '').strip()
    common.require(pid.isdecimal(), 'nginx.service reports no main process ID')
    try:
        members = (
            set()
            if int(pid) > 0
            else proxy_config.unit_processes(show.get('ControlGroup', '').strip())
        )
        master, _, how = proxy_config.select_master(int(pid), members)
    except proxy_config.ConfigError as exc:
        if int(pid) != 0:
            raise common.InstallError(str(exc)) from None
        return panel_candidate(exc)
    return master, how


def read_exe(pid):
    """/proc/<pid>/exe of a root process, read with the administrator's sudo (None if gone)."""
    try:
        return common.run(
            'sudo', 'readlink', '-e', '--', '/proc/' + str(pid) + '/exe', capture=True
        ).strip()
    except subprocess.CalledProcessError:
        return None


def panel_candidate(reason, proc=Path('/proc')):
    """(pid, 'panel') of a BT/aaPanel master the panel restarted outside nginx.service.

    What the deployment user can see: one root Nginx master daemon (parent
    PID 1) whose executable is the panel's binary. The root helper repeats
    the whole identification as root (the very file, namespaces, compiled
    configuration, ownership) before it acts; this only finds the site.
    """
    masters = []
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        found = proxy_config.process(int(entry.name), proc)
        if (
            found
            and found['root']
            and found['ppid'] == 1
            and found['title'].startswith(proxy_config.MASTER_TITLE)
            and read_exe(entry.name) == str(proxy_config.PANEL_BINARY)
        ):
            masters.append(int(entry.name))
    if len(masters) != 1:
        raise common.InstallError(
            str(reason)
            if not masters
            else 'nginx.service holds no Nginx master and more than one BT/aaPanel master is running'
        ) from None
    return masters[0], 'panel'


def nginx_binary():
    """Binary of the running nginx.service master.

    /proc/<pid>/exe of a root process is unreadable to the deployment user
    (Path.resolve would silently return the link itself), so it is read with
    the administrator's sudo, exactly as the root helper later checks it.
    """
    pid, _ = nginx_master()
    binary = read_exe(pid)
    common.require(
        binary is not None,
        'cannot identify the running Nginx binary; reload Nginx after a package upgrade',
    )
    common.require(
        binary.startswith('/') and '\n' not in binary, 'cannot identify the running Nginx binary'
    )
    nginx = Path(binary)
    proxy_config.root_owned(nginx)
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
        and proxy_config.DOMAIN_RE.fullmatch(host)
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
            nodes = proxy_config.tree(text)
        except ValueError:
            continue
        for server in proxy_config.walk(nodes):
            if server['args'] != ['server'] or server['children'] is None:
                continue
            if not any(
                len(d['args']) >= 3
                and re.fullmatch(r'(?:.*:)?443', d['args'][1])
                and 'ssl' in d['args'][2:]
                for d in proxy_config.directives(server, 'listen')
            ):
                continue
            try:
                locations = proxy_config.server_locations(files, server)
            except ValueError:
                continue
            if not any(
                location['args'] in (['location', '/'], ['location', '^~', '/'])
                and any(
                    p['args'][1:] in backend
                    for p in proxy_config.directives(location, 'proxy_pass')
                )
                for _, location in locations
            ):
                continue
            hosts.update(
                name.lower()
                for d in proxy_config.directives(server, 'server_name')
                for name in d['args'][1:]
                if proxy_config.DOMAIN_RE.fullmatch(name.lower())
            )
    return sorted(hosts)


def choose_hostname(reader, writer, hosts):
    """Kept for callers of earlier releases; a deployment is never chosen by domain."""
    raise RepairSkipped()


MAX_SITES = 16


def detect_sites(env, port, domain=None):
    """Every HTTPS site in front of one deployment, judged one by one.

    Returns {'sites': [{'domain', 'config', 'real_ip'}], 'source', 'nginx',
    'layout', 'skipped': [(domain, reason)]}. All hostnames whose
    location / proxies to the deployment's port belong to that one
    deployment: they are repaired together, never offered as separate
    choices. --domain names one site; a PUBLIC_ORIGIN keeps sign-in to its
    own hostname, so the others are listed as skipped with the reason. A
    hostname whose route fails the strict checks is skipped with the
    refusal and left unchanged; at least one must pass.
    """
    nginx = nginx_binary()
    files = proxy_config.split_dump(common.run('sudo', nginx, '-T', capture=True))
    hosts = tls_proxy_hostnames(files, port)
    skipped = []
    if domain:
        names, source = [domain], '--domain'
    elif origin_hostname(env):
        names, source = [origin_hostname(env)], 'PUBLIC_ORIGIN'
        skipped = [
            (h, 'PUBLIC_ORIGIN names ' + names[0] + ' / PUBLIC_ORIGIN 指定了 ' + names[0])
            for h in hosts
            if h != names[0]
        ]
    else:
        common.require(hosts, f'no HTTPS Nginx site proxies location / to 127.0.0.1:{port}')
        names, source = hosts, 'Nginx'
    common.require(
        len(names) <= MAX_SITES, f'More than {MAX_SITES} HTTPS sites proxy to this service'
    )
    sites, layout, first_error = [], None, None
    for name in names:
        try:
            repair_plan.verify_domain(name, env)
            found = route(files, name, port)
            site_layout, config = proxy_config.config_layout(files, found['name'])
        except (common.InstallError, ValueError) as exc:
            # One explicit or PUBLIC_ORIGIN site: its refusal is the answer.
            if len(names) == 1:
                raise
            first_error = first_error or exc
            skipped.append((name, str(exc)))
            continue
        layout = layout or site_layout
        sites.append({'domain': name, 'config': config, 'real_ip': found['real_ip']})
    if not sites:
        raise first_error
    for name in files:
        file = Path(name)
        proxy_config.root_owned(file.parent.resolve())
        proxy_config.root_owned(file.resolve())
        common.require(file.lstat().st_uid == 0, 'Untrusted configuration link')
    return {
        'sites': sites,
        'source': source,
        'nginx': nginx,
        'layout': layout,
        'skipped': skipped,
    }


def detect_route(env, port, domain=None, choose=None):
    """The first site of detect_sites: (domain, source, nginx, config, layout, real_ip)."""
    found = detect_sites(env, port, domain)
    site = found['sites'][0]
    return (
        site['domain'],
        found['source'],
        found['nginx'],
        site['config'],
        found['layout'],
        site['real_ip'],
    )


def proof_check(domain):
    """The real HTTPS route must overwrite forged headers with the private proof.

    Sent from 127.0.0.2, an address analyze_route never lets real-IP
    restoration trust, with forged proof and forwarding headers: the console
    answers 204 only for the authenticated proof naming 127.0.0.2.
    """
    result = common.run(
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
        # Forwarding headers a client could send directly to the origin; the
        # route must not let them change the address the console sees.
        '--header',
        'X-Forwarded-For: 203.0.113.253',
        '--header',
        'X-Real-IP: 203.0.113.252',
        '--header',
        'CF-Connecting-IP: 203.0.113.251',
        '--header',
        'True-Client-IP: 203.0.113.250',
        '--output',
        '/dev/null',
        '--write-out',
        '%{http_code}',
        'https://' + domain + '/captcha-settings/proxy-check',
        capture=True,
    )
    common.require(result.strip() == '204', 'HTTPS proxy proof check failed')
