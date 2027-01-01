"""What tells one deployment from another: in the chooser, above the main menu,
in every submenu and in the plan of every change.

read(target) looks, without changing anything and without asking for a
password, at everything an administrator recognizes a deployment by: the
domains in front of it, how it is deployed, the address its service listens
on on this host, whether the service runs and whether it loads CAPTCHA Plus;
then the path, the Compose project and service or the systemd unit, the
container and the versions. A fact that cannot be read (Docker stopped, Nginx
unreadable without root) is said to be unknown and hides nothing else;
reading never fails the menu.

A deployment is one Compose service or one source host: several domains in
front of it are listed on that one deployment, never as deployments of
their own, and separate deployments are never merged because they share a
domain, a name or a port inside their containers.
"""

import ipaddress
import json
import os
import shutil
import subprocess
import unicodedata
from pathlib import Path

from . import common, docker_host, lang, listeners, nginx_sites, standalone, systemd

READ_ERRORS = (
    common.InstallError,
    OSError,
    ValueError,
    KeyError,
    IndexError,
    AttributeError,
    TypeError,
    subprocess.SubprocessError,
)
WILDCARD = listeners.WILDCARD


# The address on this host ---------------------------------------------------


def _own(host, port, running, pids=None, path=None):
    """The facts of backend() for a service that listens on this host itself:
    HOST and PORT it is configured with, and what is seen of it."""
    wanted = listeners.accepted(host)
    # A name with several addresses is shown as it is configured.
    shown = wanted[0] if wanted and (host == '' or len(wanted) == 1) else host
    out = {'bindings': [(shown, port)], 'port': port, 'evidence': None, 'dual': True}
    out['configured'] = out['bindings']
    seen = listeners.sockets(port)
    if seen is None:
        return {**out, 'state': 'unobserved' if running else 'configured', 'others': []}
    found = listeners.judged(seen, pids, path) if running else [(s, False) for s in seen]
    own = [s.address for s, whose in found if whose]
    if own:
        others = [s.address for s, whose in found if not whose]
        return {**out, 'state': 'open', 'evidence': 'process', 'bindings': [(a, port) for a in own], 'others': others}  # fmt: skip
    maybe = [
        s.address for s, whose in found if whose is None and (not wanted or s.address in wanted)
    ]
    others = [s.address for s, _ in found if s.address not in maybe]
    if len(maybe) == 1 and wanted:
        return {**out, 'state': 'open', 'evidence': 'address', 'bindings': [(maybe[0], port)], 'others': others}  # fmt: skip
    if maybe:
        return {**out, 'state': 'unclear', 'others': others}
    return {
        **out,
        'state': 'silent' if running else 'configured',
        'others': others,
        'taken': listeners.clash(wanted, others),
    }


def _published(info):
    """The same for a container's port that Docker publishes on this host."""
    port = int(docker_host.container_env(info).get('PORT') or 5577)
    name = f'{port}/tcp'
    live = ((info.get('NetworkSettings') or {}).get('Ports') or {}).get(name) or []
    # Docker forgets the bindings of a stopped container there.
    kept = ((info.get('HostConfig') or {}).get('PortBindings') or {}).get(name) or []
    bindings = [
        (b.get('HostIp') or '0.0.0.0', int(b['HostPort']))
        for b in live or kept
        if b.get('HostPort')
    ]
    bindings = list(dict.fromkeys(bindings))
    out = {'bindings': bindings, 'port': port, 'evidence': 'docker', 'others': [], 'dual': False}
    if live:
        return {**out, 'state': 'open'}
    if not bindings:
        return {**out, 'state': 'unpublished'}
    taken = any(
        listeners.clash([address], [s.address for s in listeners.sockets(number) or ()])
        for address, number in bindings
    )
    return {**out, 'state': 'configured', 'taken': taken}


