"""Docker host components from the terminal: online update, proxy repair, status.

The host agent always runs for a Docker host administered as root: it keeps
CAPTCHA Plus registered (the persistence guard). Everything else is
authorized on its own: enabling online update grants the agent the 'update'
capability only; authorize-repair grants one single-use, expiring console
repair for one domain only. The container never gets the Docker socket,
privileges or host paths beyond its private request folder.
"""

import datetime
import json
import os
import subprocess

import provision_updater
from manager import (
    access,
    common,
    compose_registration,
    consent,
    docker_host,
    docker_install,
    lang,
    messages,
    preflight,
    report,
    results,
)
from manager.target import Target
from proxy_repair import docker_job, nginx_route, repair_plan, root_helper, terminal_setup


def require_root(what):
    common.require(
        os.geteuid() == 0,
        what + ' changes root-owned host configuration; run it as root (for example with sudo)',
    )


def registered(dep):
    common.require(
        docker_install.deploy.managed(dep.destination),
        'Install CAPTCHA Plus into this Compose service first',
    )
    state, queue = compose_registration.status(dep.compose, dep.home)
    common.require(
        state == 'registered',
        'CAPTCHA Plus is not registered in '
        + str(dep.compose)
        + '; run "install.sh docker upgrade" first',
    )
    return queue


def ensure_queue_registration(dep):
    """The request folder and its mount (installs made as root have both). Returns
    True when the container was recreated to attach it."""
    uid, gid = docker_host.container_user(dep.cmd, dep.service)
    docker_host.ensure_agent_dir(dep.home)
    docker_host.ensure_queue(dep.home, uid, gid)
    if not compose_registration.register(dep.compose, dep.service, dep.home, dep.project, True):
        return False
    docker_install.recreate(dep.cmd, dep.service)
    docker_install.check_http(dep.cmd, dep.service, True)
    return True


def grant_text(grant):
    until = datetime.datetime.fromtimestamp(grant['expiresAt']).strftime('%Y-%m-%d %H:%M')
    return until


def describe_deployment(plan, dep):
    if dep.standalone:
        plan.note('detected', f'独立容器 / Standalone container: {dep.compose.parent.name}')
        return
    plan.note(
        'detected',
        lang.t(
            f'Docker Compose {dep.compose}，服务 {dep.service}，项目 {dep.project}',
            f'Docker Compose {dep.compose}, service {dep.service}, project {dep.project}',
        ),
    )


def enable_update(args, dep):
    """Grant the host agent the update capability (after a successful install)."""
    caps = docker_host.capabilities(dep.home)
    want = {'tianai': bool(args.tianai)}
    previous = dict(caps)
    ensure_queue_registration(dep)
    if caps['update'] != want:
        caps['update'] = want
        docker_host.save_capabilities(dep.home, caps)
    try:
        provision_updater.provision_docker_agent(dep)
    except BaseException:
        docker_host.save_capabilities(dep.home, previous)
        raise


def disable_update(dep):
    """Withdraw the update capability; the agent keeps guarding the registration."""
    with common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS):
        caps = docker_host.capabilities(dep.home)
        caps['update'] = None
        docker_host.save_capabilities(dep.home, caps)
    provision_updater.provision_docker_agent(dep)


def refresh_agent(dep):
    """After a terminal install or upgrade: the agent (persistence guard) runs this
    release's code."""
    ensure_queue_registration(dep)
    provision_updater.provision_docker_agent(dep)


def require_agent_release(dep, target):
    """An earlier release cannot run the host agent that is installed from its directory."""
    common.require(
        not preflight.predates_persistence(target)
        or provision_updater.docker_agent_state(dep) == 'absent',
        preflight.DOWNGRADE.format(target=target),
    )


