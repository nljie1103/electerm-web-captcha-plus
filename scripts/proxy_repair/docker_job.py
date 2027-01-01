"""Proxy repair for a Docker Compose deployment.

The Nginx site that proxies the domain to the container's loopback port gets
the private proof include (through the same fixed root helper as source
hosts); the container gets the matching proxy trust (host/proxy-trust.env,
mounted read-only and loaded by the generated config.js) and is restarted;
then the real HTTPS route must prove the client address end to end. Any
failure rolls everything back.

Every connection through Docker's published port comes from the container
network's gateway, so that exact address is the trusted proxy, and only
together with the private proof: never a subnet, never forwarding headers
alone.
"""

import contextlib
import json
import secrets
from pathlib import Path

import proxy_config
from job_errors import JobError, failing_as
from manager import common, docker_host, docker_install

from . import nginx_route, repair_plan, root_helper, sudo_rule, verification

JOURNAL = 'repair-journal.json'


def helper_for(compose, service):
    return root_helper.ROOT / root_helper.identity(compose, 'docker:' + service) / 'helper'


def helper_plan(helper):
    path = helper.parent / 'plan.json'
    proxy_config.root_owned(path)
    common.require(
        not path.is_symlink() and (path.stat().st_mode & 0o077) == 0, 'Private plan required'
    )
    plan = json.loads(path.read_text())
    keys = {'domain', 'port', 'nginx', 'config', 'token', 'identity'}
    common.require(
        set(plan) in (keys, keys | {'sites'})
        and proxy_config.TOKEN_RE.fullmatch(plan['token'])
        and plan['identity'] == helper.parent.name,
        'Invalid repair plan',
    )
    return plan


def plan_domains(plan):
    """Every hostname a helper plan protects; plans before v0.11.0 name one."""
    return list(
        dict.fromkeys(s[0] for s in plan.get('sites') or [[plan['domain'], plan['config']]])
    )


def base_trust_free(dep):
    """The Compose file itself must not set the proxy trust (it would win)."""
    config = json.loads(common.run(*dep.cmd, 'config', '--format', 'json', capture=True))
    environment = (config.get('services', {}).get(dep.service) or {}).get('environment') or {}
    common.require(
        not any(k in environment for k in docker_host.TRUST_KEYS),
        'The Compose file sets '
        + '/'.join(docker_host.TRUST_KEYS)
        + '; remove them to let repair manage proxy trust',
    )


def live_facts(dep, registered=True):
    """(env, port, network, gateway) of the running container; registered=False
    before an installation, for a plan (the container is recreated afterwards)."""
    info = dep.container_info()
    with failing_as('extension-missing'):
        common.require(
            not registered or docker_host.registration(info, dep.home) == 'extension',
            'The container runs without CAPTCHA Plus; run "install.sh docker upgrade" first',
        )
    env = docker_host.container_env(info)
    port = docker_host.published_port(info, int(env.get('PORT') or 5577))
    network, address = docker_host.gateway(info, lambda: dep.exec('cat', '/proc/net/route'))
    return env, port, network, address


def restart(dep):
    """Restart the container so CAPTCHA Plus reads the proxy trust again."""
    common.run(*dep.cmd, 'restart', '--timeout', '20', dep.service)


def journal_path(home):
    return docker_host.agent_dir(home) / JOURNAL


def journal_exists(home):
    return journal_path(home).exists() or journal_path(home).is_symlink()


def set_trust(dep, text):
    trust = docker_host.trust_file(dep.home)
    if text is None:
        trust.unlink(missing_ok=True)
    else:
        gid = docker_host.host_dir(dep.home).stat().st_gid
        docker_host.write_host_file(dep.home, trust.name, text, gid)


