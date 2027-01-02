"""Find the Nginx site that proxies the public hostname to the host."""

import os
import subprocess
import time
from pathlib import Path

import proxy_config
from manager import common, lang, messages

from . import near_misses, repair_plan, root_helper, site_files, verification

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
        '本站点的 HTTPS 监听端口通过 PROXY protocol 接收连接，但没有使用其中的访客地址',
        '在本站点中加入 real_ip_header proxy_protocol;，并用 set_real_ip_from 指定负载均衡器的确切地址',
    ),
    'nested-block': (
        '代理 location 中的嵌套块可能改变转发的请求头',
        '把它移出 location /，或手动配置代理证明',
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
    'location-include': (
        '代理 location 引入的文件不在运行中的配置里',
        '修正该 include，或把其中的指令直接写进 location',
    ),
    'route-ambiguous': (
        '该 server 块中有多个 location / 转发到本服务',
        '让该站点只保留一个 location /',
    ),
    'route-shadowed': (
        'Nginx 忽略了这个 server 块：在同一地址和端口上，前面已有相同的 server_name',
        '访客到达的是前一个 server 块，而不是转发到本服务的这个。请从不应使用该域名的 server_name 中删除它（“>”前为生效位置，后为被忽略位置），然后重新运行',
    ),
    'route-regex': (
        '只有正则表达式 server_name 可能匹配该域名',
        '把该域名直接写入转发到本服务的 HTTPS server 块的 server_name',
    ),
    'route-ipv6-only': (
        '该站点只监听 IPv6，无法完成端到端检查',
        '在该 server 块中加入 IPv4 监听（listen 443 ssl;）',
    ),
    'tree-untrusted': (
        'Nginx 配置文件或其目录可被非 root 用户修改',
        'Nginx 以 root 读取此文件，因此只允许 root 修改：执行 sudo chown root <路径> && sudo chmod go-w <路径>',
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
            if exc.detail['kind'] == 'route-missing':
                # Not absent, only not usable: say what is there.
                here = [m for m in near_misses.find(files, port) if domain in m['names']]
                if here:
                    raise common.InstallError(near_misses.explain(here), exc.code) from None
            raise common.InstallError(describe(exc), exc.code) from None
        raise


def nginx_master(ask=True):
    """(pid, how) of the running Nginx master, as the root helper selects it.
    ask: whether sudo may ask for the administrator's password, which a view
    that only reads never does.

    nginx.service goes first: a native unit names its master as MainPID; a
    unit systemd generates from an init script (BT/aaPanel) has none, and its
    master is the only root Nginx master in the unit's control group
    (proxy_config.select_master). Otherwise the one root Nginx daemon on
    this host, whoever started it (daemon_candidate).
    """
    if subprocess.run(['systemctl', 'is-active', '--quiet', 'nginx.service']).returncode:
        return daemon_candidate(common.InstallError('nginx.service is not running'), ask=ask)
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
        return daemon_candidate(exc, ask=ask)
    return master, how


def read_link(pid, name, ask=True):
    """A link in /proc/<pid> of a root process, read with the administrator's sudo
    (None if gone, or not to be read without a password)."""
    link = ['readlink', '-e' if name == 'exe' else '-n', '--', f'/proc/{pid}/{name}']
    try:
        if not ask:
            quiet = common.root_command(['sudo', '-n', '--', *link])
            return subprocess.run(quiet, check=True, capture_output=True, text=True).stdout.strip()
        return common.run('sudo', *link, capture=True).strip()
    except subprocess.CalledProcessError:
        return None


def daemon_candidate(reason, proc=Path('/proc'), ask=True):
    """(pid, 'daemon') of an Nginx master that nginx.service does not hold.

    What the deployment user can see: one root Nginx master daemon (parent
    PID 1) in this mount namespace. The root helper repeats the whole
    identification as root (the very file, namespaces, ownership) before it
    acts; this only finds the site. Nginx in a container is told apart, since
    no repair on the host can manage it.
    """
    masters, contained = [], 0
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        found = proxy_config.process(int(entry.name), proc)
        if not (found and found['root'] and found['title'].startswith(proxy_config.MASTER_TITLE)):
            continue
        same = read_link(entry.name, 'ns/mnt', ask) == os.readlink(proc / 'self' / 'ns' / 'mnt')
        if same and found['ppid'] == 1:
            masters.append(int(entry.name))
        elif not same:
            contained += 1
    if len(masters) == 1:
        return masters[0], 'daemon'
    if masters:
        raise common.InstallError(
            'more than one Nginx is running on this host outside nginx.service', 'nginx-unavailable'
        ) from None
    raise common.InstallError(
        'Nginx runs in a container or another mount namespace, which this repair cannot manage; add the proxy proof to its '
        'configuration by hand (docs/install.md, Limits and manual setup)'
        if contained
        else str(reason) + ', and no other Nginx is running on this host',
        'nginx-unavailable',
    ) from None


def running_nginx():
    """(binary, start options) of the running master.

    /proc/<pid>/exe of a root process is unreadable to the deployment user
    (Path.resolve would silently return the link itself), so it is read with
    the administrator's sudo, exactly as the root helper later checks it.
    """
    pid, _ = nginx_master()
    binary = read_link(pid, 'exe')
    common.require(
        binary is not None,
        'cannot identify the running Nginx binary; reload Nginx after a package upgrade',
    )
    common.require(
        binary.startswith('/') and '\n' not in binary, 'cannot identify the running Nginx binary'
    )
    nginx = Path(binary)
    proxy_config.root_owned(nginx)
    found = proxy_config.process(pid)
    options = proxy_config.master_options(found['title'], '/', '/')[2] if found else []
    return nginx, options


def loaded_files(nginx, options=()):
    """{file: text} of the running configuration. Nginx's own warnings (about
    any site on this host) are not part of the answer and are not printed."""
    result = subprocess.run(
        common.root_command(['sudo', str(nginx), *options, '-T']), capture_output=True, text=True
    )
    if result.returncode:
        # The first lines name the file and the error; -T prints no secrets there.
        reason = [line for line in result.stderr.splitlines() if '[emerg]' in line][:3]
        raise common.InstallError(
            'nginx -T failed; correct the Nginx configuration first\n' + '\n'.join(reason),
            'nginx-test-failed',
        )
    return proxy_config.split_dump(result.stdout)


MAX_SITES = 16


def without_proof(files, helper):
    """The configuration as it is without this deployment's own repair.

    Line numbers stay the same. Anything else that sets the proof headers,
    another deployment's include for example, is still found and refused.
    """
    include = proxy_config.PRIVATE_DIR / (helper.parent.name + '.conf')
    line = proxy_config.include_line(include)
    return {
        name: text.replace(line, '\n' * line.count('\n'))
        for name, text in files.items()
        if name != str(include)
    }


def detect_sites(env, port, domain=None, helper=None):
    """Every HTTPS site in front of one deployment, judged one by one.

    Returns {'sites': [{'domain', 'config', 'configs', 'real_ip', 'target',
    'ignored'}], 'source', 'nginx', 'layout', 'skipped': [(domain, reason)],
    'refusals': {domain: code}}. All hostnames whose
    location / proxies to the deployment's port belong to that one
    deployment: they are repaired together, never offered as separate
    choices. --domain names one site; a PUBLIC_ORIGIN keeps sign-in to its
    own hostname, so the others are listed as skipped with the reason. A
    hostname whose route fails the strict checks is skipped with the
    refusal, noted with its code in 'refusals', and left unchanged; at least
    one must pass. helper: that of a
    deployment with a plan, whose sites may already carry its proof.
    """
    nginx, options = running_nginx()
    files = loaded_files(nginx, options)
    if helper:
        files = without_proof(files, helper)
    hosts = proxy_config.candidate_hostnames(files, port)
    skipped = []
    if domain:
        names, source = [domain], '--domain'
    elif repair_plan.origin_hostname(env):
        names, source = [repair_plan.origin_hostname(env)], 'PUBLIC_ORIGIN'
        skipped = [
            (h, 'PUBLIC_ORIGIN names ' + names[0] + ' / PUBLIC_ORIGIN 指定了 ' + names[0])
            for h in hosts
            if h != names[0]
        ]
    else:
        if not hosts:
            misses = near_misses.find(files, port)
            raise common.InstallError(
                near_misses.explain(misses)
                if misses
                else f'no HTTPS Nginx site proxies location / to 127.0.0.1:{port}',
                'nginx-route-missing',
            )
        names, source = hosts, 'Nginx'
        skipped = [
            (near_misses.label(m), near_misses.describe(m)) for m in near_misses.find(files, port)
        ]
    common.require(
        len(names) <= MAX_SITES, f'More than {MAX_SITES} HTTPS sites proxy to this service'
    )
    sites, layout, first_error, refusals = [], None, None, {}
    for name in names:
        try:
            repair_plan.verify_domain(name, env)
            found = route(files, name, port)
            configs = [site_files.layout(files, name)[1] for name, _ in found['routes']]
            site_layout = site_files.layout(files, found['name'])[0]
        except (common.InstallError, ValueError) as exc:
            # One explicit or PUBLIC_ORIGIN site: its refusal is the answer.
            if len(names) == 1:
                raise
            first_error = first_error or exc
            skipped.append((name, str(exc)))
            refusals[name] = getattr(exc, 'code', None) or 'nginx-route-unsupported'
            continue
        layout = layout or site_layout
        sites.append(
            {
                'domain': name,
                'config': configs[0],
                'configs': list(dict.fromkeys(configs)),
                **{k: found[k] for k in ('real_ip', 'target', 'ignored')},
            }
        )
    if not sites:
        raise first_error
    site_files.root_owned_only(files)
    return {
        'sites': sites,
        'source': source,
        'nginx': nginx,
        'layout': layout,
        'skipped': skipped,
        'refusals': refusals,
    }


def planned_sites(env, port, domain, helper):
    """detect_sites for a deployment that already has a repair plan.

    --domain can limit a new plan, never shrink one: the other sites carry
    the proof already. The domain asked for must be among the sites.
    """
    found = detect_sites(env, port, helper=helper)
    common.require(
        not domain or domain in [s['domain'] for s in found['sites']],
        dict(found['skipped']).get(domain) or f'{domain} does not proxy to this service over HTTPS',
    )
    return found


def site_pairs(found):
    """[[domain, site file]] for a helper plan, one per file."""
    return [[s['domain'], str(config)] for s in found['sites'] for config in s['configs']]


# curl exit codes: 6, 7 and 45 no connection; 51 and 60 an untrusted certificate.
CONNECT_ERRORS = (6, 7, 45)
CERTIFICATE_ERRORS = (51, 60)
# How long Nginx may take to put a new configuration into effect.
RELOAD_SECONDS = 5
# What releases before v0.14.1 assumed for every site.
DEFAULT_TARGET = {'address': '127.0.0.1', 'port': 443, 'proxy_protocol': False}
# Sent with every proof request: headers any client could send to the origin.
FORGED = {
    'X-Electerm-Client-IP': '203.0.113.254',
    'X-Electerm-Proxy-Token': 'invalid-probe',
    'X-Forwarded-For': '203.0.113.253',
    'X-Real-IP': '203.0.113.252',
    'CF-Connecting-IP': '203.0.113.251',
    'True-Client-IP': '203.0.113.250',
}


class ProofFailed(common.InstallError):
    """The end-to-end check of one domain failed; .domain says which."""

    def __init__(self, domain, message, code='proxy-proof-failed', status=None):
        super().__init__(f'{domain}: {message}', code)
        self.domain, self.status = domain, status


# The console answers 204 here only to an authenticated proof naming 127.0.0.2.
PROOF_PATH = '/captcha-settings/proxy-check'


def request(domain, target, path, source='127.0.0.2', headers=(), seconds=10):
    """(HTTP status, certificate trusted) of a real HTTPS request to the site, on this host.

    A certificate this host does not trust, as with a CDN's origin
    certificate, does not stop the check: the connection never leaves the
    host, and whether browsers accept it is not what is being checked.
    """
    port = target['port']
    command = ['curl', '--silent', '--show-error', '--max-time', str(seconds), '--noproxy', '*']
    command += ['--http1.1', '--interface', source, '--output', '/dev/null']
    command += ['--write-out', '%{http_code}']
    command += ['--resolve', f'{domain}:{port}:{target["address"]}']
    if target.get('proxy_protocol'):
        command.append('--haproxy-protocol')
    for name, value in dict(headers).items():
        command += ['--header', f'{name}: {value}']
    command.append(f'https://{domain}{"" if port == 443 else ":" + str(port)}{path}')
    trusted = True
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode in CERTIFICATE_ERRORS:
        trusted = False
        result = subprocess.run([*command, '--insecure'], capture_output=True, text=True)
    status = result.stdout.strip()
    # A status means the site answered, whatever ended the transfer.
    if status in ('', '000') or not status.isdecimal():
        raise ProofFailed(
            domain,
            result.stderr.strip()[:200],
            'proof-connect-failed'
            if result.returncode in CONNECT_ERRORS
            else 'proof-timeout'
            if result.returncode == 28
            else 'proof-tls-failed',
        )
    return int(status), trusted


def proof_check(domain, target=None, seconds=10, wait=None):
    """The real HTTPS route must overwrite forged headers with the private proof.

    Sent from 127.0.0.2, an address analyze_route never lets real-IP
    restoration trust: the console answers 204 only for the authenticated
    proof naming exactly that visitor, so the same request from 127.0.0.3
    must not get it. target is where Nginx listens for the domain
    (analyze_route). Returns whether this host trusts the certificate.

    The helper of an earlier release returns while Nginx is still changing
    to the new configuration, so a missing proof is asked for again briefly
    (wait, in seconds). The second visitor's request counts only when it was
    really answered: a rate limit or the error of a server (verification.unusable)
    is not the refusal that is looked for. The failure's code says which of the
    three it was: no usable answer, no valid proof, or two visitors not told apart.
    """
    target = target or DEFAULT_TARGET
    deadline = time.monotonic() + (RELOAD_SECONDS if wait is None else wait)

    def ask(source, settled):
        while True:
            status, trusted = request(
                domain, target, PROOF_PATH, source=source, headers=FORGED, seconds=seconds
            )
            if settled(status) or time.monotonic() >= deadline:
                return status, trusted
            time.sleep(0.5)

    status, trusted = ask('127.0.0.2', lambda status: status == 204)
    if verification.unusable(status):
        raise ProofFailed(
            domain,
            f'the first visitor of the check got no usable answer (HTTP {status})',
            'proof-http-error',
            status,
        )
    if status != 204:
        raise ProofFailed(
            domain, f'the HTTPS route carries no valid proxy proof (HTTP {status})', status=status
        )
    other, _ = ask('127.0.0.3', lambda status: not verification.unusable(status))
    if verification.unusable(other):
        raise ProofFailed(
            domain,
            f'the second visitor of the check got no usable answer (HTTP {other})',
            'proof-http-error',
            other,
        )
    if other == 204:
        raise ProofFailed(
            domain,
            'the real client address check did not pass; it could not be confirmed that two sources are told apart '
            '(HTTP 204 for both)',
            verification.NOT_DISTINCT,
        )
    return trusted


UPGRADE = {
    'Connection': 'Upgrade',
    'Upgrade': 'websocket',
    'Sec-WebSocket-Version': '13',
    'Sec-WebSocket-Key': 'Y2FwdGNoYS1wbHVzLXByb2JlIQ==',
}


def listener(target):
    """The parts of a target that say where Nginx listens for a domain."""
    return {k: target[k] for k in DEFAULT_TARGET if k in target}


def behaviour(domain, target):
    """What visitors get from the site, whatever the proof does: the page and
    a WebSocket request without a session (refused by the host itself only
    when the upgrade reaches it). None when the site does not answer."""
    try:
        return tuple(
            request(domain, target, path, headers=headers)[0]
            for path, headers in (
                ('/', {}),
                ('/terminals/0', {**UPGRADE, 'Origin': 'https://' + domain}),
            )
        )
    except common.InstallError:
        return None


def survey_domains(domains, helper, admin=False, found=None):
    """Before a repair: where each domain is served and how it behaves now.

    Returns {domain: {'target', 'before', 'refused'}}; the helper of an
    earlier release cannot say, and gets what those releases assumed.
    found: helper_finds()'s answer, where the caller has just asked.
    """
    listed = found['sites'] or () if found else root_helper.helper_inspect(helper, admin)
    seen = {s['domain']: s for s in listed}
    out = {}
    for domain in domains:
        site = seen.get(domain, DEFAULT_TARGET)
        refused = site.get('refused')
        out[domain] = {
            'target': None if refused else site,
            'refused': refused,
            'before': None if refused else behaviour(domain, site),
        }
    return out


def verify_domains(sites):
    """Prove every domain the helper could prepare, end to end.

    sites comes from survey_domains. One failure is the repair's failure, so
    that it is rolled back; a domain the helper refused is left as it was
    and named. Returns {'verified': [...], 'untrusted': [certificates this
    host does not trust], 'refused': [(domain, code)], 'ignored': [(domain,
    'file:line' of a server block for the same name that Nginx ignores)],
    'targets': {domain: where Nginx listens for it}}.
    """
    out = {'verified': [], 'untrusted': [], 'refused': [], 'ignored': [], 'targets': {}}
    for domain, site in sites.items():
        if site['refused']:
            out['refused'].append((domain, site['refused']))
            continue
        try:
            trusted = proof_check(domain, site['target'])
            after = behaviour(domain, site['target'])
            if site['before'] and after != site['before']:
                raise ProofFailed(
                    domain,
                    f'the site answers differently since the change ({site["before"]} before, {after} after)',
                )
        except ProofFailed as exc:
            messages.say('Repair check failed:', messages.text(exc), flush=True)
            raise
        out['verified'].append(domain)
        out['targets'][domain] = listener(site['target'])
        out['ignored'] += [(domain, place) for place in site['target'].get('ignored', ())]
        if not trusted:
            out['untrusted'].append(domain)
    return out