def plan_update(plan, dep, enable, fresh=False):
    state = 'absent' if fresh else provision_updater.docker_agent_state(dep)
    plan.note(
        'install' if state == 'absent' else 'upgrade',
        '宿主代理（root systemd 服务，本身不包含任何网页授权）：持续保持 CAPTCHA Plus 注册在 Compose 文件中；面板覆盖文件或重建后自动恢复，'
        '无法恢复时停止容器而不是让它只凭密码运行 / '
        'host agent (root systemd service; by itself it gives the console no permission) keeping CAPTCHA Plus registered: it restores the Compose '
        'registration after a panel rewrite or rebuild, and stops the container rather than let it run '
        'with the password only when that fails',
    )
    if enable:
        plan.note(
            'grant',
            '在线更新：宿主代理只能对此服务安装签名校验通过的最新正式版本；不包含 Nginx 修复权限 / '
            "online update: the host agent can only install this extension's newest signature-verified release "
            'into this service; it does not include Nginx repair',
        )


def sites_text(found):
    """The HTTPS sites one plan covers: all domains of the deployment."""
    return ', '.join('https://' + d for d in found.get('domains') or [found['domain']])


def skipped_note(plan, found):
    for domain, reason in found.get('skipped') or ():
        plan.note(
            'caution',
            f'{domain}: '
            + lang.t('不在本计划中，保持不变：', 'not in this plan, left unchanged: ')
            + messages.text(reason),
        )
    repair_plan.recommend_one_domain(plan, found.get('domains'))
    for place in found.get('ignored') or ():
        plan.note(
            'caution',
            lang.t(
                'Nginx 忽略了重复的 server_name，不影响本次修复：',
                'Nginx ignores a duplicate server_name; it does not affect this repair: ',
            )
            + str(place),
        )


def grant_hours(args):
    raw = str(args.grant_hours or docker_host.GRANT_HOURS_DEFAULT)
    common.require(
        raw.isdecimal() and 1 <= int(raw) <= docker_host.GRANT_HOURS_MAX,
        '--grant-hours must be 1-168',
    )
    return int(raw)


def grant_facts(found, bound=True):
    """What the consent to a grant is for. bound=False in the plan of an
    installation: the container is recreated afterwards, so its network and
    gateway are read again then (the grant itself always names them)."""
    keys = ('domain', 'domains', 'port', 'helper', 'config')
    return {k: found[k] for k in (*keys, *(('gateway', 'network') if bound else ()))}


def describe_grant(plan, found, hours, bound=True):
    """The console's repair permission: exactly which sites, how long, how often."""
    skipped_note(plan, found)
    plan.note(
        'detected',
        f'Nginx: {sites_text(found)} → 127.0.0.1:{found["port"]} ({found["source"]}) · '
        + (
            lang.t('容器网关 ', 'container gateway ') + f'{found["gateway"]} ({found["network"]})'
            if found.get('gateway')
            else lang.t('容器网关在创建后确定', 'the container gateway is known once it is created')
        )
        + ' · '
        + lang.pick(nginx_route.real_ip_text(found.get('real_ip'))),
    )
    repair_plan.name_site_files(plan, nginx_route.site_pairs(found))
    plan.need(
        'docker-repair-grant',
        grant_facts(found, bound),
        'grant',
        f'网页一键修复 {sites_text(found)}：{hours} 小时内有效、仅可使用一次；不包含在线更新权限 / '
        f'one console repair for {sites_text(found)}, valid {hours} h, single use; it does not include online updates',
    )
    plan.note(
        'reuse' if found['existing'] else 'install',
        f'固定 root 修复器 {found["helper"]}（只能修改上述站点） / fixed root helper {found["helper"]} (changes only those sites)',
    )
    plan.note(
        'preserve',
        'Nginx 站点配置：本次只授权，不修改也不重载 Nginx；在网页中点击“立即修复”时才修改 / '
        'the Nginx site configuration: this only gives the permission and neither changes nor reloads Nginx; only '
        'Repair now in the web console does',
    )
    plan.note(
        'safety',
        '修复时：Nginx 先校验再重载，容器信任仅网关 IP + 私有令牌，最后经 HTTPS 端到端验证；任一步失败全部回滚 / '
        'on repair: Nginx is tested before reload, trust is the gateway IP plus a private token, and the HTTPS route '
        'is verified end to end; any failure rolls everything back',
    )


