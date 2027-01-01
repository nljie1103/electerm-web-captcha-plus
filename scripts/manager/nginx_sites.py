"""What Nginx does in front of a deployment, as far as this user may see it.

Asked by the menu, the status and the health check, so nothing here prompts
for a password, changes anything or needs more rights than the user has.
Files that are readable to everyone are read; files that are not are read
only where sudo needs no password. What is left unknown is said to be
unknown: 'absent' means that no Nginx was found anywhere it is installed,
never that it could not be looked at.
"""

import contextlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import common

READ_ERRORS = (common.InstallError, OSError, ValueError, KeyError, subprocess.SubprocessError)
TIMEOUT = 10
# An ordinary user's PATH often has no sbin (Debian); the panels build their own.
PLACES = (
    '/usr/sbin/nginx',
    '/usr/local/sbin/nginx',
    '/usr/bin/nginx',
    '/www/server/nginx/sbin/nginx',
    '/usr/local/nginx/sbin/nginx',
    '/usr/local/openresty/nginx/sbin/nginx',
    '/opt/nginx/sbin/nginx',
)
UNIT = 'nginx.service'


def command(*args, sudo=False):
    prefix = ['sudo', '-n', '--'] if sudo and os.geteuid() != 0 else []
    return subprocess.run([*prefix, *args], capture_output=True, text=True, timeout=TIMEOUT)


def binary():
    """(path or None, whether something is there that this user may not run)."""
    closed = False
    for place in dict.fromkeys([shutil.which('nginx'), *PLACES]):
        if not place:
            continue
        try:
            if not Path(place).is_file():
                continue
        except PermissionError:
            closed = True
            continue
        if os.access(place, os.X_OK):
            return place, False
        closed = True
    return None, closed


def masters(proc=Path('/proc')):
    """Process IDs of root's Nginx masters; every user may see those."""
    import proxy_config

    out = []
    for entry in proc.iterdir():
        if entry.name.isdecimal():
            found = proxy_config.process(int(entry.name), proc)
            if found and found['root'] and found['title'].startswith(proxy_config.MASTER_TITLE):
                out.append(int(entry.name))
    return sorted(out)


def unit_known():
    try:
        shown = command('systemctl', 'show', UNIT, '-p', 'LoadState', '--value')
        return shown.stdout.strip() == 'loaded'
    except READ_ERRORS:
        return False


def presence():
    """{'state', 'binary', 'version'}. state is 'running', 'stopped' (installed,
    no master), 'inaccessible' (something is there; this user cannot tell
    more) or 'absent'."""
    path, closed = binary()
    try:
        running = bool(masters())
    except OSError:
        running = False
    version = None
    if path:
        try:
            result = command(path, '-v')
            lines = [x for x in (result.stderr + result.stdout).splitlines() if 'version' in x]
            version = lines[0].split('version:', 1)[-1].strip() if lines else None
        except READ_ERRORS:
            version = None
    state = (
        'running'
        if running
        else 'stopped'
        if path
        else 'inaccessible'
        if closed or unit_known()
        else 'absent'
    )
    return {'state': state, 'binary': path, 'version': version}


def _dump():
    """{file: text} from the running Nginx itself, as root or without a password."""
    from proxy_repair import nginx_route

    pid, _ = nginx_route.nginx_master(ask=False)
    found = nginx_route.proxy_config.process(pid)
    options = nginx_route.proxy_config.master_options(found['title'], '/', '/')[2] if found else []
    result = command('readlink', '-e', '--', f'/proc/{pid}/exe', sudo=True)
    path = result.stdout.strip()
    common.require(result.returncode == 0 and path.startswith('/'), 'cannot identify Nginx')
    result = command(path, *options, '-T', sudo=True)
    common.require(result.returncode == 0, 'cannot identify Nginx')
    return nginx_route.proxy_config.split_dump(result.stdout)


def _files():
    """The same from the configuration files, when this user may read all of
    them: found as Nginx finds them, and only those root alone can change."""
    import proxy_config

    path, _ = binary()
    running = masters()
    common.require(path and len(running) == 1, 'cannot identify Nginx')
    built = command(path, '-V')
    prefix, conf = proxy_config.nginx_paths(built.stderr + built.stdout)
    prefix, conf, _ = proxy_config.master_options(
        proxy_config.process(running[0])['title'], prefix, conf
    )
    found = proxy_config.include_closure(conf, prefix)
    return {name: data.decode('utf8', 'replace') for name, data in found.items()}


