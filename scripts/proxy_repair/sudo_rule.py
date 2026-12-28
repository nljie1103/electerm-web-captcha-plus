"""The fixed sudo rule that lets the deployment user run the root helper."""

import json
import os
import pwd
import re
import shutil
import tempfile
from pathlib import Path

import proxy_config
from manager import common, lang, messages

from . import root_helper

# What earlier releases granted: protocol 1, and protocol 2 before v0.14.1.
EARLIER_ACTIONS = (
    ('check', 'apply', 'rollback', 'commit'),
    ('check', 'status', 'apply', 'rollback', 'commit'),
)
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


def _plan_file(folder, private):
    """The repair plan as a file to install from. It holds the token between
    Nginx and this deployment, so nobody else may read it, from the first byte."""
    path = Path(folder) / 'plan.json'
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf8') as out:
        json.dump(private, out)
    return path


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
        common.root_entry(root_helper.policy_for(helper)) is None,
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
            plan = _plan_file(work, private)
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
        messages.say('Repair authorization incomplete; retry from the host terminal.')
        raise


def remove_authorization(helper):
    """Undo install_authorization: the rule and the directory it created."""
    common.succeeds('sudo', 'rm', '-f', '--', root_helper.policy_for(helper))
    common.succeeds('sudo', 'rm', '-rf', '--', helper.parent)


def existing_rule(helper, user):
    """True if a rule this installer or an earlier one wrote exists; refuse anything else."""
    policy = root_helper.policy_for(helper)
    entry = common.root_entry(policy)
    if entry is None:
        return False
    common.require(entry.kind != 'l', 'Existing custom repair policy preserved')
    if entry.hidden:
        proxy_config.root_owned(policy.parent)
        common.require(
            entry.uid == 0 and not entry.mode & 0o022, 'Existing custom repair policy preserved'
        )
    else:
        proxy_config.root_owned(policy)
    common.require(
        common.run('sudo', 'cat', policy, capture=True)
        in (rule(user, helper), *(rule(user, helper, a) for a in EARLIER_ACTIONS)),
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


def reauthorize(helper, plan, upgrade, rule):
    """Approved upgrade of earlier helper files and/or grant of the passwordless rule.

    Upgrades replace the files of an earlier release with this release's,
    keeping the same fixed operations; rule (web repair, or an existing rule)
    keeps the passwordless rule current. Returns True when repair is usable.
    """
    user = pwd.getpwuid(os.getuid()).pw_name
    if upgrade:
        root_helper.install_helper_files(helper)
    if rule:
        install_rule(helper, user)
        root_helper.helper_status(helper)
        root_helper.fixed_sudo(helper, 'check')
    else:
        root_helper.helper_call(helper, 'check', admin=True)
    print(
        lang.t('Nginx 修复器已更新', 'Web proxy repair: helper upgraded')
        if upgrade
        else lang.t('网页一键修复已授权', 'Web proxy repair: authorized')
    )
    return True


def update_plan(helper, private):
    """Replace an existing helper's private plan with the administrator's sudo.

    Used when the HTTPS sites in front of a repaired deployment change. The
    file is staged root-only next to the plan and renamed over it, so the
    helper reads either the old plan or the new one, never a mix.
    """
    proxy_config.root_owned(helper.parent)
    common.require(not helper.parent.is_symlink(), 'Invalid helper directory')
    staged = helper.parent / '.plan.json.new'
    with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-plan-') as work:
        plan = _plan_file(work, private)
        common.run('sudo', 'install', '-o', 'root', '-g', 'root', '-m', '0600', plan, staged)
    common.run('sudo', 'mv', '-f', '-T', '--', staged, helper.parent / 'plan.json')
