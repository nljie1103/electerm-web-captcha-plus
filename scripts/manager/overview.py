"""What tells one deployment from another, for the deployment chooser and status.

facts(target) reads, without changing anything and without asking for a
password, everything an administrator needs to pick the right deployment:
type and path, Compose project and service (or the systemd unit), the
container, the backend address, the installed CAPTCHA Plus version, every
HTTPS domain in front of the deployment, and its state. A fact that cannot
be read (Docker stopped, Nginx unreadable without root) is left out or
marked unknown; reading never fails the menu.

A deployment is one Compose service or one source host: several domains in
front of it are listed on that one deployment, never as deployments of
their own, and separate deployments are never merged because they share a
domain or a name.
"""

import json
import subprocess
from pathlib import Path

from . import common, docker_host, nginx_sites, standalone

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


def domain_facts(target, port):
    """What stands in front of the deployment: {'domains', 'other_sites',
    'recorded_domains'}. domains is None when the Nginx configuration cannot
    be read by this user; recorded_domains then says what the deployment's
    own files name (nginx_sites.py)."""
    found = nginx_sites.sites(port) if port else None
    return {
        'domains': found['names'] if found else None,
        'other_sites': found['others'] if found else [],
        'recorded_domains': [] if found else nginx_sites.recorded(target),
    }


def domains_text(ui, facts, none, counted=True):
    """One wording for the menu, the status and the chooser. none: what to
    say when Nginx was read and no site was found."""
    names, others = facts.get('domains'), facts.get('other_sites') or ()
    if names is None:
        recorded = facts.get('recorded_domains')
        if not recorded:
            return ui.t(
                '未知（无法读取 Nginx 配置，部署中也没有记录）',
                'Unknown (the Nginx configuration cannot be read, and the deployment has no record)',
            )
        return ', '.join(recorded) + ui.t(
            '（来自部署中的记录；当前无法读取 Nginx 配置）',
            ' (as recorded in the deployment; the Nginx configuration cannot be read now)',
        )
    listed = ', '.join(names)
    if counted and names:
        listed = f'{len(names)}' + ui.t('（', ' (') + listed + ui.t('）', ')')
    text = listed or none
    if others:
        from proxy_repair import near_misses

        text += ui.t('；无法自动修复的站点：', '; sites the repair cannot handle: ') + '; '.join(
            f'{near_misses.label(m)} ({near_misses.short(ui, m)})' for m in others
        )
    return text


def _container(target, run):
    """(info, {'name', 'id', 'state'}) of the deployment's service container, or (None, None)."""
    cmd = target.compose_cmd()
    ids = run(*cmd, 'ps', '-a', '-q', *([target.service] if target.service else []), capture=True)
    ids = ids.split()
    if not ids:
        return None, None
    data = json.loads(run('docker', 'inspect', ids[0], capture=True))
    info = data[0] if isinstance(data, list) and data else {}
    return info, {
        'name': (info.get('Name') or '').lstrip('/') or None,
        'id': (info.get('Id') or ids[0])[:12],
        'state': (info.get('State') or {}).get('Status') or None,
    }


def _published(info, port):
    """['127.0.0.1:5577', ...]: the host addresses publishing the listener."""
    ports = ((info.get('NetworkSettings') or {}).get('Ports') or {}).get(f'{port}/tcp') or []
    return [f'{b.get("HostIp") or "0.0.0.0"}:{b.get("HostPort")}' for b in ports]