def grant(dep, found, hours):
    """Install or update the helper and give the console its single-use grant."""
    with common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS):
        docker_job.install_helper(found)
        ensure_queue_registration(dep)
        caps = docker_host.capabilities(dep.home)
        caps['repair'] = docker_host.new_grant(
            found['domain'],
            found['port'],
            found['gateway'],
            found['network'],
            found['helper'],
            hours,
        )
        docker_host.save_capabilities(dep.home, caps)
    common.require(
        docker_host.grant_state(docker_host.capabilities(dep.home)['repair']) == 'usable',
        'The repair grant could not be verified',
    )
    return caps['repair']


def run_authorize(args):
    require_root('docker authorize-repair')
    dep, _ = docker_host.deployment(args)
    queue = registered(dep)
    hours = grant_hours(args)
    found = docker_job.assess(dep, args.domain)
    plan = consent.Plan(
        '授权计划：仅授权在网页中修复 Nginx（Docker） / '
        'Execution plan: only authorize the Nginx repair in the web console (Docker)'
    )
    describe_deployment(plan, dep)
    describe_grant(plan, found, hours)
    if provision_updater.docker_agent_state(dep) == 'absent':
        plan_update(plan, dep, False)
    if not queue:
        plan.note(
            'restart',
            f'{dep.service}: '
            + lang.t(
                '在 Compose 文件中加入私有请求目录挂载并重建一次',
                'the private request folder is added to the Compose registration; recreated once',
            ),
        )
    if not consent.accept(plan, args.yes):
        return False
    report.stage('authorization')
    common.require(
        consent.approved('docker-repair-grant', grant_facts(found), lambda p: None), 'Not approved'
    )
    given = grant(dep, found, hours)
    provision_updater.provision_docker_agent(dep)
    access.granted(found['domains'], access.single_use(given))
    results.after_grant(Target.of(args))
    return True


def run_repair(args):
    """Repair now, from the terminal, with root's own rights: the console's
    single-use grant is neither needed nor used up."""
    require_root('docker repair-ip')
    dep, _ = docker_host.deployment(args)
    registered(dep)
    found = docker_job.assess(dep, args.domain)
    plan = consent.Plan(
        '修复计划：在终端修复访客 IP（Docker） / Execution plan: repair IP from the terminal (Docker)'
    )
    describe_deployment(plan, dep)
    skipped_note(plan, found)
    repair_plan.name_site_files(plan, nginx_route.site_pairs(found))
    facts = grant_facts(found)
    plan.need(
        'docker-repair-run',
        facts,
        'restart',
        f'为 {sites_text(found)} 加入 Nginx 私有证明、写入代理信任（网关 {found["gateway"]} + 令牌）并重启 {dep.service}，'
        '再验证 HTTPS 链路；任一步失败即回滚 / '
        f'add the private proof to Nginx for {sites_text(found)}, set proxy trust (gateway {found["gateway"]} plus token), '
        f'restart {dep.service} and verify the HTTPS route; any failure rolls everything back',
    )
    if not found['existing']:
        plan.note(
            'install', lang.t('固定 root 修复器 ', 'fixed root helper ') + str(found['helper'])
        )
    plan.note(
        'preserve',
        '网页一键修复授权与在线更新授权的现状；无关的 Nginx 站点 / '
        'the console repair and online update permissions as they are; unrelated Nginx sites',
    )
    if not consent.accept(plan, args.yes):
        return False
    report.stage('nginx')
    common.require(consent.approved('docker-repair-run', facts, lambda p: None), 'Not approved')
    docker_job.install_helper(found)
    target = Target('docker', dep.compose, service=dep.service, project=dep.project)
    # With a journal left, the repair was not undone completely.
    with results.watched(
        target, results.snapshot(target), also=lambda: not docker_job.journal_exists(dep.home)
    ):
        report.touched()
        result = docker_job.repair(dep, found, terminal_setup.show_progress, web=False)
    terminal_setup.record_result(result)
    return True