def backend(target, info=None, running=True):
    """Where the service is reached on this host, never the port inside a
    container or an address used for a probe: {'state', 'bindings': [(address,
    port)], 'port': the port the service itself uses, 'evidence', 'others',
    'dual', 'taken'}.

    state: 'open'; 'configured' (the service is stopped); 'silent' (it runs
    and has no such listener); 'unclear' (more than one listener could be
    its); 'unobserved' (this host's listeners cannot be read); 'unpublished'
    (a container port no host port leads to) or 'unknown'. evidence of 'open':
    'process', 'docker', or 'address' where the processes cannot be looked
    at (listeners.py). others: addresses on which somebody else has the port;
    taken: one of them is where this deployment would be."""
    try:
        if target.kind == 'source':
            host, port, _ = systemd.source_listen(target.path, target.unit)
            pids = None
            if target.unit and running:
                pids = listeners.of_unit(target.unit, lambda *a: common.run(*a, capture=True))
            return _own(host, port, running, pids, None if target.unit else target.path)
        if (info.get('HostConfig') or {}).get('NetworkMode') == 'host':
            env = docker_host.container_env(info)
            pids = listeners.of_container(info) if running else None
            return _own(env.get('HOST') or '', int(env.get('PORT') or 5577), running, pids)
        return _published(info)
    except READ_ERRORS:
        return {'state': 'unknown', 'bindings': [], 'port': None, 'others': [], 'dual': False}


def reaches(found, host, port):
    """Whether what this host sends to host:port arrives at the deployment that
    backend() found: at its own address, never only because of the port."""
    if found['state'] in ('unknown', 'unpublished', 'unclear') or found.get('taken'):
        return False
    bound = [a for name, number in found['bindings'] if number == port for a in _addresses(name)]
    for address in listeners.accepted(host):
        if address in bound:
            return True
        # The more exact address wins, and it is somebody else's.
        if address not in found['others'] and any(
            listeners.serves(b, address, found['dual']) for b in bound
        ):
            return True
    return False


def exposed(found):
    """Whether it can be reached at more than this host's loopback addresses;
    None when its address is not known."""
    addresses = [a for name, _ in found['bindings'] for a in _addresses(name) or [None]]
    if not addresses or None in addresses:
        return None
    return any(not ipaddress.ip_address(a).is_loopback for a in addresses)


def _addresses(name):
    return listeners.accepted(name) if name else ()


def socket_text(address, port):
    return f'[{address}]:{port}' if ':' in address else f'{address}:{port}'


def backend_text(ui, found, plain=False):
    """plain: the addresses alone, for one short line."""
    t = ui.t
    if found['state'] == 'unknown':
        return t('未知（无法读取）', 'unknown (cannot be read)')
    if found['state'] == 'unpublished':
        port = found['port']
        return t(
            f'未映射到宿主（容器端口 {port}）',
            f'not published on this host (container port {port})',
        )
    text = t('、', ', ').join(
        socket_text(address, port)
        + (t('（所有网络接口）', ' (every interface)') if address in WILDCARD and not plain else '')
        for address, port in found['bindings']
    )
    if plain:
        return text
    notes = {
        'configured': ('已配置，服务未运行', 'configured; the service is not running'),
        'silent': ('已配置，当前没有监听', 'configured; nothing listens there now'),
        'unclear': (
            '已配置；多个监听都可能属于它，无法确认',
            'configured; more than one listener could be its, so none is taken for it',
        ),
        'unobserved': (
            '已配置；无法读取本机的监听状态',
            'configured; the listeners of this host cannot be read',
        ),
    }
    if found.get('evidence') == 'address':
        notes['open'] = (
            '按配置的地址识别，无法查看所属进程',
            'recognized by its configured address; the process cannot be looked at',
        )
    if found.get('taken'):
        notes['configured'] = (
            '已配置，服务未运行；此地址现由其他程序监听',
            'configured; the service is not running, and another program listens there',
        )
        notes['silent'] = (
            '已配置，但此地址现由其他程序监听',
            'configured, but another program listens there',
        )
    if found['state'] not in notes:
        return text
    zh, en = notes[found['state']]
    return text + t(f'（{zh}）', f' ({en})')


