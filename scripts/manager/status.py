"""The state of a deployment as the menu shows it.

collect() only looks: files, `docker inspect`, `systemctl is-active`, the
process list, one request to the service's own loopback listener and, after
a proxy repair, the whole proof of each domain in question: two HTTPS requests
to this host's own Nginx, one for each of the two visitors, without retries
(proxy_repair/verification.py). It never contacts GitHub, never starts or wakes
Tianai, restarts nothing and writes nothing, so it can run every time the menu
opens. What cannot be read
is "unknown", never assumed to be fine; "verified" is used only for what was
actually verified and recorded.
"""

import json
import os
import platform
import subprocess
import time
from pathlib import Path

from . import components, docker_host, messages, nginx_sites, overview
from .target import READ_ERRORS, UNITS

# code: (Chinese, English, color); colors: 32 good, 33 attention, 31 bad.
STATES = {
    'installed': ('已安装', 'Installed', '32'),
    'not-installed': ('未安装', 'Not installed', None),
    'damaged': ('已损坏或不完整', 'Damaged or incomplete', '31'),
    # Tianai's service file, which the extension brings along.
    'extension-damaged': (
        '服务文件损坏或缺失，需重新安装当前版本的扩展',
        'Service file damaged or missing; the same release must be installed again',
        '31',
    ),
    # Tianai where the panel resets the directory: no fault, nothing to repair.
    'unsupported': (
        '当前部署目录不支持，已跳过，无需修复',
        'Not supported in this deployment directory; skipped, no repair needed',
        None,
    ),
    'undetermined': (
        '无法确认当前部署目录是否支持，保持停用',
        'Support in this deployment directory cannot be determined; stays off',
        '33',
    ),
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


def method_text(ui, method):
    panel, kind = method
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


def real_ip(target, names=None):
    """What holds of the real client address, looked up now:

    real_ip          the state of all domains together (verification.now)
    real_ip_domains  [(domain, answer, why)] (verification.current)
    verified_at, verified_names   the last complete verification, and what it
                     was true for; None and [] when there was none
    last_repair      verification.last_repair(), or None

    names: the hostnames in front of the deployment, where they are known
    already (overview.names_in_front)."""
    from proxy_repair import diagnosis, verification

    from . import backups

    out = {
        'real_ip': 'unknown',
        'real_ip_domains': [],
        'verified_at': None,
        'verified_names': [],
        'last_repair': None,
    }
    try:
        trust = backups.proxy_trust(target)
        if target.kind == 'docker' and trust is None:
            info = target.container()
            env = docker_host.container_env(info) if info else {}
            trust = {k: env.get(k) for k in docker_host.TRUST_KEYS}
            if os.geteuid() != 0 and docker_host.trust_file(target.home).exists():
                return out
        directory = diagnosis.record_dir(target)
        record = verification.load(directory) if directory else None
        # Nothing is asked about the sites while no proxy is trusted.
        if names is None and verification.standing(trust or {}, record) not in ('off', 'restored'):
            names = overview.names_in_front(target)
        state, found = verification.now(trust or {}, record, present=names)
        out.update(real_ip=state, real_ip_domains=found)
        out['last_repair'] = verification.last_repair(record)
        if verification.standing(trust or {}, record) == 'in-force':
            whole = verification.full(record)
            if whole:
                out.update(verified_at=whole['at'], verified_names=whole['domains'])
    except READ_ERRORS:
        out.update(real_ip='unknown', real_ip_domains=[])
    return out


def tianai(target, info=None, service='running'):
    """'unsupported' or 'undetermined' where the deployment is, else
    'not-installed', 'damaged', 'extension-damaged', 'running', 'sleeping',
    'stopped' or 'unknown'."""
    state = components.local_state(target.destination)
    if state == 'absent':
        return 'not-installed'
    if state in ('damaged', 'extension-damaged', *components.UNUSABLE):
        return state
    if service != 'running':
        return 'stopped'
    running = components.runtime_running(target, info)
    return 'unknown' if running is None else 'running' if running else 'sleeping'


def collect(target):
    """Everything the main screen shows, as codes and plain values: what the
    chooser shows of it (overview.read) and what only this screen does."""
    out = overview.read(target)
    info = target.container() if target.kind == 'docker' else None
    installed = out['version']
    out['system'] = system()
    out['electerm'] = target.host_version(info)
    out['tianai'] = tianai(target, info, out['service']) if installed else 'not-installed'
    if installed:
        out.update(permissions(target))
        names = out['domains']
        out.update(real_ip(target, names and nginx_sites.in_question(target, names)))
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
            verified_names=[],
            real_ip_domains=[],
            last_repair=None,
        )
    return out