def run_revoke_console(args):
    """Only the console's permission to start a repair."""
    require_root('docker revoke-web-repair')
    dep, _ = docker_host.deployment(args)
    state = docker_host.grant_state(docker_host.capabilities(dep.home)['repair'])
    plan = consent.Plan(
        '执行计划：撤销网页修复授权（Docker） / Execution plan: revoke the console repair permission (Docker)'
    )
    describe_deployment(plan, dep)
    if state == 'none':
        plan.note(
            'detected',
            '当前没有网页一键修复授权 / there is no console repair permission',
        )
    else:
        plan.need(
            'docker-revoke-console',
            {'home': str(dep.home)},
            'remove',
            lang.t(
                '宿主代理中的一次性网页修复授权（当前状态：'
                + lang.pick(STATUS_TEXT.get(state, state), 'zh')
                + '）',
                f"the host agent's single-use console repair grant (now: {state})",
            ),
        )
    terminal_setup.describe_kept(plan)
    if not consent.accept(plan, args.yes):
        return False
    if state != 'none':
        with common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS):
            docker_job.revoke_console(dep)
        common.require(
            docker_host.capabilities(dep.home)['repair'] is None, 'The grant is still present'
        )
    report.record('done', '网页一键修复授权已撤销 / Console repair permission revoked')
    terminal_setup.record_kept(
        dep.home,
        update=bool(docker_host.capabilities(dep.home)['update']),
        trust=docker_host.trust_file(dep.home).exists(),
        guard=provision_updater.docker_agent_state(dep) == 'active',
    )
    return True


def run_revoke(args):
    """Restore the original proxy configuration: Nginx sites, helper, trust, grant."""
    require_root('docker revoke-repair')
    dep, _ = docker_host.deployment(args)
    helper = docker_job.helper_for(dep.compose, dep.service)
    caps = docker_host.capabilities(dep.home)
    trust = docker_host.trust_file(dep.home).exists()
    plan = consent.Plan(
        '执行计划：恢复原始代理配置（Docker） / Execution plan: restore the original proxy configuration (Docker)'
    )
    describe_deployment(plan, dep)
    present = helper.parent.exists() or trust or caps['repair']
    if present:
        plan.need(
            'docker-revoke',
            {'helper': str(helper)},
            'remove',
            '恢复 Nginx 站点，删除修复器、代理信任与网页修复授权 / restore the Nginx site; remove the helper, '
            'the proxy trust and the console repair grant',
        )
        terminal_setup.describe_restore(plan)
        if trust:
            plan.note(
                'restart',
                f'{dep.service}: '
                + lang.t('重启一次以移除代理信任', 'restarted once without proxy trust'),
            )
    else:
        plan.note(
            'detected',
            '没有由 CAPTCHA Plus 修改的代理配置 / no proxy configuration was changed by CAPTCHA Plus',
        )
    if not consent.accept(plan, args.yes):
        return False
    if present:
        report.stage('nginx')
        common.require(
            consent.approved('docker-revoke', {'helper': str(helper)}, lambda p: None),
            'Not approved',
        )
        with common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS):
            changed = docker_job.revoke(dep)
            report.touched()
            if changed and dep.registration() == 'extension':
                docker_job.restart(dep)
            report.stage('verify')
            if dep.registration() == 'extension':
                docker_install.check_http(dep.cmd, dep.service, True)
        if provision_updater.docker_agent_state(dep) != 'absent':
            provision_updater.provision_docker_agent(dep)
    terminal_setup.record_restored(
        update=bool(docker_host.capabilities(dep.home)['update']), present=bool(present)
    )
    return True


