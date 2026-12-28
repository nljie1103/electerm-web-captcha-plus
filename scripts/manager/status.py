"""The state of a deployment as the menu shows it.

collect() only looks: files, `docker inspect`, `systemctl is-active`, the
process list, one request to the service's own loopback listener and, after
a proxy repair, one HTTPS request per repaired domain to this host's own
Nginx (proxy_repair/verification.py). It never contacts GitHub, never starts or wakes Tianai, restarts nothing and
writes nothing, so it can run every time the menu opens. What cannot be read
is "unknown", never assumed to be fine; "verified" is used only for what was
actually verified and recorded.
"""

import json
import os
import platform
import subprocess
import time
from pathlib import Path

from . import components, docker_host, environment, overview
from .target import READ_ERRORS, UNITS

# code: (Chinese, English, color); colors: 32 good, 33 attention, 31 bad.
STATES = {
    'installed': ('已安装', 'Installed', '32'),
    'not-installed': ('未安装', 'Not installed', None),
    'damaged': ('已损坏或不完整', 'Damaged or incomplete', '31'),
    'running': ('运行中', 'Running', '32'),
    'sleeping': ('休眠（空闲，登录需要时自动唤醒）', 'Sleeping', '32'),
    'stopped': ('已停止', 'Stopped', '31'),
    'restarting': ('重启中', 'Restarting', '33'),
    'paused': ('已暂停', 'Paused', '33'),
    'missing': ('没有容器', 'No container', '31'),
    'manual': ('手动启动，没有 systemd 服务', 'Started manually, no systemd unit', '33'),
    'authorized': ('已授权', 'Authorized', '32'),
    'unauthorized': ('未授权', 'Unauthorized', None),
    'valid': ('有效', 'Valid', '32'),
    'expired': ('已过期', 'Expired', '33'),
    'consumed': ('已使用', 'Consumed', '33'),
    'configured': ('已配置，未验证', 'Configured, not verified', '33'),
    'not-configured': ('未配置', 'Not configured', None),
    'direct': ('直连模式', 'Direct connections', None),
    'verified': ('已验证', 'Verified', '32'),
    'partial': ('部分域名已验证', 'Verified for some domains', '33'),
    'stale': ('已失效', 'No longer valid', '31'),
    'unconfirmed': ('当前无法确认', 'Cannot be confirmed now', '33'),
    'not-verified': ('未验证', 'Not verified', '33'),
    'loaded': ('已加载', 'Loaded', '32'),
    'not-loaded': ('未加载，登录只受密码保护', 'Not loaded: password-only sign-in', '31'),
    'unreachable': ('无法确认，服务没有响应', 'Unknown, the service does not answer', '33'),
    'unavailable': ('不可用', 'Unavailable', '33'),
    'failed': ('失败', 'Failed', '31'),
    'unknown': ('未知', 'Unknown', '33'),
    'current': ('本版本', 'From this release', '32'),
    'outdated': ('来自旧版本，仍可使用', 'From an earlier release, still usable', '33'),
    'incompatible': ('来自旧版本，需要更新', 'From an earlier release, must be updated', '33'),
    'modified': ('与发布版本不一致', 'Matches no release', '31'),
}
SERVICE = {
    'running': 'running',
    'active': 'running',
    'exited': 'stopped',
    'dead': 'stopped',
    'inactive': 'stopped',
    'created': 'stopped',
    'failed': 'failed',
    'restarting': 'restarting',
    'activating': 'restarting',
    'paused': 'paused',
    'missing': 'missing',
    'manual': 'manual',
}


def shown(ui, code, detail=('', '')):
    zh, en, color = STATES.get(code, (code, code, None))
    text = ui.t(zh + detail[0], en + detail[1])
    return ui.paint(color, text) if color else text


def system():
    """'Ubuntu 24.04 LTS / ARM64', from this host's own files."""
    name = platform.system()
    try:
        for line in Path('/etc/os-release').read_text().splitlines():
            key, _, value = line.partition('=')
            if key == 'PRETTY_NAME' and value:
                name = value.strip().strip('"')
    except OSError:
        pass
    machine = platform.machine()
    return name + ' / ' + {'x86_64': 'AMD64', 'aarch64': 'ARM64'}.get(machine, machine)


# Where the panels keep the Compose projects and sites they manage.
PANEL = Path('/www/server/panel')
PANEL_ROOTS = (
    Path('/www/server/panel/data/compose'),
    Path('/www/dk_project'),
    Path('/www/wwwroot'),
)