def repair(dep, target, progress, web):
    """Apply and prove the repair described by target (a grant or terminal facts).

    target: {'domain', 'port', 'gateway', 'network', 'helper'}. web=True runs
    unattended for the console (the grant was checked by the caller).
    Returns nginx_route.verify_domains's result.
    """
    helper = Path(target['helper'])
    with failing_as('repair-plan-invalid'):
        plan = helper_plan(helper)
        common.require(
            plan['domain'] == target['domain'] and plan['port'] == target['port'], 'Plan mismatch'
        )
        domains = plan_domains(plan)
    if root_helper.helper_state(helper) not in root_helper.USABLE:
        raise JobError('helper-upgrade-required')
    with contextlib.ExitStack() as stack:
        with failing_as('installer-busy'):
            stack.enter_context(
                common.operation_lock(dep.home / 'install.lock', common.GUARD_WAIT_SECONDS)
            )
        with failing_as('host-config-changed'):
            env, port, network, address = live_facts(dep)
            common.require(
                (port, address, network) == (target['port'], target['gateway'], target['network']),
                'Published port or container network changed since authorization',
            )
            for domain in domains:
                repair_plan.verify_domain(domain, env)
            base_trust_free(dep)
        desired = docker_host.trust_env(address, plan['token'])
        trust = docker_host.trust_file(dep.home)
        old = docker_host.read_host_file(trust)
        progress('backup')
        with failing_as('env-update-failed'):
            docker_host.ensure_agent_dir(dep.home)
            docker_host.atomic_private(
                journal_path(dep.home), json.dumps({'trust': old, 'helper': str(helper)})
            )
        applied = changed = False
        try:
            progress('install')
            with failing_as('helper-check-failed'):
                root_helper.helper_call(helper, 'check', admin=True)
                sites = nginx_route.survey_domains(domains, helper, admin=True)
            with failing_as('helper-apply-failed'):
                root_helper.helper_call(helper, 'apply', admin=True)
            applied = True
            # Always restarted: the running process may predate the trust file.
            with failing_as('env-update-failed'):
                changed = True
                set_trust(dep, desired)
            with failing_as('service-restart-failed'):
                restart(dep)
            progress('health')
            with failing_as('health-check-failed'):
                docker_install.check_http(dep.cmd, dep.service, True)
            # Each domain in front of the deployment is proved on its own.
            with failing_as('proxy-proof-failed'):
                result = nginx_route.verify_domains(sites)
            with failing_as('helper-apply-failed'):
                root_helper.helper_call(helper, 'commit', admin=True)
        except BaseException as exc:
            failures = rollback(dep, old, helper, applied, changed)
            verification.failed(
                docker_host.agent_dir(dep.home),
                'console' if web else 'terminal',
                'rollback-incomplete' if failures else getattr(exc, 'code', None) or 'interrupted',
            )
            if failures:
                print('Proxy repair rollback incomplete; inspect host logs and backups', flush=True)
                if isinstance(exc, Exception):
                    raise JobError('rollback-incomplete') from exc
            else:
                journal_path(dep.home).unlink(missing_ok=True)
            raise
        journal_path(dep.home).unlink(missing_ok=True)
        verification.save(
            docker_host.agent_dir(dep.home),
            dict(zip(docker_host.TRUST_KEYS, ('trusted-proxy', address, plan['token']))),
            result,
            'console' if web else 'terminal',
        )
        return result


def rollback(dep, old, helper, applied, changed):
    failures = []

    def attempt(fn):
        try:
            fn()
        except Exception as e:
            failures.append(type(e).__name__)

    if changed:
        attempt(lambda: set_trust(dep, old))
        attempt(lambda: restart(dep))
    if applied:
        attempt(lambda: root_helper.helper_call(helper, 'rollback', admin=True))
    return failures


def recover(dep):
    """Undo a repair the previous agent left half done (journal present)."""
    raw = docker_host.read_private(journal_path(dep.home))
    record = json.loads(raw) if raw else {}
    common.require(set(record) == {'trust', 'helper'}, 'Invalid repair journal')
    helper = Path(record['helper'])
    common.require(helper.parent.parent == root_helper.ROOT, 'Invalid repair journal')
    now = docker_host.read_host_file(docker_host.trust_file(dep.home))
    failures = rollback(dep, record['trust'], helper, helper.exists(), now != record['trust'])
    if failures:
        raise JobError('rollback-incomplete')
    journal_path(dep.home).unlink(missing_ok=True)


