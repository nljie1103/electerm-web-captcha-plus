"""Host-side state of a Docker deployment's optional components.

Everything lives in the installer's directory next to the Compose file
(<compose dir>/.captcha-plus-<service>/), which only root can change:

  extension/             the extension, mounted read-only
  host/                  read-only for the container: deployment.json (how
                         it is deployed) and proxy-trust.env (the proxy
                         trust a verified repair wrote)
  queue/                 the console's private request folder: owned by the
                         container user, mounted read-write over the
                         settings directory's online-update/ (the only
                         writable host path the container gets)
  agent/                 root-only: capabilities.json (what the host agent
                         may do), state.json, journals
  backups/, registration.json  the Compose file before registration and
                         what the installer wrote (compose_registration)

The mounts are part of the Compose file itself (compose_registration), so
every recreation keeps CAPTCHA Plus. The container never receives the Docker
socket, host paths other than these, or privileges. The host agent acts on
requests from queue/ only within capabilities.json: fixed operations on the
one registered service.
"""

import json
import os
import re
import secrets
import stat
import tempfile
import time
from pathlib import Path

from . import common, lang, standalone

DATA = '/home/electerm/data'
SETTINGS = DATA + '/captcha-plus'
QUEUE_TARGET = SETTINGS + '/online-update'
TRUST_KEYS = ('PLUS_LOGIN_IP_SOURCE', 'PLUS_TRUSTED_PROXY_IPS', 'PLUS_TRUSTED_PROXY_TOKEN')
# Grant lifetime for the console's one-click repair (hours).
GRANT_HOURS_DEFAULT = 24
GRANT_HOURS_MAX = 168


def home_for(path, service):
    return Path(path).parent / ('.captcha-plus-' + service)


def agent_dir(home):
    return home / 'agent'


def queue_dir(home):
    return home / 'queue'


def host_dir(home):
    return home / 'host'


def trust_file(home):
    return host_dir(home) / 'proxy-trust.env'


def capabilities_file(home):
    return agent_dir(home) / 'capabilities.json'


def root_dir(path):
    """A real directory owned by root that nobody else can write."""
    s = path.lstat()
    common.require(
        stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
        'Root-owned private directory required: ' + str(path),
    )


def ensure_agent_dir(home):
    common.require(not home.is_symlink(), 'Refusing symlink installer paths.')
    root_dir(home)
    path = agent_dir(home)
    if not path.exists() and not path.is_symlink():
        path.mkdir(mode=0o700)
    root_dir(path)
    path.chmod(0o700)
    return path


