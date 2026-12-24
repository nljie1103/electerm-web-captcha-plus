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
    common,
    compose_registration,
    consent,
    docker_host,
    docker_install,
    preflight,
    report,
)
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
        f'Docker Compose {dep.compose}，服务 {dep.service}，项目 {dep.project} / '
        f'Docker Compose {dep.compose}, service {dep.service}, project {dep.project}',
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


def plan_update(plan, dep, enable):
    state = provision_updater.docker_agent_state(dep)
    plan.note(
        'install' if state == 'absent' else 'upgrade',
        '宿主代理（root systemd 服务）：持续保持 CAPTCHA Plus 注册在 Compose 文件中；面板覆盖文件或重建后自动恢复，'
        '无法恢复时停止容器而不是让它只凭密码运行 / '
        'host agent (root systemd service) keeping CAPTCHA Plus registered: it restores the Compose '
        'registration after a panel rewrite or rebuild, and stops the container rather than let it run '
        'with the password only when that fails',
    )
    if enable:
        plan.note(
            'grant',
            '宿主代理的“更新 CAPTCHA Plus”能力：只能对此 Compose 服务安装本扩展的稳定版本 / '
            "the host agent's update capability: it can only install this extension's stable releases into this Compose service",
        )


def sites_text(found):
    """The HTTPS sites one plan covers: all domains of the deployment."""
    return ', '.join('https://' + d for d in found.get('domains') or [found['domain']])


def skipped_note(plan, found):
    for domain, reason in found.get('skipped') or ():
        plan.note(
            'caution',
            f'https://{domain} 不在本计划中，保持不变 / not in this plan, left unchanged: {reason}',
        )
    repair_plan.recommend_one_domain(plan, found.get('domains'))
    for place in found.get('ignored') or ():
        plan.note(
            'caution',
            f'Nginx 忽略了重复的 server_name，不影响本次修复 / Nginx ignores a duplicate server_name; '
            f'it does not affect this repair: {place}',
        )


def run_authorize(args):
    require_root('docker authorize-repair')
    dep, _ = docker_host.deployment(args)
    queue = registered(dep)
    hours = int(args.grant_hours or docker_host.GRANT_HOURS_DEFAULT)
    common.require(1 <= hours <= docker_host.GRANT_HOURS_MAX, '--grant-hours must be 1-168')
    found = docker_job.assess(dep, args.domain)
    plan = consent.Plan('授权计划 / Execution plan: authorize console proxy repair (Docker)')
    describe_deployment(plan, dep)
    skipped_note(plan, found)
    plan.note(
        'detected',
        f'Nginx: {sites_text(found)} → 127.0.0.1:{found["port"]} ({found["source"]}) · '
        f'容器网关 / container gateway {found["gateway"]} ({found["network"]}) · '
        + nginx_route.real_ip_text(found.get('real_ip')),
    )
    facts = {
        k: found[k] for k in ('domain', 'domains', 'port', 'gateway', 'network', 'helper', 'config')
    }
    plan.need(
        'docker-repair-grant',
        facts,
        'grant',
        f'后台一键修复 {sites_text(found)}：{hours} 小时内有效、仅可使用一次；不包含软件更新权限 / '
        f'one console repair for {sites_text(found)}, valid {hours} h, single use; it grants no software updates',
    )
    plan.note(
        'reuse' if found['existing'] else 'install',
        f'固定 root 修复器 {found["helper"]}（只能修改上述站点） / fixed root helper (changes only that site)',
    )
    if provision_updater.docker_agent_state(dep) == 'absent':
        plan_update(plan, dep, False)
    if not queue:
        plan.note(
            'restart',
            f'{dep.service}: 在 Compose 文件中加入私有请求目录挂载并重建一次 / '
            'the private request folder is added to the Compose registration; recreated once',
        )
    plan.note(
        'safety',
        '修复时：Nginx 先校验再重载，容器信任仅网关 IP + 私有令牌，最后经 HTTPS 端到端验证；任一步失败全部回滚 / '
        'on repair: Nginx is tested before reload, trust is the gateway IP plus a private token, and the HTTPS route '
        'is verified end to end; any failure rolls everything back',
    )
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('docker-repair-grant', facts, lambda p: None), 'Not approved')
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
    provision_updater.provision_docker_agent(dep)
    report.record(
        'done',
        '后台一键 IP 修复 / Console IP repair',
        found['domain'] + ' · 有效至 / valid until ' + grant_text(caps['repair']),
    )
    print(
        'Open Access protection in the console and choose Repair now / 在后台“访问保护”中点击立即修复。'
    )
    return True