def assess(dep, domain, registered=True):
    """Facts a repair or authorization would bind to, read-only.

    Returns {'domain', 'port', 'gateway', 'network', 'helper', 'nginx',
    'config', 'source', 'existing'}; 'existing' is the installed helper's plan
    when one exists for this deployment.
    """
    env, port, network, address = (
        live_facts(dep) if registered else live_facts(dep, registered=False)
    )
    base_trust_free(dep)
    helper = helper_for(dep.compose, dep.service)
    existing = None
    if helper.parent.exists() or helper.parent.is_symlink():
        existing = helper_plan(helper)
        common.require(
            root_helper.helper_state(helper) != 'unknown',
            'Installed repair helper matches no release; administrator review required',
        )
        common.require(
            existing['port'] == port,
            'This deployment is already authorized for another port; revoke it first',
        )
    # All HTTPS sites in front of this deployment, in one plan: a domain is
    # never a deployment of its own. An existing repair keeps its first site.
    found = (
        nginx_route.planned_sites(env, port, domain, helper)
        if existing
        else nginx_route.detect_sites(env, port, domain)
    )
    if existing:
        found['sites'].sort(key=lambda s: s['domain'] != existing['domain'])
    for site in found['sites']:
        repair_plan.verify_domain(site['domain'], env)
    first = found['sites'][0]
    return {
        'domain': first['domain'],
        'domains': [s['domain'] for s in found['sites']],
        'sites': found['sites'],
        'skipped': found['skipped'],
        'ignored': [place for s in found['sites'] for place in s['ignored']],
        'port': port,
        'gateway': address,
        'network': network,
        'helper': str(helper),
        'nginx': str(found['nginx']),
        'config': str(first['config']),
        'source': found['source'],
        'real_ip': first['real_ip'],
        'existing': existing,
    }


def revoke_console(dep):
    """Withdraw the console's single-use grant, whatever is left of it. The
    repaired sites, the helper, the proof and the proxy trust stay. Returns
    the state the grant had."""
    caps = docker_host.capabilities(dep.home)
    state = docker_host.grant_state(caps['repair'])
    if caps['repair']:
        caps['repair'] = None
        docker_host.save_capabilities(dep.home, caps)
    return state


def install_helper(found):
    """The fixed root helper and its private plan for this deployment (idempotent)."""
    helper = Path(found['helper'])
    if found['existing']:
        if root_helper.helper_state(helper) != 'current':
            root_helper.install_helper_files(helper)
        sites = nginx_route.site_pairs(found)
        existing = found['existing']
        if (existing.get('sites') or [[existing['domain'], existing['config']]]) != sites:
            # A domain added or removed: same helper, same proof, new site list.
            sudo_rule.update_plan(
                helper,
                {**existing, 'domain': found['domain'], 'config': found['config'], 'sites': sites},
            )
        root_helper.helper_call(helper, 'check', admin=True)
        return
    private = {
        'domain': found['domain'],
        'port': found['port'],
        'token': secrets.token_hex(32),
        'nginx': found['nginx'],
        'config': found['config'],
        'identity': helper.parent.name,
        'sites': nginx_route.site_pairs(found),
    }
    sudo_rule.install_authorization(helper, private, 'root', False)


def revoke(dep):
    """Undo the repair: restore the Nginx site, remove the helper and the proxy
    trust, and withdraw the console grant. True when the container must be
    restarted (its trust changed)."""
    helper = helper_for(dep.compose, dep.service)
    if helper.parent.exists() or helper.parent.is_symlink():
        common.require(not helper.parent.is_symlink(), 'Invalid helper directory')
        root_helper.helper_call(helper, 'revoke', admin=True)
    caps = (
        docker_host.capabilities(dep.home)
        if docker_host.capabilities_file(dep.home).exists()
        else None
    )
    if caps and caps['repair']:
        caps['repair'] = None
        docker_host.save_capabilities(dep.home, caps)
    trust = docker_host.trust_file(dep.home)
    changed = trust.exists() or trust.is_symlink()
    if changed:
        trust.unlink()
    with contextlib.suppress(FileNotFoundError):
        journal_path(dep.home).unlink()
    agent = docker_host.agent_dir(dep.home)
    if changed or (agent / verification.FILE).exists():
        verification.restored(agent)
    return changed