def atomic_private(path, text, mode=0o600):
    fd, name = tempfile.mkstemp(prefix='.captcha-plus-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def ensure_host_dir(home, gid):
    """host/: root-owned, readable by the container's group, writable by no one else."""
    path = host_dir(home)
    if not path.exists() and not path.is_symlink():
        path.mkdir(mode=0o750)
    s = path.lstat()
    common.require(stat.S_ISDIR(s.st_mode), 'Invalid host state folder: ' + str(path))
    if os.geteuid() == 0:
        os.chown(path, 0, gid, follow_symlinks=False)
    path.chmod(0o750)
    return path


def write_host_file(home, name, text, gid):
    """A file in host/ the container may read but not change (root-owned, 0640)."""
    path = host_dir(home) / name
    atomic_private(path, text, 0o640)
    if os.geteuid() == 0:
        os.chown(path, 0, gid)
    return path


def read_host_file(path, limit=65536):
    """A file written by write_host_file (no links, nobody else may write it), or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        common.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == os.geteuid()
            and s.st_nlink == 1
            and not s.st_mode & 0o022
            and s.st_size <= limit,
            'Invalid host state: ' + path.name,
        )
        return f.read(limit + 1).decode()


def deployment_json(compose, service):
    return json.dumps({'compose': str(compose), 'service': service}) + '\n'


def read_private(path, limit=65536):
    """A root-owned 0600 regular file (no links), or None when absent."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as f:
        s = os.fstat(f.fileno())
        common.require(
            stat.S_ISREG(s.st_mode)
            and s.st_uid == 0
            and s.st_nlink == 1
            and not s.st_mode & 0o077
            and s.st_size <= limit,
            'Invalid private host state: ' + path.name,
        )
        return f.read(limit + 1).decode()


def capabilities(home):
    """{'update': {...} or None, 'repair': {...} or None} granted to the host agent."""
    raw = read_private(capabilities_file(home))
    if raw is None:
        return {'update': None, 'repair': None}
    data = json.loads(raw)
    common.require(
        isinstance(data, dict)
        and set(data) == {'version', 'update', 'repair'}
        and data['version'] == 1,
        'Invalid host agent capabilities',
    )
    update, repair = data['update'], data['repair']
    common.require(
        update is None
        or (
            isinstance(update, dict)
            and set(update) == {'tianai'}
            and isinstance(update['tianai'], bool)
        ),
        'Invalid host agent capabilities',
    )
    common.require(repair is None or valid_grant(repair), 'Invalid repair grant')
    return {'update': update, 'repair': repair}


def save_capabilities(home, caps):
    ensure_agent_dir(home)
    data = {'version': 1, 'update': caps.get('update'), 'repair': caps.get('repair')}
    atomic_private(capabilities_file(home), json.dumps(data, sort_keys=True))


GRANT_KEYS = {
    'id',
    'domain',
    'port',
    'gateway',
    'network',
    'helper',
    'issuedAt',
    'expiresAt',
    'consumedAt',
}


def valid_grant(g):
    return (
        isinstance(g, dict)
        and set(g) == GRANT_KEYS
        and isinstance(g['id'], str)
        and re.fullmatch(r'[a-f0-9]{32}', g['id'])
        and isinstance(g['domain'], str)
        and re.fullmatch(r'[a-z0-9.-]{1,253}', g['domain'])
        and type(g['port']) is int
        and 1 <= g['port'] <= 65535
        and isinstance(g['gateway'], str)
        and re.fullmatch(r'(?:\d{1,3}\.){3}\d{1,3}', g['gateway'])
        and isinstance(g['network'], str)
        and isinstance(g['helper'], str)
        and g['helper'].startswith('/')
        and all(type(g[k]) is int for k in ('issuedAt', 'expiresAt'))
        and (g['consumedAt'] is None or type(g['consumedAt']) is int)
    )


def new_grant(domain, port, gateway, network, helper, hours=GRANT_HOURS_DEFAULT, now=None):
    common.require(1 <= hours <= GRANT_HOURS_MAX, 'Grant lifetime must be 1-168 hours')
    issued = int(now if now is not None else time.time())
    return {
        'id': secrets.token_hex(16),
        'domain': domain,
        'port': port,
        'gateway': gateway,
        'network': network,
        'helper': str(helper),
        'issuedAt': issued,
        'expiresAt': issued + hours * 3600,
        'consumedAt': None,
    }


def grant_state(grant, now=None):
    """'none', 'usable', 'expired' or 'consumed'."""
    if not grant:
        return 'none'
    if grant['consumedAt'] is not None:
        return 'consumed'
    if (now if now is not None else time.time()) >= grant['expiresAt']:
        return 'expired'
    return 'usable'


def trust_env(gateway, token):
    return (
        '# Managed by Electerm Web CAPTCHA Plus: proxy trust for the verified Nginx route.\n'
        f'{TRUST_KEYS[0]}=trusted-proxy\n{TRUST_KEYS[1]}={gateway}\n{TRUST_KEYS[2]}={token}\n'
    )


def parse_trust(text):
    values = {}
    for line in text.splitlines():
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        common.require(sep and key in TRUST_KEYS and key not in values, 'Invalid proxy trust file')
        values[key] = value
    common.require(set(values) == set(TRUST_KEYS), 'Invalid proxy trust file')
    return values


def ensure_queue(home, uid, gid):
    """The console's private request folder, owned by the container user."""
    common.require(
        type(uid) is int and uid >= 0 and type(gid) is int and gid >= 0,
        'Unsupported container user',
    )
    root_dir(home)
    path = queue_dir(home)
    if not path.exists() and not path.is_symlink():
        path.mkdir(mode=0o700)
        os.chown(path, uid, gid)
    s = path.lstat()
    common.require(stat.S_ISDIR(s.st_mode) and not path.is_symlink(), 'Invalid request folder')
    if (s.st_uid, s.st_gid) != (uid, gid):
        os.chown(path, uid, gid, follow_symlinks=False)
    path.chmod(0o700)
    return path


# The container's user and settings directory, read from inside the container.
USER_PROBE = (
    'console.log(JSON.stringify({uid:process.getuid(),gid:process.getgid(),'
    "dir:process.env.CAPTCHA_SETTINGS_DIR||(process.env.DB_PATH||'')+'/captcha-plus'}))"
)


def container_user(cmd, name):
    """(uid, gid) the console runs as. The official image runs as root, so the
    request folder may be root-owned: the host agent never trusts its contents
    because of their owner (see docker_agent.Queue)."""
    info = json.loads(common.run(*cmd, 'exec', '-T', name, 'node', '-e', USER_PROBE, capture=True))
    common.require(
        isinstance(info, dict)
        and type(info.get('uid')) is int
        and info['uid'] >= 0
        and type(info.get('gid')) is int
        and info.get('dir') == SETTINGS,
        'The container settings must be in ' + SETTINGS,
    )
    return info['uid'], info['gid']


def container_id(cmd, name):
    ids = common.run(*cmd, 'ps', '-q', name, capture=True).split()
    common.require(len(ids) == 1, 'Expected one running Compose service')
    return ids[0]


def inspect(container):
    data = json.loads(common.run('docker', 'inspect', container, capture=True))
    common.require(isinstance(data, list) and len(data) == 1, 'Unexpected docker inspect output')
    return data[0]


def registration(info, home):
    """'extension' when the container has every CAPTCHA Plus mount, 'base' when it
    has none (recreated without CAPTCHA Plus: sign-in falls back to the host's
    password only), otherwise 'partial' (an earlier release or a hand edit)."""
    from . import compose_registration

    mounts = {
        (m.get('Destination'), m.get('Source'))
        for m in info.get('Mounts') or []
        if m.get('Type') == 'bind'
    }
    targets = {m.get('Destination') for m in info.get('Mounts') or []}
    required = {
        (target, str(source)) for source, target, _ in compose_registration.mounts(home, False)
    }
    if required <= mounts:
        return 'extension'
    if not targets & {t for t, _ in required}:
        return 'base'
    return 'partial'


CONFIG_LABEL = 'com.docker.compose.project.config_files'
WORKDIR_LABEL = 'com.docker.compose.project.working_dir'
ENVIRONMENT = 'environment.json'


def _real(path):
    try:
        return str(Path(path).resolve(strict=True))
    except (OSError, RuntimeError):
        return os.path.abspath(str(path))


def compose_identity(info):
    """The Compose project, files and working directory the container was
    created from, as its labels record them (Docker keeps no other record).
    A standalone container is its own project; the file is its record."""
    labels = (info.get('Config') or {}).get('Labels') or {}
    record = labels.get(standalone.LABEL)
    if record and not labels.get(CONFIG_LABEL):
        return {
            'project': standalone.project((info.get('Name') or '').lstrip('/')),
            'service': standalone.SERVICE,
            'configFiles': [record],
            'workingDir': None,
        }
    files = [f for f in (labels.get(CONFIG_LABEL) or '').split(',') if f]
    return {
        'project': labels.get('com.docker.compose.project'),
        'service': labels.get('com.docker.compose.service'),
        'configFiles': files,
        'workingDir': labels.get(WORKDIR_LABEL) or None,
    }


def ownership(info, compose):
    """'own' when the container was created from this Compose file, 'foreign'
    when from another one (a copy elsewhere, a stale or a second deployment of
    the same project name), 'unknown' when its labels name no file."""
    if standalone.is_record(compose):
        # Known by its name: run again by hand, it is still this deployment.
        return 'own' if info.get('Name') == '/' + Path(compose).parent.name else 'foreign'
    files = compose_identity(info)['configFiles']
    if not files:
        return 'unknown'
    mine = _real(compose)
    return 'own' if any(_real(f) == mine for f in files) else 'foreign'


def bind_mounts(info):
    return sorted(
        (
            {'source': m.get('Source'), 'destination': m.get('Destination')}
            for m in info.get('Mounts') or []
            if m.get('Type') == 'bind'
        ),
        key=lambda m: m['destination'] or '',
    )


def environment_record(compose, home, info, conflict=None, now=None):
    """host/environment.json: what the container needs to decide whether
    Tianai may run (runtime/environment.js reads it), written by the host
    agent or the installer for one container (its id), never trusted for a
    container it was not written for."""
    from . import environment

    record = environment.assess(Path(compose).parent)
    record.update(
        {
            'version': 1,
            'checkedAt': int((now if now is not None else time.time()) * 1000),
            'compose': str(compose),
            'home': str(home),
            'container': (info or {}).get('Id'),
            'identity': compose_identity(info) if info else None,
            'ownership': ownership(info, compose) if info else None,
            'mounts': bind_mounts(info) if info else [],
            'registration': registration(info, home) if info else 'missing',
        }
    )
    if conflict:
        record['conflict'] = conflict
    return record


# An unchanged record is still rewritten this often, so its checkedAt shows
# that the host agent is alive (the console reports a stale record).
ENVIRONMENT_HEARTBEAT_MS = 15 * 60 * 1000


def write_environment(compose, home, info, gid=None, conflict=None, now=None):
    """Write host/environment.json when it changed (its timestamp aside) or
    its heartbeat is due. Returns (record, written)."""
    record = environment_record(compose, home, info, conflict, now)
    path = host_dir(home) / ENVIRONMENT
    try:
        previous = json.loads(read_host_file(path) or 'null')
    except (common.InstallError, OSError, ValueError):
        previous = None
    if isinstance(previous, dict):
        checked = previous.pop('checkedAt', None)
        fresh = (
            isinstance(checked, int)
            and 0 <= record['checkedAt'] - checked < ENVIRONMENT_HEARTBEAT_MS
        )
        if fresh and previous == {k: v for k, v in record.items() if k != 'checkedAt'}:
            return record, False
    if gid is None:
        gid = host_dir(home).lstat().st_gid
    write_host_file(home, ENVIRONMENT, json.dumps(record, indent=2) + '\n', gid)
    return record, True


def verify_created(info, compose, home):
    """Refuse a container that was not created from this Compose file or that
    lacks a CAPTCHA Plus mount, naming what Docker actually used."""
    identity = compose_identity(info)
    common.require(
        ownership(info, compose) == 'own',
        lang.t(
            f'容器不是由 {compose} 创建的，而是由 '
            + ('、'.join(identity['configFiles']) or '未知的 Compose 文件')
            + ' 创建。另一个 Compose 项目或此部署的副本在管理同一容器；请移除不再使用的那一个。',
            'The container was created from '
            + (', '.join(identity['configFiles']) or 'an unknown Compose file')
            + f', not from {compose}. Another Compose project or a copy of this deployment '
            'manages the same container; remove the one that is no longer used.',
        ),
    )
    state = registration(info, home)
    common.require(
        state == 'extension',
        lang.t('容器缺少 CAPTCHA Plus 挂载', 'The container lacks CAPTCHA Plus mounts')
        + f' ({state}). '
        + lang.t('Docker 实际挂载：', 'Docker mounted: ')
        + (
            ', '.join(m['source'] + ' -> ' + m['destination'] for m in bind_mounts(info))
            or 'nothing'
        ),
    )


def published_port(info, container_port):
    """The single loopback host port published for the container's listener."""
    ports = ((info.get('NetworkSettings') or {}).get('Ports') or {}).get(
        f'{container_port}/tcp'
    ) or []
    bindings = [(b.get('HostIp'), b.get('HostPort')) for b in ports]
    common.require(bindings, f'Container port {container_port} is not published on the host')
    common.require(
        all(ip == '127.0.0.1' for ip, _ in bindings) and len({p for _, p in bindings}) == 1,
        'Publish the container only on 127.0.0.1 (for example 127.0.0.1:5577:5577) so Nginx is the only public route',
    )
    port = bindings[0][1]
    common.require(port.isdecimal() and 1 <= int(port) <= 65535, 'Invalid published port')
    return int(port)


def default_gateway(routes):
    """The IPv4 default gateway in a /proc/net/route table, or None."""
    for line in routes.splitlines()[1:]:
        fields = line.split()
        if (
            len(fields) > 2
            and fields[1] == '00000000'
            and re.fullmatch(r'[0-9A-Fa-f]{8}', fields[2])
        ):
            # Little-endian hexadecimal, as the kernel prints it.
            return '.'.join(str(int(fields[2][i : i + 2], 16)) for i in (6, 4, 2, 0))
    return None


def gateway(info, routes=None):
    """(network, gateway): the address every published-port connection comes from.

    Docker publishes ports on the network that also holds the container's
    default route. With several networks, routes() (the container's
    /proc/net/route) says which one that is.
    """
    networks = (info.get('NetworkSettings') or {}).get('Networks') or {}
    known = {
        name: net.get('Gateway')
        for name, net in networks.items()
        if re.fullmatch(r'(?:\d{1,3}\.){3}\d{1,3}', net.get('Gateway') or '')
        and net.get('Gateway') != '0.0.0.0'
    }
    common.require(known, 'The container network has no IPv4 gateway')
    if len(networks) > 1:
        default = default_gateway(routes()) if routes else None
        known = {name: address for name, address in known.items() if address == default}
        common.require(
            len(known) == 1,
            'The container is attached to several Docker networks and its default gateway is on none of them',
        )
    ((name, address),) = known.items()
    return name, address


def container_env(info):
    env = {}
    for item in (info.get('Config') or {}).get('Env') or []:
        key, sep, value = item.partition('=')
        if sep:
            env[key] = value
    return env


class Deployment:
    """The registered Compose service and its installer directory."""

    def __init__(self, compose, service, project):
        self.compose = Path(compose)
        self.service = service
        self.project = project
        self.home = home_for(self.compose, service)
        self.destination = self.home / 'extension'
        self.standalone = standalone.is_record(self.compose)
        self.cmd = standalone.command(self.compose, project)

    def installer_args(self):
        return [
            'docker',
            'upgrade',
            '--compose-file',
            str(self.compose),
            '--service',
            self.service,
            '--project-name',
            self.project,
        ]

    def installed_tag(self):
        return 'v' + json.loads((self.destination / 'package.json').read_text())['version']

    def container_info(self):
        return inspect(container_id(self.cmd, self.service))

    def container(self):
        """The service's one container (running or not) without parsing the
        Compose file, or None."""
        if self.standalone:
            return standalone.live(self.compose.parent.name)
        ids = common.run(
            'docker', 'ps', '-a', '-q', '--no-trunc', *self.filters(), capture=True
        ).split()
        return inspect(ids[0]) if len(ids) == 1 else None

    def filters(self):
        """docker ps/events filters that select this deployment's container."""
        if self.standalone:
            return ['--filter', 'container=' + self.compose.parent.name]
        return [
            '--filter',
            'label=com.docker.compose.project=' + self.project,
            '--filter',
            'label=com.docker.compose.service=' + self.service,
        ]

    def registration(self):
        """'extension', 'base' (recreated without the extension), 'partial' or 'missing'."""
        info = self.container()
        return registration(info, self.home) if info else 'missing'

    def exec(self, *args):
        return common.run(*self.cmd, 'exec', '-T', self.service, *args, capture=True)


def deployment(args):
    """(Deployment, service config) of the selected Compose service."""
    from . import docker_install

    path, cmd, name, service = docker_install.compose_base(args)
    project = args.project_name or json.loads(
        common.run(*cmd, 'config', '--format', 'json', capture=True)
    ).get('name')
    common.require(
        isinstance(project, str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]*', project),
        'Cannot identify the Compose project name',
    )
    return Deployment(path, name, project), service
