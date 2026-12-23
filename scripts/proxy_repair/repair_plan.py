"""The saved repair plan and the host settings it is checked against."""

import json
import os
import pwd
import stat
from pathlib import Path

import provision_updater
import proxy_config
from manager import common

from . import env_file


def live_env(host, unit):
    info = provision_updater.properties(unit)
    common.require(
        info.get('User') == pwd.getpwuid(os.getuid()).pw_name
        and provision_updater.unit_matches_host(info, host),
        'Host service does not match deployment user',
    )
    path = host / '.env'
    common.require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o022,
        'Private user-owned .env required',
    )
    text = path.read_text()
    env = env_file.parse_env(text)
    pid = info.get('MainPID', '')
    common.require(pid.isdecimal() and int(pid) > 0, 'Electerm must be running')
    process = {}
    for part in (Path('/proc') / pid / 'environ').read_bytes().split(b'\0'):
        k, sep, v = part.partition(b'=')
        if sep and k in [
            n.encode() for n in (*proxy_config.KEYS, 'HOST', 'PORT', 'BASE_PATH', 'PUBLIC_ORIGIN')
        ]:
            process[k.decode()] = v.decode()
    common.require(
        not any(k in process for k in proxy_config.KEYS),
        'Service-level IP overrides require manual review',
    )
    effective = {**env, **process}
    common.require(
        effective.get('HOST') == '127.0.0.1' and not (effective.get('BASE_PATH') or '').strip('/'),
        'Loopback root-path source deployment required',
    )
    port = int(effective.get('PORT') or '5577')
    common.require(1 <= port <= 65535, 'Invalid listener port')
    return path, text, effective, port


def verify_domain(domain, env):
    common.require(
        isinstance(domain, str) and proxy_config.DOMAIN_RE.fullmatch(domain),
        'Specify the public HTTPS hostname',
    )
    common.require(
        env.get('PUBLIC_ORIGIN', '') in ('', 'https://' + domain),
        'Hostname differs from PUBLIC_ORIGIN',
    )


def domains(plan):
    """Every hostname a repair plan covers; plans before v0.11.0 name one."""
    return list(plan.get('domains') or [plan['domain']])


def read_plan(settings):
    path = settings / 'proxy-repair.json'
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        common.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == os.getuid()
            and s.st_nlink == 1
            and not s.st_mode & 0o077
            and s.st_size <= 4096,
            'Invalid private repair plan',
        )
        p = json.loads(f.read(4097))
    common.require(
        set(p) in ({'domain', 'port', 'token'}, {'domain', 'port', 'token', 'domains'})
        and proxy_config.DOMAIN_RE.fullmatch(p['domain'])
        and (
            'domains' not in p
            or (
                isinstance(p['domains'], list)
                and 1 <= len(p['domains']) <= 16
                and p['domains'][0] == p['domain']
                and len(set(p['domains'])) == len(p['domains'])
                and all(
                    isinstance(d, str) and proxy_config.DOMAIN_RE.fullmatch(d) for d in p['domains']
                )
            )
        )
        and proxy_config.TOKEN_RE.fullmatch(p['token'])
        and type(p['port']) is int
        and 1 <= p['port'] <= 65535,
        'Invalid private repair plan',
    )
    return p