def when(value):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(value)) if value else ''


def repair_text(ui, state):
    if not state.get('expires') or state['repair'] not in ('valid', 'expired'):
        return shown(ui, state['repair'])
    until = when(state['expires'])
    return shown(ui, state['repair'], (f'（一次性，至 {until}）', f' (single use, until {until})'))


REPAIRED = {
    'completed': ('已完成', 'completed', '32'),
    'partial': ('已完成，部分域名未修复', 'completed, some domains not repaired', '33'),
    'failed': ('失败', 'failed', '31'),
}
REPAIRED_FROM = {
    'console': ('在网页中', 'from the web console'),
    'terminal': ('在终端', 'from the terminal'),
}


def last_repair_text(ui, state):
    """The last repair as what it is, something of the past: neither the
    permission nor what holds now."""
    from proxy_repair import verification

    found = state.get('last_repair')
    if not found:
        return ui.t('没有记录', 'none on record')
    zh, en, color = REPAIRED.get(found.get('result'), ('未知', 'unknown', '33'))
    if found.get('result') == 'failed':
        code, cause = found.get('code'), found.get('cause')
        if code in verification.UNFINISHED:
            zh, en = zh + '，未完全撤销', en + ', not undone completely'
        elif found.get('untouched'):
            zh, en = zh + '，未作更改', en + ', nothing was changed'
        else:
            zh, en = zh + '，已回滚', en + ', rolled back'
        reason = messages.code(code, ui.lang).rstrip('。.')
        # The code alone: its text is that of a repair that was undone.
        first = ui.t(f'；最初的失败：{cause}', f'; it failed first with: {cause}') if cause else ''
        zh, en = f'{zh}（{reason}{first}）', f'{en} ({reason}{first})'
    where = REPAIRED_FROM.get(found.get('by'), ('', ''))
    return f'{when(found["at"])} ' + ui.t(where[0], where[1] + ' ') + ui.paint(color, ui.t(zh, en))


def answered(state, *answers, why=None):
    """The domains with one of these answers (and this reason), as one string."""
    found = state.get('real_ip_domains') or ()
    return ', '.join(d for d, a, code in found if a in answers and why in (None, code))


# (one answer of verification.current, in words for a count, for one domain).
ANSWERS = {
    'lost': (('个已失效', 'no longer in force'), ('能够应答，但不再有有效的私有证明', 'answers, but no longer with a valid private proof')),
    'left': (('个未修复', 'not repaired'), ('未修复', 'not repaired')),
    'unknown': (('个无法确认', 'not confirmed'), ('没有可用的应答', 'gives no usable answer')),
    'gone': (('个已没有站点', 'without a site'), ('Nginx 中已没有指向本部署的站点', 'no site of Nginx leads here under this name any more')),
    'unchecked': (('个尚未检查', 'not checked yet'), ('尚未检查', 'not checked yet')),
    'holds': (('个已验证', 'verified'), ('当前有效', 'holds now')),
}  # fmt: skip