def deployment_type(target):
    """('BaoTa/aaPanel' or '', 'docker'|'standalone'|'source')."""
    path = Path(target.path)
    panel = PANEL.is_dir() and any(root in path.parents for root in PANEL_ROOTS)
    kind = 'standalone' if target.standalone else target.kind
    return ('panel' if panel else ''), kind


def deployment_text(ui, target):
    panel, kind = deployment_type(target)
    text = {
        'docker': 'Docker Compose',
        'standalone': ui.t('独立 Docker 容器', 'Standalone Docker container'),
        'source': ui.t('源码部署', 'Source code'),
    }[kind]
    return (ui.t('宝塔/aaPanel', 'BaoTa/aaPanel') + ' / ' if panel else '') + text


def unit_state(name):
    """'running', 'stopped', 'failed' or 'absent' of a host unit."""
    if not name or not (UNITS / name).exists():
        return 'absent'
    try:
        out = subprocess.run(
            ['systemctl', 'is-active', name], capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    return SERVICE.get(out, 'unknown')


def worker_status(target):
    """The source task service's own fresh report, or None."""
    settings = target.settings_dir()
    try:
        data = json.loads((settings / 'online-update' / 'status.json').read_text())
        fresh = abs(time.time() * 1000 - data['updatedAt']) < 30000
        return data if fresh else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def permissions(target):
    """Online update and console repair, each from where its host keeps it.

    {'update', 'host_service', 'service_name', 'repair', 'expires', 'helper'}:
    host_service is the state of the service that would carry them out. For a source
    host the repair counts as valid only when the running service itself
    just proved it (it asks the root helper through its sudo rule).
    """
    import provision_updater
    from proxy_repair import root_helper

    out = {
        'update': 'unauthorized',
        'repair': 'unauthorized',
        'expires': None,
        'host_service': 'absent',
        'service_name': None,
        'helper': 'not-installed',
    }
    try:
        if target.kind == 'docker':
            from proxy_repair import docker_job

            path = target.path.resolve()
            agent = provision_updater.docker_agent_name(path, target.service or 'electerm-web')
            user = provision_updater.unit_name('docker', path, target.service or 'electerm-web')
            out['service_name'] = agent if (UNITS / agent).exists() else user
            out['host_service'] = unit_state(out['service_name'])
            if (UNITS / agent).exists():
                if os.geteuid() != 0:
                    out['update'] = out['repair'] = 'unknown'
                else:
                    caps = docker_host.capabilities(target.home)
                    out['update'] = 'authorized' if caps['update'] else 'unauthorized'
                    state = docker_host.grant_state(caps['repair'])
                    out['repair'] = {'none': 'unauthorized', 'usable': 'valid'}.get(state, state)
                    out['expires'] = (caps['repair'] or {}).get('expiresAt')
            elif (UNITS / user).exists():
                out['update'] = 'authorized' if out['host_service'] == 'running' else 'unauthorized'
            helper = docker_job.helper_for(path, target.service or 'electerm-web')
        else:
            if not target.unit:
                return {**out, 'update': 'unavailable', 'repair': 'unavailable'}
            worker = provision_updater.source_worker(target.path, target.unit)
            helper = root_helper.helper_for(target.path, target.unit)
            if worker and worker['enabled']:
                out['service_name'] = worker['name']
                out['host_service'] = unit_state(worker['name'])
                out['update'] = 'authorized' if worker['update'] else 'unauthorized'
                if worker['repair'] and helper.parent.exists():
                    report = worker_status(target)
                    if report is None:
                        out['repair'] = 'unknown'
                    elif report.get('repairDomain'):
                        out['repair'] = 'valid'
        if helper.parent.exists() or helper.parent.is_symlink():
            condition = root_helper.helper_condition(helper)
            out['helper'] = 'damaged' if condition == 'missing' else condition
    except READ_ERRORS:
        out['update'] = out['repair'] = 'unknown'
    return out


def real_ip(target):
    """(state now, time of the last complete verification or None, what was
    found for every domain: [(domain, 'holds'|'lost'|'unknown'|'left')])."""
    from proxy_repair import diagnosis, verification

    from . import backups

    try:
        trust = backups.proxy_trust(target)
        if target.kind == 'docker' and trust is None:
            info = target.container()
            env = docker_host.container_env(info) if info else {}
            trust = {k: env.get(k) for k in docker_host.TRUST_KEYS}
            if os.geteuid() != 0 and docker_host.trust_file(target.home).exists():
                return 'unknown', None, []
        directory = diagnosis.record_dir(target)
        record = verification.load(directory) if directory else None
        state, found = verification.now(trust or {}, record)
        dated = state in ('verified', 'partial', 'failed', 'stale', 'unconfirmed')
        known = {domain for domain, _ in found}
        left = [(d, 'left') for d, _ in verification.left_out(record) if d not in known]
        return state, record['at'] if dated else None, found + left if found else []
    except READ_ERRORS:
        return 'unknown', None, []


def tianai(target, info=None, service='running'):
    """'not-installed', 'damaged', 'running', 'sleeping', 'stopped' or 'unknown'."""
    state = components.runtime_state(target.destination)
    if state == 'absent':
        return 'not-installed'
    if state == 'damaged':
        # Where Tianai is not supported it was chosen but never set up.
        place = environment.assess(target.destination)['state']
        return 'damaged' if place == 'supported' else 'unavailable'
    if service != 'running':
        return 'stopped'
    running = components.runtime_running(target, info)
    return 'unknown' if running is None else 'running' if running else 'sleeping'


def collect(target):
    """Everything the main screen shows, as codes and plain values."""
    info = target.container() if target.kind == 'docker' else None
    if target.kind == 'docker':
        state = ((info or {}).get('State') or {}).get('Status') or 'missing'
    else:
        state = target.state()
    service = SERVICE.get(state, 'unknown')
    installed = target.installed() if target.registered() else None
    listener = target.listener(info)
    answer = target.answers(listener) if service in ('running', 'manual', 'unknown') else None
    out = {
        'system': system(),
        'container': (info or {}).get('Name', '').lstrip('/') or None,
        'unit': target.unit,
        'electerm': target.host_version(info),
        'version': installed,
        'retained': None if installed else target.installed(),
        'service': service,
        'extension': None,
        'listener': listener,
        'domains': None,
        'other_sites': [],
        'recorded_domains': [],
    }
    if installed:
        out['extension'] = answer or 'stopped'
        registration = None
        if target.kind == 'docker' and info:
            registration = docker_host.registration(info, target.home)
            if registration != 'extension':
                out['extension'] = 'not-loaded'
        out['registration'] = registration
    port = listener[1] if listener and listener[0] == '127.0.0.1' else None
    out.update(overview.domain_facts(target, port))
    out['tianai'] = tianai(target, info, service) if installed else 'not-installed'
    if installed:
        out.update(permissions(target))
        out['real_ip'], out['verified_at'], out['real_ip_domains'] = real_ip(target)
    else:
        out.update(
            update='unauthorized',
            repair='unauthorized',
            expires=None,
            helper='not-installed',
            host_service='absent',
            service_name=None,
            real_ip='not-configured',
            verified_at=None,
            real_ip_domains=[],
        )
    return out


def when(value):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(value)) if value else ''