# Domains --------------------------------------------------------------------


def domain_facts(target, found):
    """What stands in front of the deployment backend() found: {'domains',
    'other_sites', 'recorded_domains', 'nginx'}. domains is what Nginx does
    now, or None when that is not known; nginx then says why: 'unreadable',
    'absent', 'no-port' (no address on this host a site could proxy to),
    'taken' (its address is somebody else's now) or 'unclear' (which listener
    is its own is not known). recorded_domains is what the deployment's own
    files name (nginx_sites.py), which may be out of date."""
    sites, why = None, None
    if not found['bindings']:
        why = 'no-port'
    elif found.get('taken') or found['state'] == 'unclear':
        why = 'taken' if found.get('taken') else 'unclear'
    else:
        sites = nginx_sites.sites(lambda host, port: reaches(found, host, port))
        if sites is None:
            why = 'absent' if nginx_sites.presence()['state'] == 'absent' else 'unreadable'
    return {
        'domains': sites['names'] if sites else None,
        'site_files': sites.get('files') if sites else None,
        'other_sites': sites['others'] if sites else [],
        'recorded_domains': nginx_sites.recorded(target),
        'nginx': why,
    }


def names_in_front(target, read=None):
    """The hostnames people can sign in under whose HTTPS sites lead to the
    deployment now, or None when that cannot be seen. read: nginx_sites.sites."""
    try:
        info = target.container() if target.kind == 'docker' else None
        found = backend(target, info)
        if not found['bindings'] or found.get('taken') or found['state'] == 'unclear':
            return None
        sites = nginx_sites.sites(lambda host, port: reaches(found, host, port), read)
        return None if sites is None else nginx_sites.in_question(target, sites['names'])
    except READ_ERRORS:
        return None


def domains_text(ui, facts, none=None, counted=False):
    """The domains with where that is known from. none: what to say when Nginx
    was read and no site was found."""
    t = ui.t
    names, others = facts.get('domains'), facts.get('other_sites') or ()
    recorded = facts.get('recorded_domains') or []
    if names is None:
        why = {
            'absent': ('此主机没有运行 Nginx', 'no Nginx on this host'),
            'no-port': ('没有可供 Nginx 反代的本机端口', 'no local port Nginx could proxy to'),
            'taken': ('其地址现由其他程序监听', 'another program listens on its address'),
            'unclear': ('无法确认哪个监听属于它', 'which listener is its own is not known'),
        }.get(facts.get('nginx'), ('无法读取 Nginx 配置', 'the Nginx configuration cannot be read'))
        if not recorded:
            return t(
                f'未知（{why[0]}，部署中也没有记录）',
                f'unknown ({why[1]}, and the deployment has no record)',
            )
        return t('、', ', ').join(recorded) + t(
            f'（部署记录；{why[0]}）', f' (as recorded in the deployment; {why[1]})'
        )
    listed = t('、', ', ').join(names)
    if counted and names:
        listed = f'{len(names)}' + t(' 个（', ' (') + listed + t('）', ')')
    text = (
        listed or none or t('无（没有 HTTPS 站点指向此部署）', 'none (no HTTPS site proxies to it)')
    )
    left = [name for name in recorded if name not in names]
    if left:
        left = t('、', ', ').join(left)
        text += t(
            f'；部署记录中另有 {left}（Nginx 中没有）', f'; recorded as well: {left} (not in Nginx)'
        )
    if others:
        from proxy_repair import near_misses

        text += t('；无法自动修复的站点：', '; sites the repair cannot handle: ') + '; '.join(
            f'{near_misses.label(m)} ({near_misses.short(ui, m)})' for m in others
        )
    return text


# One deployment --------------------------------------------------------------