def why_text(answer, why):
    """(zh, en) of one domain's answer, with its reason."""
    from proxy_repair import diagnosis, verification

    zh, en = ANSWERS[answer][1]
    if answer == 'unknown' and why:
        zh, _, en = diagnosis.silent_text(why).partition(' / ')
    if why == verification.NOT_DISTINCT:
        zh, _, en = diagnosis.FAILED[why].partition(' / ')
        return f'{zh}，需要修复', f'{en}; needs a repair'
    if answer == 'left' and why == 'proxy-proof-failed':
        return (
            '能够应答，但没有有效的私有证明，需要修复',
            'answers without a valid private proof; needs a repair',
        )
    if answer == 'left' and why:
        # The fact; what to do about it is said by the check itself.
        reasons = messages.code(why, 'zh').split('。')[0], messages.code(why, 'en').split('. ')[0]
        return f'{zh}（{reasons[0]}）', f'{en} ({reasons[1].rstrip(".")})'
    return zh, en


def by_domain(state):
    """(zh, en): every domain with what holds for it now and why; what is
    wrong comes first and hides neither the good ones nor the unknown."""
    found = state.get('real_ip_domains') or ()
    groups = {}
    for answer in ANSWERS:
        for domain, own, why in found:
            if own == answer:
                groups.setdefault((answer, why), []).append(domain)
    texts = [(', '.join(names), *why_text(*key)) for key, names in groups.items()]
    return (
        '；'.join(f'{names}：{zh}' for names, zh, _ in texts),
        '; '.join(f'{names}: {en}' for names, _, en in texts),
    )


def counts(state):
    """(zh, en) such as "1 个已验证，1 个无法确认", or None where all are alike."""
    found = [answer for _, answer, _ in state.get('real_ip_domains') or ()]
    kinds = [a for a in ('holds', 'unknown', 'lost', 'left', 'unchecked', 'gone') if a in found]
    if 'holds' not in kinds or len(kinds) < 2:
        return None
    return (
        '，'.join(f'{found.count(a)} {ANSWERS[a][0][0]}' for a in kinds),
        ', '.join(f'{found.count(a)} {ANSWERS[a][0][1]}' for a in kinds),
    )


def last_full(state):
    """(zh, en): the last complete verification with its date and, when it was
    not for the same domains as today's, what it was true for."""
    at = when(state.get('verified_at'))
    if not at:
        return None
    then = sorted(state.get('verified_names') or ())
    known = sorted(d for d, *_ in state.get('real_ip_domains') or ())
    if not then or not known or then == known:
        return f'上次完整验证：{at}', f'last complete check: {at}'
    names = ', '.join(then)
    return (
        f'上次完整验证：{at}，当时只包括 {names}',
        f'last complete check: {at}, then only for {names}',
    )


def real_ip_text(ui, state):
    """What holds now, domain by domain where they differ, and separately when
    all of them were last verified together."""
    code = state['real_ip']
    label = counts(state)
    if label:
        color = STATES[code][2]
        text = ui.t(*label)
        text = ui.paint(color, text) if color else text
    else:
        text = shown(ui, code)
    whole = last_full(state)
    if code == 'verified':
        parts = [('当前有效', 'holds now')]
    else:
        parts = [by_domain(state)] if state.get('real_ip_domains') else []
    parts += [whole] if whole else []
    if not parts:
        return text
    return text + ui.t('（' + '；'.join(zh for zh, _ in parts) + '）', ' (' + '; '.join(en for _, en in parts) + ')')  # fmt: skip


