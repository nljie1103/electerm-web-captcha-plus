"""The installed root helper: its files, digests, state and calls."""

import hashlib
import json
import re
import subprocess
from pathlib import Path

import job_errors
import proxy_config
from manager import common

ROOT = Path('/usr/local/lib/captcha-plus-proxy')
# Passwordless operations of the deployment user. revoke is deliberately
# absent: only the administrator's own sudo can remove the repair.
ACTIONS = ('check', 'status', 'inspect', 'apply', 'rollback', 'commit')


# Installed in this order, so a partial upgrade never pairs a protocol 2
# helper with a protocol 1 module (the helper refuses that combination).
HELPER_FILES = (
    ('proxy_config.py', 'scripts/proxy_config.py', '0644'),
    ('helper', 'scripts/proxy-root.py', '0755'),
)
# SHA-256 -> protocol of every helper file a release installed. Files of the
# current PROTOCOL keep working; older ones are replaced only with the
# administrator's consent in the terminal; anything unlisted needs a person.
# tools/check-release.py requires every released file to be listed here.
RELEASED_HELPERS = {
    'helper': {
        'a501961b9a4494b34c2ade13766aa623c5a554028716c8cac76c0d1247119950': 1,  # v0.6.6, v0.6.7
        '8f296bdb229b2bec8d9148a63764db90163d4020008906cf4070033fba46e212': 2,  # v0.7.0-v0.7.9
        '706bc634aade2e278a4e9aef4c3ab9212db6f60eeab23d5d218a9b622ab4c4bb': 2,  # v0.8.0
        'befa6ffdb649b47a84c37468de9dbb1db1f10f1bc12e542e8e1d9249c8742ef8': 2,  # v0.8.1-v0.9.1
        'd8c964bdc420b67a55571dd3b6b89f5d71a82f69164c9ca4e6d03823573c4ca8': 2,  # v0.10.0
        '5c1f8e5094b8877d332693c0ab274d95ef34f0d599e65660bb2eb742f4d741fa': 2,  # v0.11.0-v0.14.0
    },
    'proxy_config.py': {
        'bf7a1eb30bc8fa40b1332ed9c1864538a2da66c50601c5ac32c4e68c90cc594e': 1,  # v0.6.6, v0.6.7
        '34d53a16f7c13a8d0256e420bb3ce95e265265978e5ca02fd8d4a6e917458cf3': 2,  # v0.7.0-v0.7.9
        '9fcaae00ee371dbc0e3408ccb0eddabd1fd96a492b86fc651c5cba348fc1e9af': 2,  # v0.8.0
        '84675c780ececdf51471e62fc7190202b85ad0b950591c31b6364551906be8c8': 2,  # v0.8.1-v0.9.1
        '441507540d46bdfb6b685041bb3f3a29268ca4369c4036d302e7645a64ac8f68': 2,  # v0.10.0-v0.14.0
    },
}
USABLE = ('current', 'compatible')


HELPER_CODE = re.compile(r'Proxy helper failed: ([a-z-]+)\s*\Z')


class HelperFailed(common.InstallError):
    """The root helper refused or failed, with its fixed code."""