def repair_text(ui, state):
    if not state.get('expires') or state['repair'] not in ('valid', 'expired'):
        return shown(ui, state['repair'])
    until = when(state['expires'])
    return shown(ui, state['repair'], (f'（一次性，至 {until}）', f' (single use, until {until})'))


def answered(state, *answers):
    """The domains with one of these answers, as one string."""
    return ', '.join(d for d, a in state.get('real_ip_domains') or () if a in answers)


def by_domain(state):
    """(zh, en): every domain of the last repair with what holds for it now;
    a site that lost the proof hides neither the good ones nor the unknown."""
    words = (
        ('lost', '不再发送私有证明', 'no longer sends the private proof'),
        ('unknown', '没有应答', 'does not answer'),
        ('holds', '仍然有效', 'still verified'),
        ('left', '未修复', 'not repaired'),
    )
    found = [(answered(state, answer), zh, en) for answer, zh, en in words]
    return (
        '；'.join(f'{names}：{zh}' for names, zh, _ in found if names),
        '; '.join(f'{names}: {en}' for names, _, en in found if names),
    )


def real_ip_text(ui, state):
    """The state now, and separately when it was last verified completely."""
    code, at = state['real_ip'], when(state.get('verified_at'))
    zh, en = by_domain(state)
    detail = {
        'verified': (
            f'（当前有效；上次完整验证：{at}）',
            f' (holds now; last complete check: {at})',
        ),
        'partial': (
            f'（当前有效；{zh}；上次完整验证：{at}）',
            f' (holds now; {en}; last complete check: {at})',
        ),
        'stale': (f'（{zh}；上次验证：{at}）', f' ({en}; last verified: {at})'),
        'unconfirmed': (f'（{zh}；上次验证：{at}）', f' ({en}; last verified: {at})'),
        'failed': (f'（{at}）', f' ({at})'),
    }.get(code)
    return shown(ui, code, detail) if at and detail else shown(ui, code)


