"""Find the Nginx site that proxies the public hostname to the host."""

import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

import proxy_config
from manager import common

from . import repair_plan


class RepairSkipped(Exception):
    """The administrator chose not to authorize web repair now."""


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
    files = proxy_config.split_dump(common.run('sudo', nginx, '-T', capture=True))
    if domain:
        source = '--domain'
    elif origin_hostname(env):
        domain, source = origin_hostname(env), 'PUBLIC_ORIGIN'
    else:
        hosts = tls_proxy_hostnames(files, port)
        common.require(hosts, f'no HTTPS Nginx site proxies location / to 127.0.0.1:{port}')
        if len(hosts) == 1:
            domain, source = hosts[0], 'Nginx'
        else:
            domain, source = choose(hosts), 'selected'
    repair_plan.verify_domain(domain, env)
    name, _ = proxy_config.locate_route(files, domain, port)
    layout, config = proxy_config.config_layout(files, name)
    for name in files:
        file = Path(name)
        proxy_config.root_owned(file.parent.resolve())
        proxy_config.root_owned(file.resolve())
        common.require(file.lstat().st_uid == 0, 'Untrusted configuration link')
    return domain, source, nginx, config, layout


def proof_check(domain):
    """The real HTTPS route must overwrite forged headers with the private proof."""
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
        '--output',
        '/dev/null',
        '--write-out',
        '%{http_code}',
        'https://' + domain + '/captcha-settings/proxy-check',
        capture=True,
    )
    common.require(result.strip() == '204', 'HTTPS proxy proof check failed')