def sha256(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def policy_for(helper):
    return Path('/etc/sudoers.d') / ('zz-captcha-plus-proxy-' + helper.parent.name)


def helper_state(helper):
    """State of the installed helper files.

    'current': this release's files. 'compatible': released files of the
    same protocol, usable as they are. 'upgradable': released files of an
    older protocol (needs one terminal re-authorization). 'unknown': files
    no release installed, or missing (needs a person).
    """
    protocols = []
    for name, src, _ in HELPER_FILES:
        try:
            installed, bundled = (
                sha256((helper.parent / name).read_bytes()),
                sha256((common.ROOT / src).read_bytes()),
            )
        except OSError:
            return 'unknown'
        protocols.append(
            'bundled' if installed == bundled else RELEASED_HELPERS[name].get(installed)
        )
    if all(v == 'bundled' for v in protocols):
        return 'current'
    if None in protocols:
        return 'unknown'
    if all(v in ('bundled', proxy_config.PROTOCOL) for v in protocols):
        return 'compatible'
    return 'upgradable'


def helper_condition(helper):
    """The installed helper as the console and the terminal name it.

    'current'; 'outdated' (an earlier release's files of this protocol: they
    still work, without later fixes); 'incompatible' (an older protocol);
    'modified' (files no release installed, or damaged); 'missing'.
    """
    if not helper.parent.is_dir() or not all(
        (helper.parent / n).exists() for n, *_ in HELPER_FILES
    ):
        return 'missing'
    return {'current': 'current', 'compatible': 'outdated', 'upgradable': 'incompatible'}.get(
        helper_state(helper), 'modified'
    )


def identity(host, unit):
    return hashlib.sha256((str(host) + '\0' + unit).encode()).hexdigest()[:16]


def helper_for(host, unit):
    return ROOT / identity(host, unit) / 'helper'


def helper_call(helper, action, admin=False):
    """Run one fixed helper operation; return its output or raise HelperFailed(code).

    The deployment user's calls use a fresh, noninteractive sudo (no cached
    password, no tty, no environment or arbitrary arguments). admin=True is
    the administrator's own sudo, used only for revoke.
    """
    common.require(action in (ACTIONS + ('revoke',) if admin else ACTIONS), 'Invalid repair action')
    proxy_config.root_owned(helper)
    common.require(helper.resolve() == helper, 'Invalid helper path')
    command = (
        ['/usr/bin/sudo', '--', str(helper), action]
        if admin
        else ['/usr/bin/sudo', '-k', '-n', '--', str(helper), action]
    )
    result = subprocess.run(
        common.root_command(command),
        stdin=None if admin else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if result.returncode:
        match = HELPER_CODE.search(result.stderr)
        # No helper message means sudo itself refused: the grant is missing.
        code = (
            (match.group(1) if match.group(1) in job_errors.CODES else 'helper-failed')
            if match
            else 'repair-not-authorized'
        )
        raise HelperFailed('Web repair helper: ' + code, code)
    return result.stdout


def fixed_sudo(helper, action, admin=False):
    return helper_call(helper, action, admin=admin)


def helper_status(helper, admin=False):
    status = json.loads(helper_call(helper, 'status', admin=admin))
    common.require(
        set(status) == {'protocol', 'pending'}
        and status['protocol'] == 2
        and isinstance(status['pending'], bool),
        'Unexpected helper status',
    )
    return status


def helper_report(helper, admin=False):
    """What the helper finds (proxy-root.py inspect): {'pending', 'sites'}, or
    None from that of an earlier release, which has no such operation."""
    try:
        report = json.loads(helper_call(helper, 'inspect', admin=admin))
        return {
            'pending': report['pending'],
            'sites': [s for s in report['sites'] if isinstance(s['domain'], str)],
        }
    except HelperFailed as exc:
        if (
            exc.code in ('repair-not-authorized', 'invalid-request', 'helper-failed')
            and helper_state(helper) != 'current'
        ):
            return None
        raise


def helper_inspect(helper, admin=False):
    """What the helper reports about each domain of its plan; an empty list where
    it cannot, and the callers use what the earlier releases assumed."""
    return helper_finds(helper, admin)['sites'] or []


def helper_finds(helper, admin=False):
    """helper_report(), and from the helper of an earlier release what it can say:
    whether something is pending; 'sites' is None then."""
    report = helper_report(helper, admin)
    return report or {'pending': helper_status(helper, admin)['pending'], 'sites': None}


def nothing_pending(helper, admin=False):
    """helper_finds() before a repair. What an earlier one left pending is not this
    one's to undo, and what the helper finds then is not the state of before."""
    found = helper_finds(helper, admin)
    if found['pending'] is not False:
        raise HelperFailed('Web repair helper: repair-pending', 'repair-pending')
    return found


def install_helper_files(helper):
    """Replace the helper code atomically, file by file; plan and backups are kept."""
    for name, src, mode in HELPER_FILES:
        staged = helper.parent / ('.' + name + '.new')
        common.run(
            'sudo', 'install', '-o', 'root', '-g', 'root', '-m', mode, common.ROOT / src, staged
        )
        common.run('sudo', 'mv', '-f', '-T', '--', staged, helper.parent / name)
    common.require(helper_state(helper) == 'current', 'Helper upgrade did not complete')