def tianai_text(ui, code):
    if code in ('running', 'sleeping', 'stopped', 'unknown'):
        return shown(ui, 'installed') + ' / ' + shown(ui, code)
    return shown(ui, code)


def lines(ui, target, state):
    """The status block above the main menu."""
    t = ui.t
    unknown = t('未知', 'Unknown')
    out = [
        t('操作系统：', 'Operating System: ') + state['system'],
        t('部署方式：', 'Deployment: ') + deployment_text(ui, target) + ' · ' + str(target.path),
    ]
    if target.kind == 'docker':
        out.append(t('容器：', 'Container: ') + (state['container'] or t('没有容器', 'none')))
    else:
        out.append(
            t('systemd 服务：', 'systemd Unit: ')
            + (state['unit'] or t('无（手动启动）', 'none (started manually)'))
        )
    version = state['version']
    out += [
        'Electerm Web' + t('：', ': ') + (state['electerm'] or unknown),
        'CAPTCHA Plus'
        + t('：', ': ')
        + (
            'v' + version
            if version
            else shown(ui, 'not-installed')
            + (
                t(
                    f'（保留有 v{state["retained"]} 的文件与数据）',
                    f' (files and data of v{state["retained"]} are kept)',
                )
                if state.get('retained')
                else ''
            )
        ),
        t('服务状态：', 'Service Status: ') + shown(ui, state['service']),
    ]
    if version:
        out += [
            t('扩展状态：', 'Extension Status: ') + shown(ui, state['extension']),
            t('天爱运行时：', 'Tianai Runtime: ') + tianai_text(ui, state['tianai']),
            t('在线更新：', 'Online Update: ')
            + shown(ui, state['update'])
            + (
                t('，宿主服务', ', host service ') + shown(ui, state['host_service'])
                if state['update'] == 'authorized' and state.get('host_service') != 'running'
                else ''
            ),
            t('Nginx 修复授权：', 'Nginx Repair Authorization: ') + repair_text(ui, state),
            t('真实访客 IP：', 'Real Client IP: ') + real_ip_text(ui, state),
        ]
    out.append(t('关联域名：', 'Associated Domains: ') + overview.domains_text(ui, state, '0'))
    return out


def warnings(ui, state):
    """What needs attention before anything else, already localized."""
    if not state['version']:
        return []
    out = []
    if state['extension'] == 'not-loaded':
        out.append(
            ui.t(
                '服务正在不带 CAPTCHA Plus 的状态下运行，登录只受密码保护。请选择 1 重新注册并升级。',
                'The service runs WITHOUT CAPTCHA Plus (password-only sign-in). Choose 1 to register it again.',
            )
        )
    names = answered(state, 'lost')
    if state['real_ip'] == 'stale':
        out.append(
            ui.t(
                f'{names} 的 Nginx 站点在修复后被改动（例如面板重新生成了配置），真实访客 IP 已不可用。'
                '请执行“组件管理 → Nginx 反向代理管理 → 立即修复”。',
                f'The Nginx site of {names} changed after the repair (a panel may have written it again); the '
                'real client IP is no longer available. Use Component Management → Nginx Reverse Proxy '
                'Management → Repair Now.',
            )
        )
    names = answered(state, 'unknown')
    if state['real_ip'] in ('stale', 'unconfirmed') and names:
        out.append(
            ui.t(
                f'{names} 当前没有经 HTTPS 应答，无法确认真实访客 IP 是否仍然有效。请检查 Nginx 是否运行，'
                '再使用“检测与验证”；这不代表需要重新修复。',
                f'{names} does not answer over HTTPS, so whether the real client IP still works is not known. '
                'Check that Nginx runs, then use Detect and Verify; this is no reason to repair again.',
            )
        )
    return out