def read(target):
    """The facts above, as codes and plain values."""
    from . import status

    info = target.container() if target.kind == 'docker' else None
    raw = ((info or {}).get('State') or {}).get('Status') or target.state()
    service = status.SERVICE.get(raw, 'unknown')
    running = service in ('running', 'manual', 'unknown', 'restarting')
    found = backend(target, info, running)
    listener = target.listener(info)
    version = target.installed() if target.registered() else None
    out = {
        'kind': target.kind,
        'path': str(target.path),
        'method': status.deployment_type(target),
        'project': getattr(target, 'project', None),
        'compose_service': target.service,
        'unit': target.unit,
        'container': (info or {}).get('Name', '').lstrip('/') or None,
        'container_id': ((info or {}).get('Id') or '')[:12] or None,
        'service': service,
        'backend': found,
        'listener': listener,
        'version': version,
        'retained': None if version else target.installed(),
        'extension': None,
        'registration': None,
    }
    if version:
        # Asked at an address that is somebody else's, another deployment would answer.
        asked = listener and reaches(found, *listener[:2])
        out['extension'] = (
            'stopped' if not running else target.answers(listener) if asked else 'unreachable'
        )
        if info:
            out['registration'] = docker_host.registration(info, target.home)
            if out['registration'] != 'extension':
                out['extension'] = 'not-loaded'
    out.update(domain_facts(target, found))
    return out


def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in 'WF' else 1 for c in text)


def columns():
    return shutil.get_terminal_size((100, 24)).columns


def aligned(pairs, indent=0, room=None):
    """'label    value' lines. A value that does not fit beside its label is
    broken at its separators, each further line under the first."""
    left = max(width(label) for label, _ in pairs) + 4
    room = max(20, (room or columns()) - indent - left)
    out = []
    for label, value in pairs:
        lines = ['']
        for part in _parts(value):
            if lines[-1] and width(lines[-1] + part.rstrip()) > room:
                lines.append('')
            lines[-1] += part
        out.append(label + ' ' * (left - width(label)) + lines[0].rstrip())
        out += [' ' * left + line.rstrip() for line in lines[1:]]
    return out


def _parts(value):
    """value in pieces that may start a new line: after separators, before notes."""
    out, start = [], 0
    for i, c in enumerate(value):
        if c in '、；，' or value[i : i + 2] in (', ', '; '):
            end = i + (2 if value[i : i + 2] in (', ', '; ') else 1)
            out.append(value[start:end])
            start = end
        elif i > start and (c == '（' or value[i : i + 2] == ' ('):
            out.append(value[start:i])
            start = i
    return [*out, value[start:]]


def headline(ui, item):
    """[(label, value)]: what people know a deployment by, always all five."""
    from . import status

    extension = item['extension'] or 'not-installed'
    text = status.shown(ui, extension)
    if extension == 'not-installed' and item.get('retained'):
        text += ui.t(
            f'（保留有 v{item["retained"]} 的文件与数据）',
            f' (files and data of v{item["retained"]} are kept)',
        )
    return [
        (ui.t('当前域名', 'Domains'), domains_text(ui, item)),
        (ui.t('部署方式', 'Deployment'), status.method_text(ui, item['method'])),
        (ui.t('后端地址', 'Backend'), backend_text(ui, item['backend'])),
        (ui.t('服务状态', 'Service'), status.shown(ui, item['service'])),
        (ui.t('扩展状态', 'Extension'), text),
    ]


def identity(ui, item):
    """[(label, value)]: what makes it this deployment and no other."""
    t = ui.t
    none = t('无', 'none')
    if item['kind'] == 'docker':
        alone = standalone.is_record(item['path'])
        name = item['container'] or (Path(item['path']).parent.name if alone else None)
        text = name + (f' ({item["container_id"]})' if item['container_id'] else '') if name else none  # fmt: skip
        if alone:
            there = Path(item['path']).is_file()
            first = (t('安装记录', 'Record'), item['path'] if there else none)
        else:
            first = (t('部署路径', 'Path'), item['path'])
            unknown = t('未知', 'unknown')
            text += t('；服务 ', '; service ') + (item['compose_service'] or unknown)
            text += t('；项目 ', '; project ') + (item['project'] or unknown)
        return [first, (t('容器', 'Container'), text)]
    return [
        (t('部署路径', 'Path'), item['path']),
        ('systemd', item['unit'] or t('无（手动启动）', 'none (started manually)')),
    ]