def configuration():
    """{file: text} of the running configuration, or None when this user cannot read it."""
    for read in (_dump, _files):
        try:
            return read()
        except (ImportError, *READ_ERRORS):
            continue
    return None


def plain_files():
    """configuration() from the files alone, or None: for the host's task
    service, which looks again and again and must never try sudo."""
    try:
        return _files()
    except (ImportError, *READ_ERRORS):
        return None


AUTHORITY = re.compile(r'(?:https?://)?(\[[0-9A-Fa-f:.]+\]|[^\s/:\[\]]+):(\d{1,5})(?:/.*)?\Z')


def _targets(http, reaches):
    """(every proxy_pass value that reaches the deployment and nothing else, as
    proxy_config.backends finds them for 127.0.0.1, but for any address; the
    upstreams that spread visitors over it and others)."""
    import proxy_config

    def authorities(node):
        for child in node['children'] or []:
            words = child['args']
            if words[0] in ('proxy_pass', 'server') and child['children'] is None and words[1:]:
                yield words[1]
            yield from authorities(child)

    def mine(value):
        found = AUTHORITY.match(value)
        return bool(found) and reaches(found[1].strip('[]'), int(found[2]))

    hosts, shared = set(), set()
    for value in authorities(http):
        if mine(value):
            hosts.add(value.split('://')[-1].split('/')[0])
    for block in http['children']:
        if block['args'][0] == 'upstream' and len(block['args']) == 2 and block['children']:
            servers = proxy_config.directives(block, 'server')
            reached = [len(d['args']) > 1 and mine(d['args'][1]) for d in servers]
            if any(reached):
                (hosts if all(reached) else shared).add(block['args'][1])
    exact = {'http://' + host + end for host in hosts for end in ('', '/')}
    return exact, {'http://' + name for name in shared}


def sites(reaches, read=None):
    """{'names': HTTPS hostnames whose location / proxies to the deployment,
    'files': the files their server blocks are in, 'others': sites that do so
    in a way the repair does not handle}, or None
    when the configuration cannot be read. reaches(host, port): whether that
    is an address of this deployment (overview.reaches). read: how to read it,
    configuration unless given."""
    try:
        import proxy_config
        from proxy_repair import near_misses

        files = (read or configuration)()
        if files is None:
            return None
        http = proxy_config.resolve(files)
        targets, shared = _targets(http, reaches)
        found = {
            (name.lower(), server['file'])
            for servers in proxy_config.tls_sockets(http).values()
            for server, _ in servers
            if proxy_config.proxied_locations(server, targets)
            for d in proxy_config.directives(server, 'server_name')
            for name in d['args'][1:]
            if proxy_config.DOMAIN_RE.fullmatch(name.lower())
        }
        names = {name for name, _ in found}
        return {
            'names': sorted(names),
            'files': sorted({str(file) for _, file in found}),
            'others': near_misses.find_among(files, targets, names, shared),
        }
    except (ImportError, *READ_ERRORS):
        return None


def environment(target):
    """The service's own settings: a source host's .env, a container's environment."""
    if target.kind == 'source':
        from proxy_repair import env_file

        return env_file.parse_env((target.path / '.env').read_text())
    from . import docker_host

    return docker_host.container_env(target.container())


def in_question(target, names):
    """Those of names people can sign in under: PUBLIC_ORIGIN keeps sign-in to
    its own hostname, so another site that leads here is not one of them."""
    from proxy_repair import repair_plan

    try:
        origin = repair_plan.origin_hostname(environment(target))
    except (AttributeError, TypeError, *READ_ERRORS):
        origin = None
    return [n for n in names if n == origin] if origin else list(names)


def recorded(target):
    """Hostnames this deployment's own files name, for a user who cannot read
    the Nginx configuration: its PUBLIC_ORIGIN, the authorized repair and the
    last verification. What was true then, not what Nginx does now."""
    names = []
    try:
        from proxy_repair import diagnosis, repair_plan, verification

        names.append(repair_plan.origin_hostname(environment(target)))
        if target.kind == 'source':
            with contextlib.suppress(*READ_ERRORS):
                names += repair_plan.domains(repair_plan.read_plan(target.settings_dir()))
        directory = diagnosis.record_dir(target)
        record = verification.load(directory) if directory else None
        names += [d for d in (record or {}).get('verified') or () if isinstance(d, str)]
    except (ImportError, AttributeError, TypeError, *READ_ERRORS):
        pass
    return list(dict.fromkeys(n for n in names if n))
