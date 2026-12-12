"""The fixed sudo rule that lets the deployment user run the root helper."""

import json
import os
import pwd
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import proxy_config
from manager import common

from . import admin_prompt, root_helper

V1_ACTIONS = ('check', 'apply', 'rollback', 'commit')
MARK = '# Managed by Electerm Web CAPTCHA Plus fixed proxy repair'


def rule(user, helper, actions=root_helper.ACTIONS):
    common.require(
        re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', user)
        and re.fullmatch(r'/usr/local/lib/captcha-plus-proxy/[a-f0-9]{16}/helper', str(helper)),
        'Invalid repair authorization',
    )
    return (
        MARK
        + '\n'
        + user
        + ' ALL=(root) NOPASSWD: '
        + ', '.join(str(helper) + ' ' + a for a in actions)
        + '\n'
    )


def install_authorization(helper, private, user, web):
    """Create the helper directory, code and plan; with web, also the sudo rule.

    Only creates a directory that did not exist, and removes it again if a
    step fails. Nothing in Nginx has changed at this point.
    """
    common.require(
        not helper.parent.exists() and not helper.parent.is_symlink(),
        'An earlier web repair helper exists without its plan; remove it with "install.sh source revoke-repair" first',
    )
    common.require(
        not root_helper.policy_for(helper).exists()
        and not root_helper.policy_for(helper).is_symlink(),
        'Existing repair sudoers rule requires review',
    )
    proxy_config.root_owned(root_helper.ROOT.parent)
    if root_helper.ROOT.exists() or root_helper.ROOT.is_symlink():
        common.require(not root_helper.ROOT.is_symlink(), 'Invalid helper directory')
        proxy_config.root_owned(root_helper.ROOT)
    else:
        common.run(
            'sudo', 'install', '-d', '-o', 'root', '-g', 'root', '-m', '0755', root_helper.ROOT
        )
    common.run('sudo', 'install', '-d', '-o', 'root', '-g', 'root', '-m', '0755', helper.parent)
    try:
        proxy_config.root_owned(helper.parent)
        with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
            plan = Path(work) / 'plan.json'
            plan.write_text(json.dumps(private))
            plan.chmod(0o600)
            for name, src, mode in root_helper.HELPER_FILES:
                common.run(
                    'sudo',
                    'install',
                    '-o',
                    'root',
                    '-g',
                    'root',
                    '-m',
                    mode,
                    common.ROOT / src,
                    helper.parent / name,
                )
            common.run(
                'sudo',
                'install',
                '-o',
                'root',
                '-g',
                'root',
                '-m',
                '0600',
                plan,
                helper.parent / 'plan.json',
            )
        if web:
            install_rule(helper, user)
            root_helper.fixed_sudo(helper, 'check')
        else:
            root_helper.helper_call(helper, 'check', admin=True)
    except BaseException:
        remove_authorization(helper)
        print('Repair authorization incomplete; retry from the host terminal.')
        raise


def remove_authorization(helper):
    """Undo install_authorization: the rule and the directory it created."""
    subprocess.run(['sudo', 'rm', '-f', '--', str(root_helper.policy_for(helper))], check=False)
    subprocess.run(['sudo', 'rm', '-rf', '--', str(helper.parent)], check=False)


def existing_rule(helper, user):
    """True if an installer-written rule (either protocol) exists; refuse anything else."""
    policy = root_helper.policy_for(helper)
    if not policy.exists() and not policy.is_symlink():
        return False
    common.require(not policy.is_symlink(), 'Existing custom repair policy preserved')
    proxy_config.root_owned(policy)
    common.require(
        common.run('sudo', 'cat', policy, capture=True)
        in (rule(user, helper), rule(user, helper, V1_ACTIONS)),
        'Existing custom repair policy preserved',
    )
    return True


def install_rule(helper, user):
    policy = root_helper.policy_for(helper)
    existing_rule(helper, user)
    visudo = shutil.which('visudo') or '/usr/sbin/visudo'
    with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
        candidate = Path(work) / policy.name
        candidate.write_text(rule(user, helper))
        candidate.chmod(0o440)
        common.run('sudo', visudo, '-cf', candidate)
        # sudo ignores sudoers.d names containing '.', so the staged copy is inert.
        staged = policy.parent / ('.' + policy.name + '.new')
        common.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0440', candidate, staged)
        common.run('sudo', 'mv', '-f', '-T', '--', staged, policy)
    common.run('sudo', visudo, '-c')


def reauthorize(helper, plan, explicit, web=True):
    """Terminal-only, consented upgrade of an earlier helper, or a grant for an existing one.

    Upgrades replace protocol 1 files (v0.6.6, v0.6.7) and keep any sudo rule
    current; web additionally grants the passwordless rule. Returns True when
    repair is usable afterwards.
    """
    upgrade = root_helper.helper_state(helper) not in root_helper.USABLE
    terminal = admin_prompt.open_terminal()
    if terminal is None:
        print(
            'Web proxy repair: re-authorization required; run "install.sh source authorize-repair --domain '
            + plan['domain']
            + '" in the host terminal once.'
        )
        if explicit:
            raise common.InstallError('Host terminal required for repair re-authorization')
        return False
    reader, writer = terminal
    user = pwd.getpwuid(os.getuid()).pw_name
    rule_wanted = web or existing_rule(helper, user)
    with reader, writer:
        if upgrade:
            text = (
                '\n后台一键 IP 修复：特权修复器升级 / Web IP repair: privileged helper upgrade\n'
                f'  域名 / Domain:   {plan["domain"]}\n'
                '  新版在 Nginx 解析前校验每个配置文件及其目录归 root 所有，并增加只读状态查询与中断恢复。\n'
                '  The new helper checks that every Nginx file and directory is root-owned before Nginx parses it,\n'
                '  and adds a read-only status operation used to recover interrupted repairs.\n'
                + admin_prompt.grant_lines(rule_wanted)
                + '升级？ / Upgrade? (y/N) [N]: '
            )
        else:
            text = (
                '\n后台一键 IP 修复 / Web IP repair\n'
                f'  域名 / Domain:   {plan["domain"]}  (已安装的修复器 / existing helper)\n'
                + admin_prompt.grant_lines(True)
                + '授权？ / Authorize? (y/N) [N]: '
            )
        if not admin_prompt.ask(reader, writer, text):
            if explicit:
                raise common.InstallError('Repair re-authorization declined')
            print(
                'Web proxy repair: not re-authorized; web repair stays unavailable until authorize-repair is run.'
            )
            return False
    if upgrade:
        root_helper.install_helper_files(helper)
    if rule_wanted:
        install_rule(helper, user)
        root_helper.helper_status(helper)
        root_helper.fixed_sudo(helper, 'check')
    else:
        root_helper.helper_call(helper, 'check', admin=True)
    print(
        'Web proxy repair: helper upgraded and re-authorized / 网页修复器已升级并重新授权'
        if upgrade
        else 'Web proxy repair: authorized / 后台一键 IP 修复已授权'
    )
    return True
