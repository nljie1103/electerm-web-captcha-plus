"""One deployment, as the menu, the management command and the checks see it.

Everything here reads: the deployment's files, its container or unit, and
one request to its own loopback listener. Nothing is started, woken or
changed, and nothing leaves this host.
"""

import contextlib
import http.client
import json
import os
import subprocess
from pathlib import Path

from . import (
    common,
    compose_registration,
    deploy,
    docker_host,
    host_compat,
    persistence,
    standalone,
    systemd,
)

READ_ERRORS = (
    common.InstallError,
    OSError,
    ValueError,
    KeyError,
    IndexError,
    AttributeError,
    TypeError,
    subprocess.SubprocessError,
)
UNITS = Path('/etc/systemd/system')


class Target:
    """The selected deployment."""

    def __init__(self, kind, path, unit=None, service=None, project=None):
        import quick_install as detect

        self.kind, self.path, self.unit = kind, Path(path), unit
        self.service = self.project = self.extension_dir = None
        if kind != 'docker':
            return
        self.project = project or detect.compose_project(self.path)
        if service:
            # Recorded by the installer (electerm-captcha): no detection needed.
            self.service = service
            return
        try:
            config = json.loads(
                common.run(*self.compose_cmd(), 'config', '--format', 'json', capture=True)
            )
            # The name Compose itself gives a project no container exists for yet.
            self.project = self.project or config.get('name')
            names = [
                n
                for n, s in config.get('services', {}).items()
                if host_compat.OFFICIAL_IMAGE.fullmatch(s.get('image', ''))
            ]
            self.service = names[0] if len(names) == 1 else None
        except (common.InstallError, OSError, ValueError, subprocess.SubprocessError):
            self.service = None

    @classmethod
    def of(cls, args):
        """The deployment an install.py run works on, once its plan found it."""
        if args.mode == 'docker':
            dep, _ = docker_host.deployment(args)
            return cls('docker', dep.compose, service=dep.service, project=dep.project)
        target = cls('source', args.host, args.systemd)
        if args.extension_dir:
            target.extension_dir = Path(os.path.abspath(Path(args.extension_dir).expanduser()))
        return target

    def compose_cmd(self):
        return standalone.command(self.path, self.project)

    @property
    def standalone(self):
        return self.kind == 'docker' and standalone.is_record(self.path)

    @property
    def home(self):
        """The installer's directory of a Docker deployment."""
        return docker_host.home_for(self.path, self.service or 'electerm-web')

    @property
    def destination(self):
        if self.kind == 'docker':
            return self.home / 'extension'
        return self.extension_dir or self.path.parent / 'electerm-web-captcha-plus-installed'

    def base(self, action):
        if self.kind == 'docker':
            args = ['docker', action, '--compose-file', str(self.path)]
            if self.service:
                args += ['--service', self.service]
            return args + (['--project-name', self.project] if self.project else [])
        args = ['source', action, '--host', str(self.path)]
        return args + (['--systemd', self.unit] if self.unit else ['--stopped'])

    def installed(self):
        """The version of the installed files, whether or not they are registered."""
        try:
            return deploy.version(self.destination) if deploy.managed(self.destination) else None
        except (OSError, ValueError, KeyError):
            return None

    def registered(self):
        """Whether the deployment loads (or is kept loading) CAPTCHA Plus.

        A standard uninstall keeps the extension's files, so those alone do
        not mean it is installed. A registration that was lost while the
        guard is still in place is a damaged installation, not a missing one.
        """
        if not self.installed():
            return False
        try:
            if self.kind == 'docker':
                import provision_updater

                state, _ = compose_registration.status(self.path, self.home)
                override = self.home / 'compose.override.json'
                return (
                    state != 'absent'
                    or override.is_file()
                    or (
                        UNITS
                        / provision_updater.docker_agent_name(
                            self.path.resolve(), self.service or 'electerm-web'
                        )
                    ).exists()
                )
            return (self.path / 'config.js').exists() or bool(
                self.unit and persistence.path(self.unit).exists()
            )
        except READ_ERRORS:
            return True

    def state(self):
        try:
            if self.kind == 'docker':
                service = [self.service] if self.service else []
                ids = common.run(
                    *self.compose_cmd(), 'ps', '-a', '-q', *service, capture=True
                ).split()
                if not ids:
                    return 'missing'
                return common.run(
                    'docker', 'inspect', '--format', '{{.State.Status}}', ids[0], capture=True
                ).strip()
            if not self.unit:
                return 'manual'
            result = subprocess.run(
                ['systemctl', 'is-active', self.unit], capture_output=True, text=True
            )
            return result.stdout.strip() or 'unknown'
        except (common.InstallError, OSError, subprocess.SubprocessError):
            return 'unknown'

    def deployment(self):
        return docker_host.Deployment(
            self.path, self.service, self.project or self.path.parent.name
        )

    # The running service -------------------------------------------------

    def container(self):
        """docker inspect of the service's container, or None."""
        try:
            if self.standalone:
                return standalone.live(self.path.parent.name)
            return self.deployment().container() if self.service else None
        except READ_ERRORS:
            return None

    def listener(self, info=None):
        """(address, port, base path) of the service on this host, or None."""
        try:
            if self.kind == 'source':
                return systemd.source_probe_config(
                    self.path, self.unit or 'electerm-web-captcha-plus-no-unit.service'
                )
            info = info or self.container()
            env = docker_host.container_env(info)
            base = (env.get('BASE_PATH') or '').strip('/')
            base = '/' + base if base else ''
            port = int(env.get('PORT') or 5577)
            if (info.get('HostConfig') or {}).get('NetworkMode') == 'host':
                return systemd.probe_address(env.get('HOST') or '', port), port, base
            bindings = info['NetworkSettings']['Ports'][f'{port}/tcp']
            # 127.0.0.1 where there is a choice: what Nginx proxies to.
            binding = min(bindings, key=lambda b: b.get('HostIp') not in ('127.0.0.1', '0.0.0.0'))
            address = binding.get('HostIp') or '127.0.0.1'
            address = {'0.0.0.0': '127.0.0.1', '::': '::1'}.get(address, address)
            return address, int(binding['HostPort']), base
        except READ_ERRORS:
            return None

    def answers(self, listener=None):
        """'loaded', 'not-loaded' (the host serves sign-in without CAPTCHA Plus) or
        'unreachable': one unauthenticated request each to the page and to
        the console, which must refuse it."""
        listener = listener or self.listener()
        if not listener:
            return 'unreachable'
        address, port, base = listener

        def get(path):
            conn = http.client.HTTPConnection(address, port, timeout=2)
            try:
                conn.request('GET', base + path)
                return conn.getresponse().status
            finally:
                conn.close()

        try:
            if get('/captcha-settings/') in (401, 403):
                return 'loaded'
            return 'not-loaded' if get('/') == 200 else 'unreachable'
        except (OSError, http.client.HTTPException):
            return 'unreachable'

    def host_version(self, info=None):
        """The Electerm Web version of the deployment, or None."""
        try:
            if self.kind == 'source':
                return json.loads((self.path / 'package.json').read_text())['version']
            info = info or self.container()
            if (info.get('State') or {}).get('Running'):
                text = common.run(
                    'docker',
                    'exec',
                    info['Id'],
                    'cat',
                    host_compat.CONTAINER_HOST + '/package.json',
                    capture=True,
                )
                return json.loads(text)['version']
            tag = (info.get('Config') or {}).get('Image', '').split('@')[0].rpartition(':')[2]
            return tag if tag[:1].isdigit() else None
        except READ_ERRORS:
            return None

    # Private state --------------------------------------------------------

    def settings_dir(self, info=None):
        """The security settings directory on this host (its content may need root), or None."""
        try:
            if self.kind == 'source':
                import provision_updater
                from proxy_repair import env_file

                return provision_updater.settings_path(
                    env_file.parse_env((self.path / '.env').read_text()), self.path
                )
            info = info or self.container()
            for mount in (info or {}).get('Mounts') or []:
                if mount.get('Destination') == docker_host.DATA and mount.get('Source'):
                    source = Path(mount['Source'])
                    with contextlib.suppress(PermissionError):
                        # Docker may keep its volumes on another machine or in
                        # a VM: then they cannot be read or removed from here.
                        source.stat()
                    return source / 'captcha-plus'
        except READ_ERRORS:
            pass
        return None

    def settings_summary(self):
        """inspect-settings.js of the installed release: the policy without its
        secrets, {'present': False}, {'paired': False}, or None when it
        cannot be read (an earlier release, no running container, no rights)."""
        script = 'scripts/inspect-settings.js'
        if not (self.destination / script).is_file():
            return None
        try:
            if self.kind == 'docker':
                command = [
                    *self.compose_cmd(),
                    'exec',
                    '-T',
                    self.service,
                    'node',
                    compose_registration.MOUNT + '/' + script,
                ]
            else:
                settings = self.settings_dir()
                command = ['node', str(self.destination / script), '--dir', str(settings)]
                command += ['--env-file', str(self.path / '.env')]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            data = json.loads(result.stdout)
            return data if isinstance(data, dict) else None
        except READ_ERRORS:
            return None

    def components(self):
        """Which optional components are currently set up (read-only)."""
        runtime = self.destination / '.runtime'
        out = {
            'tianai': (runtime / 'tianai-enabled').is_file() or (runtime / 'jre').exists(),
            'online_update': False,
            'nginx': False,
        }
        try:
            import provision_updater

            if self.kind == 'docker' and self.service:
                from proxy_repair import docker_job

                if os.geteuid() == 0 and docker_host.capabilities_file(self.home).exists():
                    out['online_update'] = bool(docker_host.capabilities(self.home)['update'])
                out['online_update'] = (
                    out['online_update']
                    or (
                        UNITS
                        / provision_updater.unit_name('docker', self.path.resolve(), self.service)
                    ).exists()
                )
                out['nginx'] = docker_job.helper_for(
                    self.path.resolve(), self.service
                ).parent.exists()
            elif self.kind == 'source' and self.unit:
                from proxy_repair import root_helper

                worker = provision_updater.source_worker(self.path, self.unit)
                out['online_update'] = bool(worker and worker['update'])
                out['nginx'] = root_helper.helper_for(self.path, self.unit).parent.exists()
        except READ_ERRORS:
            pass
        return out