def facts(target, run=None, domains=None, probe=None):
    """An ordered dict of the facts above; a fact that cannot be read is absent or None."""
    run = run or common.run
    out = {'kind': target.kind, 'path': str(target.path)}
    port = None
    if target.kind == 'docker':
        out['project'] = getattr(target, 'project', None)
        out['service'] = getattr(target, 'service', None)
        try:
            info, container = _container(target, run)
        except READ_ERRORS:
            info = container = None
        if container:
            out['container'] = container
        if info:
            try:
                port = int(docker_host.container_env(info).get('PORT') or 5577)
            except READ_ERRORS:
                port = 5577
            published = _published(info, port)
            if published:
                out['backend'] = ', '.join(published)
            loopback = [p for p in published if p.startswith('127.0.0.1:')]
            port = int(loopback[0].rsplit(':', 1)[1]) if loopback else None
            if out['service']:
                try:
                    home = docker_host.home_for(target.path, out['service'])
                    out['registered'] = docker_host.registration(info, home) == 'extension'
                except READ_ERRORS:
                    pass
    else:
        out['unit'] = getattr(target, 'unit', None)
        try:
            if probe is None:
                from . import systemd

                probe = systemd.source_probe_config
            # Without a unit only the host's .env is read (no such unit runs).
            unit = out['unit'] or 'electerm-web-captcha-plus-no-unit.service'
            address, port, base = probe(target.path, unit)
            out['backend'] = f'{address}:{port}{base}'
            port = port if address == '127.0.0.1' else None
        except READ_ERRORS:
            port = None
    out['version'] = target.installed()
    out['state'] = target.state()
    if domains:
        out['domains'] = domains(port) if port else None
    else:
        out.update(domain_facts(target, port))
    return out


STATES = {
    'running': ('运行中', 'running'),
    'active': ('运行中', 'running'),
    'exited': ('已停止', 'stopped'),
    'inactive': ('已停止', 'stopped'),
    'failed': ('失败', 'failed'),
    'restarting': ('重启中', 'restarting'),
    'paused': ('已暂停', 'paused'),
    'created': ('已创建，未启动', 'created, not started'),
    'missing': ('没有容器', 'no container'),
    'manual': ('手动启动', 'started manually'),
    'unknown': ('未知', 'unknown'),
}


def rows(ui, item):
    """[(key, line)] describing the deployment; key is compose, record,
    container, unit, backend, version, domains or state."""
    t = ui.t
    unknown = t('未知', 'unknown')
    out = []
    if item['kind'] == 'docker':
        alone = standalone.is_record(item['path'])
        if alone:
            there = Path(item['path']).is_file()
            out.append(
                (
                    'record',
                    t('安装记录：', 'Installation record: ')
                    + (item['path'] if there else t('无', 'none')),
                )
            )
        else:
            out.append(
                (
                    'compose',
                    t('Compose 项目：', 'Compose project: ')
                    + (item.get('project') or unknown)
                    + t('，服务：', ', service: ')
                    + (item.get('service') or unknown),
                )
            )
        c = item.get('container')
        if c:
            text = f'{c.get("name") or "?"} ({c.get("id")})'
            if c.get('state'):
                text += ', ' + t(*STATES.get(c['state'], (c['state'], c['state'])))
        else:
            text = t('没有容器', 'none')
        out.append(('container', t('容器：', 'Container: ') + text))
    else:
        out.append(
            (
                'unit',
                t('systemd 服务：', 'systemd unit: ')
                + (item.get('unit') or t('无（手动启动）', 'none (started manually)')),
            )
        )
    out.append(('backend', t('后端地址：', 'Backend: ') + (item.get('backend') or unknown)))
    out.append(
        (
            'version',
            'CAPTCHA Plus: '
            + (('v' + item['version']) if item.get('version') else t('未安装', 'not installed')),
        )
    )
    text = domains_text(
        ui, item, t('没有 HTTPS 站点指向此部署', 'no HTTPS site proxies to it'), counted=False
    )
    out.append(('domains', t('域名：', 'Domains: ') + text))
    state = item.get('state') or 'unknown'
    text = t(*STATES.get(state, (state, state)))
    if item.get('version') and item.get('registered') is False:
        text += t('；容器未加载 CAPTCHA Plus', '; the container does not load CAPTCHA Plus')
    out.append(('state', t('状态：', 'State: ') + text))
    return out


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


def title(ui, item):
    return named(ui, item['kind'], item['path'])


def lines(ui, item):
    """The first line names the deployment, the others describe it."""
    return [title(ui, item), *(line for _, line in rows(ui, item))]


def label(ui, item, indent='     '):
    """One menu entry: the first line, the others indented under it."""
    first, *rest = lines(ui, item)
    return first + ''.join('\n' + indent + row for row in rest)