def remove_components(dep):
    """For uninstall, after the agent was stopped and the extension unregistered:
    revoke repair and clear the capabilities. Returns a list of (status, label, detail)."""
    results = []
    try:
        docker_job.revoke(dep)
        results.append(
            (
                'done',
                'Nginx 站点已恢复，代理信任与修复授权已移除 / Nginx sites restored; proxy trust and repair permission removed',
                '',
            )
        )
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        results.append(
            (
                'failed',
                'Nginx 修复 / Nginx repair',
                lang.t('没有完全撤销：', 'not fully revoked: ') + messages.explain(exc),
            )
        )
    try:
        if docker_host.capabilities_file(dep.home).exists():
            docker_host.save_capabilities(dep.home, {'update': None, 'repair': None})
    except (common.InstallError, OSError, ValueError) as exc:
        results.append(('failed', '宿主代理授权 / Host agent permissions', messages.explain(exc)))
    return results


def component_status(dep):
    """Plain facts about the host components, for status and diagnostics."""
    out = {}
    try:
        out['registration'] = dep.registration()
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError):
        out['registration'] = 'unknown'
    try:
        out['compose'] = compose_registration.status(dep.compose, dep.home)[0]
    except (common.InstallError, OSError, ValueError):
        out['compose'] = 'unknown'
    try:
        caps = docker_host.capabilities(dep.home)
    except (common.InstallError, OSError, ValueError):
        caps = {'update': None, 'repair': None}
    out['update'] = bool(caps['update'])
    out['repair'] = docker_host.grant_state(caps['repair'])
    out['agent'] = provision_updater.docker_agent_state(dep)
    out['trust'] = docker_host.trust_file(dep.home).exists()
    helper = docker_job.helper_for(dep.compose, dep.service)
    out['helper'] = root_helper.helper_state(helper) if helper.parent.exists() else 'absent'
    return out


STATUS_TEXT = {
    'registered': '已写入 / registered',
    'absent': '缺失 / absent',
    'edited': '被修改过 / edited',
    'unknown': '未知 / unknown',
    'none': '未授权 / none',
    'usable': '有效 / usable',
    'expired': '已过期 / expired',
    'consumed': '已使用 / consumed',
    'active': '运行中 / active',
    'inactive': '未运行 / inactive',
    'current': '本版本 / current',
    'compatible': '来自旧版本，仍可使用 / compatible',
    'upgradable': '来自旧版本，需要更新 / upgradable',
}


def print_status(dep):
    s = component_status(dep)
    labels = {
        'extension': 'CAPTCHA Plus 已加载 / loaded',
        'base': '警告：容器在没有 CAPTCHA Plus 的情况下运行，登录仅受宿主密码保护 / WARNING: running WITHOUT CAPTCHA Plus; sign-in is password-only',
        'missing': '容器不存在 / no container',
        'partial': '警告：容器只有部分 CAPTCHA Plus 挂载 / WARNING: the container has only some CAPTCHA Plus mounts',
        'unknown': '无法确认 / unknown',
    }

    def line(label, value, *more):
        print(lang.pick(label) + ':', lang.pick(STATUS_TEXT.get(value, value)), *more)

    line('注册状态 / Registration', labels.get(s['registration'], s['registration']))
    line('Compose 文件 / Compose file', s['compose'], '·', dep.compose)
    if s['registration'] in ('base', 'partial') or s['compose'] != 'registered':
        print(
            lang.t('  重新注册：', '  Re-register: ')
            + 'install.sh docker upgrade --compose-file '
            + str(dep.compose)
            + ' --service '
            + dep.service
        )
    line('在线更新 / Online update', '已授权 / enabled' if s['update'] else '未授权 / disabled')
    line('网页一键修复授权 / Console repair grant', s['repair'])
    line(
        '代理信任 / Proxy trust', '已配置 / configured' if s['trust'] else '未配置 / not configured'
    )
    line('修复器 / Repair helper', s['helper'])
    line('宿主代理（持久化保护） / Host agent (persistence guard)', s['agent'])
    guard = (
        docker_host.read_private(docker_host.agent_dir(dep.home) / 'state.json')
        if docker_host.agent_dir(dep.home).is_dir()
        else None
    )
    last = (json.loads(guard).get('guard') if guard else None) or {}
    if last:
        line(
            '最近一次保护动作 / Last guard action',
            str(last.get('action')),
            last.get('reason', ''),
            last.get('at', ''),
        )
    return s
