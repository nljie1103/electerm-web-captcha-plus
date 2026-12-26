"""The saved repair plan and the host settings it is checked against."""

import json
import os
import pwd
import stat
from pathlib import Path
from urllib.parse import urlsplit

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


def origin_hostname(env):
    """Hostname of a canonical https:// PUBLIC_ORIGIN (any port), else None."""
    origin = env.get('PUBLIC_ORIGIN') or ''
    parts = urlsplit(origin)
    host = (parts.hostname or '').lower()
    port = f':{parts.port}' if parts.port not in (None, 443) else ''
    if origin == f'https://{host}{port}' and proxy_config.DOMAIN_RE.fullmatch(host):
        return host
    return None


def verify_domain(domain, env):
    common.require(
        isinstance(domain, str) and proxy_config.DOMAIN_RE.fullmatch(domain),
        'Specify the public HTTPS hostname',
    )
    common.require(
        not env.get('PUBLIC_ORIGIN') or origin_hostname(env) == domain,
        'Hostname differs from PUBLIC_ORIGIN',
    )


def domains(plan):
    """Every hostname a repair plan covers; plans before v0.11.0 name one."""
    return list(plan.get('domains') or [plan['domain']])


def recommend_one_domain(plan, names):
    """With several login domains, say what they cost. All keep working."""
    if len(names or ()) > 1:
        plan.note(
            'caution',
            f'本服务有 {len(names)} 个登录域名，均可继续使用；建议每个部署只使用一个 HTTPS 登录域名（在 PUBLIC_ORIGIN 中设置）。'
            '启用商业验证码时，每个域名都必须在所有已启用平台的后台获得授权 / '
            f'this service has {len(names)} login domains and all keep working; one HTTPS login domain per deployment '
            '(set as PUBLIC_ORIGIN) is recommended. With commercial CAPTCHAs, every enabled vendor must allow each of them',
        )


def name_site_files(plan, pairs):
    """Every Nginx file a repair changes, with the domain it serves."""
    if pairs:
        plan.note(
            'detected',
            'Nginx 站点文件（修复时修改） / Nginx site files (changed by a repair): '
            + ', '.join(f'{domain} → {file}' for domain, file in pairs),
        )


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