def run_repair(args):
    require_root('docker repair-ip')
    dep, _ = docker_host.deployment(args)
    registered(dep)
    found = docker_job.assess(dep, args.domain)
    plan = consent.Plan('IP 修复计划 / Execution plan: repair IP from the terminal (Docker)')
    describe_deployment(plan, dep)
    skipped_note(plan, found)
    facts = {
        k: found[k] for k in ('domain', 'domains', 'port', 'gateway', 'network', 'helper', 'config')
    }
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
        plan.note('install', f'固定 root 修复器 / fixed root helper {found["helper"]}')
    if not consent.accept(plan, args.yes):
        return False
    common.require(consent.approved('docker-repair-run', facts, lambda p: None), 'Not approved')
    docker_job.install_helper(found)
    try:
        result = docker_job.repair(
            dep, found, lambda phase: print('Repair:', phase, flush=True), web=False
        )
    except Exception as exc:
        code = getattr(exc, 'code', None)
        raise common.InstallError(
            'Proxy repair failed and was rolled back (' + str(code or exc) + ')'
        ) from exc
    report.record(
        'done' if not result['refused'] else 'failed',
        'IP 修复 / IP repair',
        ', '.join('https://' + d for d in result['verified'])
        + ''.join(f' · {d}: {code}' for d, code in result['refused']),
    )
    terminal_setup.print_result(result)
    return True


def run_revoke(args):
    require_root('docker revoke-repair')
    dep, _ = docker_host.deployment(args)
    helper = docker_job.helper_for(dep.compose, dep.service)
    caps = docker_host.capabilities(dep.home)
    trust = docker_host.trust_file(dep.home).exists()
    plan = consent.Plan('撤销计划 / Execution plan: revoke proxy repair (Docker)')
    describe_deployment(plan, dep)
    present = helper.parent.exists() or trust or caps['repair']
    if present:
        plan.need(
            'docker-revoke',
            {'helper': str(helper)},
            'remove',
            '恢复 Nginx 站点，删除修复器、代理信任与后台修复授权 / restore the Nginx site; remove the helper, '
            'the proxy trust and the console repair grant',
        )
        if trust:
            plan.note(
                'restart',
                f'{dep.service}: 重启一次以移除代理信任 / restarted once without proxy trust',
            )
    else:
        plan.note('detected', '没有已安装的修复 / no repair is installed')
    if not consent.accept(plan, args.yes):
        return False
    if present:
        common.require(
            consent.approved('docker-revoke', {'helper': str(helper)}, lambda p: None),
            'Not approved',
        )
        with common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS):
            if docker_job.revoke(dep) and dep.registration() == 'extension':
                docker_job.restart(dep)
                docker_install.check_http(dep.cmd, dep.service, True)
        if provision_updater.docker_agent_state(dep) != 'absent':
            provision_updater.provision_docker_agent(dep)
    report.record('done', '后台一键 IP 修复已撤销 / proxy repair revoked')
    return True


def remove_components(dep):
    """For uninstall, after the agent was stopped and the extension unregistered:
    revoke repair and clear the capabilities. Returns a list of (status, label, detail)."""
    results = []
    try:
        docker_job.revoke(dep)
        results.append(('done', '代理修复已撤销 / proxy repair revoked', ''))
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        results.append(('failed', '代理修复 / proxy repair', 'not fully revoked: ' + str(exc)))
    try:
        if docker_host.capabilities_file(dep.home).exists():
            docker_host.save_capabilities(dep.home, {'update': None, 'repair': None})
    except (common.InstallError, OSError, ValueError) as exc:
        results.append(('failed', '宿主代理能力 / host agent capabilities', str(exc)))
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


def print_status(dep):
    s = component_status(dep)
    labels = {
        'extension': 'CAPTCHA Plus 已加载 / loaded',
        'base': '警告：容器在没有 CAPTCHA Plus 的情况下运行，登录仅受宿主密码保护 / WARNING: running WITHOUT CAPTCHA Plus; sign-in is password-only',
        'missing': '容器不存在 / no container',
        'partial': '警告：容器只有部分 CAPTCHA Plus 挂载 / WARNING: the container has only some CAPTCHA Plus mounts',
        'unknown': '无法确认 / unknown',
    }
    print('Registration / 注册状态:', labels.get(s['registration'], s['registration']))
    print('Compose file / Compose 文件:', s['compose'], '·', dep.compose)
    if s['registration'] in ('base', 'partial') or s['compose'] != 'registered':
        print(
            '  Re-register / 重新注册: install.sh docker upgrade --compose-file '
            + str(dep.compose)
            + ' --service '
            + dep.service
        )
    print('Online update / 在线更新:', 'enabled' if s['update'] else 'disabled')
    print('Console repair grant / 后台修复授权:', s['repair'])
    print('Proxy trust / 代理信任:', 'configured' if s['trust'] else 'not configured')
    print('Repair helper / 修复器:', s['helper'])
    print('Host agent (persistence guard) / 宿主代理（持久化保护）:', s['agent'])
    guard = (
        docker_host.read_private(docker_host.agent_dir(dep.home) / 'state.json')
        if docker_host.agent_dir(dep.home).is_dir()
        else None
    )
    last = (json.loads(guard).get('guard') if guard else None) or {}
    if last:
        print(
            'Last guard action / 最近一次保护动作:',
            last.get('action'),
            last.get('reason', ''),
            last.get('at', ''),
        )
    return s