def label(ui, item, indent=3):
    """One entry of the chooser."""
    version = item['version'] or item['retained']
    pairs = [
        *headline(ui, item),
        *identity(ui, item),
        ('CAPTCHA Plus', 'v' + version if version else ui.t('未安装', 'not installed')),
    ]
    return ('\n' + ' ' * indent).join(aligned(pairs, indent))


def anchor(item):
    """The affected service, by the name its own tools use."""
    if item['kind'] == 'source':
        return item['unit'] or item['path']
    return item['container'] or item['compose_service'] or item['path']


def short(ui, item):
    """The deployment in one line, for the head of a submenu."""
    from . import status

    names = item.get('domains') or item.get('recorded_domains') or []
    first = [names[0] + (ui.t(f' 等 {len(names)} 个域名', f' and {len(names) - 1} more') if names[1:] else '')] if names else []  # fmt: skip
    return ui.t('当前部署：', 'Current deployment: ') + ' · '.join(
        [
            *first,
            status.method_text(ui, item['method']),
            backend_text(ui, item['backend'], plain=True),
            anchor(item),
        ]
    )


def named(ui, kind, path):
    """One line that says what a deployment is and which: a container started
    with `docker run` by its name (it has no Compose file, and before an
    installation and after an uninstallation no record either)."""
    if kind != 'docker':
        return ui.t('源码部署：', 'Source: ') + str(path)
    if standalone.is_record(path):
        return ui.t('独立 Docker 容器（docker run）：', 'Docker container (docker run): ') + str(
            Path(path).parent.name
        )
    return 'Docker Compose: ' + str(path)


# In a plan --------------------------------------------------------------------


class Plain:
    """A user interface's texts without its colors, in the installer's language
    or in the one asked for."""

    def __init__(self, language=None):
        self.lang = language or lang.current()

    def t(self, zh, en):
        return zh if self.lang == 'zh' else en

    def paint(self, _color, text):
        return text


def fingerprint(target):
    """What an accepted plan relies on: a deployment that was moved, replaced or
    changed by another run since is not the one that was confirmed."""
    path = os.path.realpath(target.path)
    try:
        found = os.stat(path)
        place = [path, found.st_dev, found.st_ino]
    except OSError:
        place = [path, None, None]
    if target.kind == 'docker':
        info = target.container()
        return [*place, target.service, (info or {}).get('Id'), target.installed()]
    return [*place, target.unit, target.installed()]


def same_place(before, target):
    """Whether the address it is configured for and the sites in front of it are
    still those a plan showed. That it was restarted meanwhile, or that Nginx
    cannot be read any more, is no difference."""
    try:
        now = read(target)
    except READ_ERRORS:
        return False

    def place(item):
        found = item['backend']
        return sorted(found.get('configured') or found['bindings'])

    known = None not in (before['domains'], now['domains'])
    return place(before) == place(now) and (not known or before['domains'] == now['domains'])


def describe(plan, target):
    """The deployment a plan changes, as the chooser and the menu show it; the
    plan is carried out only while it still is that one, with the address and
    the domains that were shown. Returns what was read."""
    ui = Plain()
    try:
        item = read(target)
    except READ_ERRORS:
        return {}
    for name, value in headline(ui, item)[:3]:
        plan.note('detected', name + lang.t('：', ': ') + value)
    plan.note('detected', lang.t('受影响的服务：', 'Affected service: ') + anchor(item))
    before = json.dumps(fingerprint(target))
    plan.still = lambda: json.dumps(fingerprint(target)) == before and same_place(item, target)
    return item
