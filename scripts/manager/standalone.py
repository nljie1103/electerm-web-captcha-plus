"""A container started with `docker run`, managed like a Compose service.

Docker keeps no file that says how such a container was made, so an
installation keeps one beside its own files:

  /opt/electerm-captcha-plus/<container>/container.json

It is root-only (it holds the container's environment) and stands in for the
Compose file everywhere in the installer, the menus and the host agent. It
is no Compose project: the container keeps its name, image, environment,
volumes, networks, ports, limits and restart policy, and Docker Compose is
not needed. scripts/standalone-container.py answers for the record the few
`docker compose` subcommands the callers use (main() below).

Mounts cannot be added to an existing container, so it is recreated: created
anew through the Engine API from its own `docker inspect` data, plus or minus
the CAPTCHA Plus mounts. The old container is only renamed until the new one
runs, and is put back if it does not. The definition is always taken from
the container that exists, so one the administrator ran again (another image
or port) is adopted as it now is; the record is what remains when a
recreation was interrupted.
"""

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from . import common, host_compat

ROOT = Path('/opt/electerm-captcha-plus')
RECORD = 'container.json'
PROGRAM = Path(__file__).resolve().parents[1] / 'standalone-container.py'
SERVICE = 'electerm-web'
LABEL = 'io.github.nljie1103.electerm-web-captcha-plus.record'
NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{1,120}')
PREVIOUS = '.captcha-plus-previous'
START_SECONDS = 45


# The record and its path ----------------------------------------------------


def is_record(path):
    """A record, wherever it is kept; no Compose file has this name."""
    return Path(path).name == RECORD


def record_path(name):
    common.require(NAME.fullmatch(name or ''), 'Unsupported container name')
    return ROOT / name / RECORD


def project(name):
    """The deployment's identifier where a Compose project name is expected."""
    return 'standalone-' + re.sub(r'[^a-z0-9_-]', '-', name.lower())


def command(path, project_name=None):
    """`docker compose -f FILE [-p PROJECT]`, or its counterpart for a record."""
    if is_record(path):
        return [sys.executable, str(PROGRAM), str(path)]
    return ['docker', 'compose', '-f', str(path)] + (['-p', project_name] if project_name else [])


def exists(path):
    """The deployment's file; a container not registered yet has no record."""
    if not is_record(path):
        return Path(path).is_file()
    return Path(path).is_file() or live(Path(path).parent.name) is not None


def _inspect(kind, name):
    result = subprocess.run(
        ['docker', kind, 'inspect', name], capture_output=True, text=True, timeout=30
    )
    if result.returncode:
        # Docker that does not answer must not read as "no such container".
        common.require('no such' in result.stderr.lower(), 'Docker did not answer')
        return None
    return json.loads(result.stdout)[0]


def live(name):
    """docker inspect of the container with exactly this name, or None."""
    info = _inspect('container', name)
    return info if info and info.get('Name') == '/' + name else None


def in_use(name):
    """live(), or while a recreation is unfinished the container it replaces
    (recover() puts that one back before anything else changes)."""
    info = live(name)
    if ((info or {}).get('State') or {}).get('Running'):
        return info
    return live(name + PREVIOUS) or info


def _saved(path):
    try:
        data = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return None
    common.require(
        isinstance(data, dict) and data.get('version') == 1 and data.get('container'),
        'Invalid container record: ' + str(path),
    )
    return data


def load(path):
    """The record, its definition refreshed from the container when there is one."""
    name = Path(path).parent.name
    data = _saved(path) or {
        'version': 1,
        'container': name,
        'registered': False,
        'queue': False,
        'definition': None,
    }
    info = in_use(name)
    if info:
        data['definition'] = definition(info)
    common.require(data['definition'], 'No container named ' + name)
    return data