def advice(state):
    """[(kind, zh, en)]: what to do about the domains that are not verified, the
    same in every view. 'repair': the site answers without the proof, only a
    repair puts it back; 'reach': no usable answer, which says nothing about
    the proof; 'check': nobody looked yet."""
    from proxy_repair import diagnosis, verification

    out = []
    mixed = answered(state, 'lost', 'left', why=verification.NOT_DISTINCT)
    lost = ', '.join(
        d
        for d, answer, why in state.get('real_ip_domains') or ()
        if answer == 'lost' and why != verification.NOT_DISTINCT
    )
    left = answered(state, 'left', why='proxy-proof-failed')
    if mixed:
        zh, _, en = diagnosis.FAILED[verification.NOT_DISTINCT].partition(' / ')
        out.append(('repair', f'{mixed}：{zh}，需要修复。', f'{mixed}: {en}; it needs a repair.'))
    if lost:
        out.append((
            'repair',
            f'{lost} 此前已验证，现在能够应答，但不再有有效的私有证明，真实访客 IP 已不可用，需要重新修复。'
            '修复后由面板或人工重新生成站点配置是常见原因。',
            f'{lost} was verified before and answers, but no longer with a valid private proof; the real client IP is not '
            'available and needs another repair. A site configuration written again since the repair, by a panel or by '
            'hand, is a common cause.',
        ))  # fmt: skip
    if left:
        out.append((
            'repair',
            f'{left} 的 Nginx 站点能够应答，但没有有效的私有证明，需要修复。',
            f'The Nginx site of {left} answers without a valid private proof and needs a repair.',
        ))  # fmt: skip
    silent = answered(state, 'unknown')
    if silent:
        out.append((
            'reach',
            f'{silent} 当前无法确认：请检查站点与 Nginx 能否正常访问，再使用“检测与验证”；这不代表需要重新修复。',
            f'{silent} cannot be confirmed now: check that the site and Nginx can be reached, then use Detect and '
            'Verify; this is no reason to repair again.',
        ))  # fmt: skip
    new, gone = answered(state, 'unchecked'), answered(state, 'gone')
    if new:
        out.append((
            'check',
            f'{new} 尚未检查，请使用“检测与验证”。',
            f'{new} was not checked yet: use Detect and Verify.',
        ))  # fmt: skip
    if gone:
        out.append((
            'check',
            f'{gone} 此前已验证，但 Nginx 中已没有以此域名指向本部署的站点。如属有意移除，请使用“检测与验证”更新记录。',
            f'{gone} was verified before, but no site of Nginx leads here under this name any more. If that was '
            'intended, Detect and Verify brings the record up to date.',
        ))  # fmt: skip
    return out


IN_TERMINAL = (
    '请执行“组件管理 → Nginx 反向代理管理 → 在终端立即修复”。',
    ' Use Component Management → Nginx Reverse Proxy Management → Repair Now from the Terminal.',
)


def tianai_text(ui, code):
    if code in ('running', 'sleeping', 'stopped', 'unknown'):
        return shown(ui, 'installed') + ' / ' + shown(ui, code)
    return shown(ui, code)


def lines(ui, state):
    """The status block above the main menu: first what people know the
    deployment by, then everything else about it."""
    t = ui.t
    version = state['version']
    out = [
        *overview.aligned(overview.headline(ui, state)),
        '',
        *(name + t('：', ': ') + value for name, value in overview.identity(ui, state)),
        'Electerm Web' + t('：', ': ') + (state['electerm'] or t('未知', 'Unknown')),
        'CAPTCHA Plus' + t('：', ': ') + ('v' + version if version else shown(ui, 'not-installed')),
    ]
    if version:
        out += [
            t('天爱运行时：', 'Tianai Runtime: ') + tianai_text(ui, state['tianai']),
            t('在线更新：', 'Online Update: ')
            + shown(ui, state['update'])
            + (
                t('，宿主服务', ', host service ') + shown(ui, state['host_service'])
                if state['update'] == 'authorized' and state.get('host_service') != 'running'
                else ''
            ),
            t('Nginx 网页修复授权：', 'Nginx Web Repair Authorization: ') + repair_text(ui, state),
            t('真实访客 IP：', 'Real Client IP: ') + real_ip_text(ui, state),
        ]
    return [*out, t('操作系统：', 'Operating System: ') + state['system']]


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
    for kind, zh, en in advice(state):
        more = IN_TERMINAL if kind == 'repair' else ('', '')
        out.append(ui.t(zh + more[0], en + more[1]))
    return out