def save(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    temp = path.with_name('.' + RECORD + '.new')
    temp.unlink(missing_ok=True)
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def status(path):
    """(registered, queue) as the record has it."""
    data = _saved(path) or {}
    return bool(data.get('registered')), bool(data.get('queue'))


def register(path, registered, queue=False):
    """Record whether the container carries the CAPTCHA Plus mounts; returns
    whether that changed. The container follows with the next recreation."""
    data = load(path)
    before = (data['registered'], data['queue'])
    data['registered'], data['queue'] = registered, bool(queue)
    save(path, data)
    return before != (registered, bool(queue))


# From docker inspect to a definition ------------------------------------------


def own_targets():
    from . import compose_registration

    return {target for _, target, _ in compose_registration.mounts(Path('/'))}


def _bind_target(bind):
    """The container path of a 'source:target[:options]' bind."""
    parts = bind.split(':')
    return parts[1] if len(parts) > 1 else parts[0]


def definition(info):
    """What created this container, without anything of this installer.

    Whatever Docker filled in by itself (the host name, network addresses and
    the short-ID alias) is left for Docker to fill in again; anonymous volumes
    are named explicitly, so the new container keeps their data.
    """
    ours = own_targets()
    config = json.loads(json.dumps(info.get('Config') or {}))
    host = json.loads(json.dumps(info.get('HostConfig') or {}))
    short = info['Id'][:12]
    if config.get('Hostname') == short:
        config.pop('Hostname')
    if not config.get('MacAddress'):
        config.pop('MacAddress', None)
    config['Labels'] = {k: v for k, v in (config.get('Labels') or {}).items() if k != LABEL}
    host['Binds'] = [b for b in host.get('Binds') or [] if _bind_target(b) not in ours]
    host['Mounts'] = [m for m in host.get('Mounts') or [] if m.get('Target') not in ours]
    if host.get('Links'):
        # Inspect prints '/db:/name/alias'; create takes 'db:alias'.
        host['Links'] = [
            f'{link.split(":")[0].lstrip("/")}:{link.rsplit("/", 1)[1]}' for link in host['Links']
        ]
    named = {_bind_target(b) for b in host['Binds']} | {m.get('Target') for m in host['Mounts']}
    for mount in info.get('Mounts') or []:
        target = mount.get('Destination')
        if mount.get('Type') == 'volume' and target not in named and target not in ours:
            host['Mounts'].append({'Type': 'volume', 'Source': mount['Name'], 'Target': target})
    networks = {}
    for name, net in ((info.get('NetworkSettings') or {}).get('Networks') or {}).items():
        aliases = [a for a in net.get('Aliases') or [] if a != short]
        networks[name] = {
            **{k: net[k] for k in ('IPAMConfig', 'Links', 'DriverOpts') if net.get(k)},
            **({'Aliases': aliases} if aliases else {}),
        }
    return {'image': info['Image'], 'config': config, 'host': host, 'networks': networks}


def compose_model(path):
    """The record as `docker compose config --format json` would describe it."""
    from . import compose_registration

    data = load(path)
    spec = data['definition']
    config, host = spec['config'], spec['host']
    image = _inspect('image', spec['image']) or {}
    defaults = image.get('Config') or {}
    volumes = []
    for bind in host['Binds']:
        source, target, *options = bind.split(':')
        volumes.append(
            {
                'type': 'bind' if source.startswith('/') else 'volume',
                'source': source,
                'target': target,
                **({'read_only': True} if 'ro' in ''.join(options).split(',') else {}),
            }
        )
    for mount in host['Mounts']:
        volumes.append(
            {
                'type': mount.get('Type'),
                'source': mount.get('Source'),
                'target': mount.get('Target'),
                **({'read_only': True} if mount.get('ReadOnly') else {}),
            }
        )
    if data['registered']:
        volumes += compose_registration.model(home_of(path), data['queue'])
    service = {
        'image': config.get('Image') or spec['image'],
        'container_name': data['container'],
        'environment': dict(e.split('=', 1) for e in config.get('Env') or [] if '=' in e),
        'volumes': volumes,
    }
    for key, name in (('entrypoint', 'Entrypoint'), ('command', 'Cmd'), ('user', 'User')):
        if config.get(name) and config.get(name) != defaults.get(name):
            service[key] = config[name]
    if config.get('WorkingDir'):
        service['working_dir'] = config['WorkingDir']
    return {'name': project(data['container']), 'services': {SERVICE: service}}


def home_of(path):
    from . import docker_host

    return docker_host.home_for(path, SERVICE)


def preflight(path):
    """Refuse a container that could not be recreated as it is."""
    name = Path(path).parent.name
    info = in_use(name)
    common.require(info, 'No container named ' + name)
    labels = (info.get('Config') or {}).get('Labels') or {}
    common.require(
        not labels.get('com.docker.compose.project'),
        'This container belongs to a Compose project; use --compose-file '
        + (labels.get('com.docker.compose.project.config_files') or 'FILE'),
    )
    host = info.get('HostConfig') or {}
    common.require(
        not host.get('AutoRemove'),
        'The container was started with --rm: Docker would delete it, and any anonymous volume, '
        'when it stops. Run it again without --rm first.',
    )
    common.require(
        host_compat.OFFICIAL_IMAGE.fullmatch((info.get('Config') or {}).get('Image') or ''),
        'The container must use the official zxdong262/electerm-web image by name',
    )
    return info


# The Engine API ----------------------------------------------------------------


class _Socket(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=120)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def engine(method, path, body):
    """One Engine API call over the local Docker socket (docker run itself
    offers no way to pass a container's whole definition)."""
    endpoint = os.environ.get('DOCKER_HOST') or 'unix:///var/run/docker.sock'
    common.require(
        endpoint.startswith('unix://'), 'A local Docker socket is required (DOCKER_HOST)'
    )
    connection = _Socket(endpoint[len('unix://') :])
    try:
        connection.request(
            method, path, json.dumps(body), {'Content-Type': 'application/json', 'Host': 'docker'}
        )
        response = connection.getresponse()
        text = response.read().decode('utf8', 'replace')
    finally:
        connection.close()
    if response.status >= 300:
        try:
            message = json.loads(text)['message']
        except (ValueError, KeyError, TypeError):
            message = f'HTTP {response.status}'
        raise common.InstallError('Docker: ' + message)
    return json.loads(text) if text.strip() else {}


def create(name, data, path):
    """Create (not start) the container the record describes; returns its ID."""
    from . import compose_registration

    spec = json.loads(json.dumps(data['definition']))
    config, host, networks = spec['config'], spec['host'], spec['networks']
    # The same image, by its own name while that still means this image.
    tagged = _inspect('image', config.get('Image') or '') if config.get('Image') else None
    if not tagged or tagged.get('Id') != spec['image']:
        config['Image'] = spec['image']
    if data['registered']:
        config['Labels'][LABEL] = str(path)
        for source, target, read_only in compose_registration.mounts(home_of(path), data['queue']):
            host['Mounts'].append(
                {'Type': 'bind', 'Source': str(source), 'Target': target, 'ReadOnly': read_only}
            )
    mode = host.get('NetworkMode') or 'default'
    first = 'bridge' if mode == 'default' else mode
    if first not in networks:
        # host, none and container:<id> have no endpoint; a network given by ID does.
        first = next(iter(networks), None) if len(networks) == 1 else None
    endpoints = {first: networks[first]} if first and mode not in ('host', 'none') else {}
    body = {**config, 'HostConfig': host, 'NetworkingConfig': {'EndpointsConfig': endpoints}}
    made = engine('POST', '/containers/create?name=' + quote(name), body)['Id']
    for network, endpoint in networks.items():
        if network != first and mode not in ('host', 'none'):
            engine(
                'POST',
                f'/networks/{quote(network)}/connect',
                {'Container': made, 'EndpointConfig': endpoint},
            )
    return made


# The docker compose subcommands ------------------------------------------------


def recover(name):
    """Finish a recreation that was interrupted: the old container goes back
    unless the new one is running."""
    previous = live(name + PREVIOUS)
    if not previous:
        return
    current = live(name)
    if current and (current.get('State') or {}).get('Running'):
        common.run('docker', 'rm', '-f', previous['Id'], capture=True)
        return
    if current:
        common.run('docker', 'rm', '-f', current['Id'], capture=True)
    common.run('docker', 'rename', previous['Id'], name)
    common.run('docker', 'start', previous['Id'], capture=True)


def wait_running(name, seconds=START_SECONDS):
    """Running, and healthy when the image has a health check."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = (live(name) or {}).get('State') or {}
        health = (state.get('Health') or {}).get('Status')
        if state.get('Running') and health in (None, 'healthy'):
            return
        common.require(
            state.get('Status') not in ('exited', 'dead') and health != 'unhealthy',
            f'Container {name} did not start',
        )
        time.sleep(0.5)
    raise common.InstallError(f'Container {name} did not become ready')


def up(path, wait=False):
    name = Path(path).parent.name
    recover(name)
    data = load(path)
    save(path, data)
    old = live(name)
    was_running = bool(((old or {}).get('State') or {}).get('Running'))
    if old:
        common.run('docker', 'rename', old['Id'], name + PREVIOUS)
    try:
        made = create(name, data, path)
        if old:
            # The new container needs the old one's ports.
            common.run('docker', 'stop', '-t', '20', old['Id'], capture=True)
        common.run('docker', 'start', made, capture=True)
        if wait:
            wait_running(name)
    except BaseException:
        failed = live(name)
        if failed and (not old or failed['Id'] != old['Id']):
            common.run('docker', 'rm', '-f', failed['Id'], capture=True)
        if old:
            common.run('docker', 'rename', old['Id'], name)
            if was_running:
                common.run('docker', 'start', old['Id'], capture=True)
        raise
    if old:
        # Without -v: the new container uses the same volumes.
        common.run('docker', 'rm', old['Id'], capture=True)


def main(argv):
    path, verb, *rest = argv
    name = Path(path).parent.name
    words = [a for a in rest if not a.startswith('-')]
    if verb == 'config':
        if '--quiet' in rest:
            load(path)
        elif '--images' in rest:
            print(compose_model(path)['services'][SERVICE]['image'])
        else:
            print(json.dumps(compose_model(path)))
    elif verb == 'up':
        up(path, wait='--wait' in rest)
    elif verb == 'ps':
        info = live(name)
        if '-q' in rest:
            if info and ('-a' in rest or info['State'].get('Running')):
                print(info['Id'])
        else:
            common.run('docker', 'ps', '-a', '--filter', f'name=^/{name}$')
    elif verb == 'exec':
        # exec -T <service> <command...>
        common.run('docker', 'exec', name, *rest[rest.index(SERVICE) + 1 :])
    elif verb == 'restart':
        seconds = rest[rest.index('--timeout') + 1] if '--timeout' in rest else '10'
        common.run('docker', 'restart', '-t', seconds, name)
    elif verb == 'logs':
        common.run('docker', 'logs', *[a for a in rest if a != SERVICE], name)
    elif verb in ('stop', 'start') and words in ([], [SERVICE]):
        common.run('docker', verb, name)
    else:
        raise common.InstallError('Unsupported operation for a standalone container: ' + verb)


def candidates():
    """Record paths of the official containers no Compose project created, and
    of those already registered here."""
    found = {p for p in ROOT.glob('*/' + RECORD)} if ROOT.is_dir() else set()
    try:
        out = subprocess.run(
            ['docker', 'ps', '-a', '--no-trunc', '--format', '{{json .}}'],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return sorted(found)
    for line in out.splitlines():
        row = json.loads(line)
        labels = row.get('Labels') or ''
        name = (row.get('Names') or '').split(',')[0]
        if (
            host_compat.OFFICIAL_IMAGE.fullmatch(row.get('Image') or '')
            and 'com.docker.compose.project=' not in labels
            and NAME.fullmatch(name)
            and not name.endswith(PREVIOUS)
        ):
            found.add(record_path(name))
    return sorted(found)
