"""Install, upgrade and remove the extension in a Docker Compose deployment.

CAPTCHA Plus is registered in the deployment's own Compose file
(compose_registration), so the service keeps it however it is recreated.
Releases before 0.9.0 used a separate override file instead; an upgrade
moves such a deployment to the Compose file and retires the override.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import (
    common,
    compose_registration,
    deploy,
    docker_host,
    host_compat,
    lang,
    messages,
    report,
    standalone,
)

MOUNT = compose_registration.MOUNT
DOCKER_HOST = host_compat.CONTAINER_HOST
DATA = '/home/electerm/data'
HOST_STATE = compose_registration.HOST_STATE
LEGACY_OVERRIDE = 'compose.override.json'


def compose_base(args):
    if getattr(args, 'container', None):
        common.require(not args.compose_file, 'Use either --container or --compose-file')
        path = standalone.record_path(args.container)
    elif args.compose_file:
        path = Path(args.compose_file).expanduser().resolve()
    else:
        candidates = [
            p
            for p in (
                Path.cwd() / name
                for name in (
                    'compose.yaml',
                    'compose.yml',
                    'docker-compose.yaml',
                    'docker-compose.yml',
                )
            )
            if p.is_file()
        ]
        common.require(
            len(candidates) == 1, 'Cannot uniquely detect a Compose file. Specify --compose-file.'
        )
        path = candidates[0].resolve()
    common.require(standalone.exists(path), 'Compose file or container not found.')
    if standalone.is_record(path):
        common.require(os.geteuid() == 0, 'Manage a standalone container as root')
        standalone.preflight(path)
    cmd = standalone.command(path, args.project_name)
    config = json.loads(common.run(*cmd, 'config', '--format', 'json', capture=True))
    services = config.get('services', {})
    eligible = [
        name
        for name, s in services.items()
        if host_compat.OFFICIAL_IMAGE.fullmatch(s.get('image', ''))
    ]
    name = args.service
    if not name:
        common.require(
            len(eligible) == 1,
            'Cannot uniquely detect the official Electerm Web service. Specify --service.',
        )
        name = eligible[0]
    common.require(
        name in eligible, 'Selected service must use the official zxdong262/electerm-web image.'
    )
    common.require(re.fullmatch(r'[A-Za-z0-9_-]+', name), 'Unsupported service name.')
    return path, cmd, name, services[name]


def legacy_override(destination, name):
    """The override releases before 0.9.0 wrote: the two extension mounts only."""
    return {
        'services': {
            name: {
                'volumes': [
                    {
                        'type': 'bind',
                        'source': str(destination),
                        'target': MOUNT,
                        'read_only': True,
                        'bind': {'create_host_path': False},
                    },
                    {
                        'type': 'bind',
                        'source': str(destination / 'docker-config.js'),
                        'target': DOCKER_HOST + '/config.js',
                        'read_only': True,
                        'bind': {'create_host_path': False},
                    },
                ]
            }
        }
    }


def managed_override(override, destination, name):
    try:
        return json.loads(override.read_text()) == legacy_override(destination, name)
    except (OSError, ValueError):
        return False


def own_mount(v, home):
    """Whether a Compose volume entry is one of this installer's registration mounts."""
    return compose_registration.mount_key(v) in compose_registration.model_keys(home)


def docker_preflight(cmd, name, service, path, home):
    """Checks before changing the deployment. Returns (image, prior, (uid, gid)):
    prior is how the running container was created ('compose', 'override' for a
    release before 0.9.0, or None without a container) and uid/gid are the
    image's user."""
    override = home / LEGACY_OVERRIDE
    common.require(
        not service.get('build') and not service.get('entrypoint') and not service.get('command'),
        'Custom image build/command/entrypoint requires manual integration.',
    )
    common.require(
        not service.get('working_dir') or service['working_dir'] == DOCKER_HOST,
        'Custom working directory requires manual integration.',
    )
    environment = service.get('environment', {})
    common.require(
        str(environment.get('ENABLE_AUTH', '')) in ('1', 'true')
        and bool(environment.get('SERVER_PASS')),
        'Official Compose service must set ENABLE_AUTH=1 and SERVER_PASS.',
    )
    origin = environment.get('PUBLIC_ORIGIN') or ''
    if origin:
        parsed = urlsplit(origin)
        common.require(
            parsed.scheme == 'https'
            and parsed.hostname
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and not parsed.username
            and not parsed.password
            and origin == 'https://' + parsed.netloc
            and not any(c.isspace() for c in origin)
            and parsed.port != 443,
            'PUBLIC_ORIGIN must be empty or a canonical HTTPS origin without a path or trailing slash.',
        )
    db = environment.get('DB_PATH')
    common.require(db == DATA, 'For automatic installation, DB_PATH must be /home/electerm/data.')
    common.require(
        not environment.get('CAPTCHA_SETTINGS_DIR')
        or environment['CAPTCHA_SETTINGS_DIR'] == DATA + '/captcha-plus',
        'Existing custom CAPTCHA_SETTINGS_DIR requires manual integration.',
    )
    volumes = service.get('volumes', [])
    common.require(
        any(
            isinstance(v, dict)
            and v.get('target') == DATA
            and v.get('source')
            and not v.get('read_only')
            for v in volumes
        ),
        'A persistent writable data volume at /home/electerm/data is required.',
    )
    for v in volumes:
        if own_mount(v, home):
            continue
        target = v.get('target', '') if isinstance(v, dict) else ''
        for reserved in (DOCKER_HOST + '/config.js', MOUNT, HOST_STATE, DATA + '/captcha-plus'):
            common.require(
                not (
                    target
                    and (
                        target == reserved
                        or target.startswith(reserved + '/')
                        or (reserved.startswith(target.rstrip('/') + '/') and target != DATA)
                    )
                ),
                'Existing mount conflicts with extension registration; use manual integration.',
            )
    common.require(
        not service.get('configs') and not service.get('secrets'),
        'Custom Compose config/secret mounts require manual integration.',
    )
    ids = common.run(*cmd, 'ps', '-a', '-q', name, capture=True).split()
    common.require(len(ids) <= 1, 'Multiple replicas are not supported.')
    image = service['image']
    prior = None
    if standalone.is_record(path):
        # The container is the definition: nothing to compare it with. The
        # image is the one it runs, whatever its tag means by now.
        common.require(ids, 'No container to manage')
        prior = 'standalone'
        image = common.run(
            'docker', 'inspect', '--format', '{{.Image}}', ids[0], capture=True
        ).strip()
    elif ids:
        # Refuse adoption when the existing container was launched with other
        # Compose files; we cannot reconstruct their environment or mounts.
        files = (
            common.run(
                'docker',
                'inspect',
                '--format',
                '{{index .Config.Labels "com.docker.compose.project.config_files"}}',
                ids[0],
                capture=True,
            )
            .strip()
            .split(',')
        )
        common.require(
            files == [str(path)] or (override.is_file() and files == [str(path), str(override)]),
            lang.t(
                f'服务 {name} 的容器由其他 Compose 文件创建：'
                + ('、'.join(f for f in files if f) or '未知文件')
                + f'，而不是 {path}。Docker 对每个 Compose 项目的每个服务只保留一个容器。'
                '如果部署已移到这里，请停用旧位置的宿主任务服务（systemctl disable --now '
                'captcha-plus-agent-<id>.service），用此文件创建容器（docker compose -f '
                f'{path} up --no-start --force-recreate {name}）后重新运行。'
                '否则请保留其他 Compose 文件并手动集成。',
                f'The container of service {name} was created from '
                + (', '.join(f for f in files if f) or 'an unknown Compose file')
                + f', not from {path}. Docker keeps one container per Compose project and service. '
                'If this deployment moved here, stop the host agent of the old one (systemctl '
                'disable --now captcha-plus-agent-<id>.service), create the container from this '
                f'file (docker compose -f {path} up --no-start --force-recreate {name}) and run '
                'this again. Otherwise keep the other Compose files and integrate manually.',
            ),
        )
        prior = 'override' if len(files) == 2 else 'compose'
        prior_cmd = cmd + (['-f', str(override)] if prior == 'override' else [])
        config_hash = common.run(*prior_cmd, 'config', '--hash', name, capture=True).strip().split()
        live_hash = common.run(
            'docker',
            'inspect',
            '--format',
            '{{index .Config.Labels "com.docker.compose.config-hash"}}',
            ids[0],
            capture=True,
        ).strip()
        common.require(
            len(config_hash) == 2 and config_hash[0] == name and config_hash[1] == live_hash,
            'Compose configuration differs from the existing container; reconcile before proceeding.',
        )
        # Pin the image already used by the running service. No implicit host update.
        running_image = common.run(
            'docker', 'inspect', '--format', '{{.Image}}', ids[0], capture=True
        ).strip()
        tagged_image = common.run(
            'docker', 'image', 'inspect', '--format', '{{.Id}}', image, capture=True
        ).strip()
        common.require(
            running_image == tagged_image,
            'The image tag has changed since deployment; reconcile it before installing.',
        )
    else:
        if subprocess.run(
            ['docker', 'image', 'inspect', image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode:
            common.run('docker', 'pull', image)
    probe = (
        f'test "$(pwd)" = {DOCKER_HOST} && test -f {host_compat.BROWSER_AUTH}'
        f' && grep -q {host_compat.LOGIN_HOOK} {host_compat.EXTENSIONS}'
        ' && test ! -e config.js && test ! -L config.js'
        """ && node -e 'process.exit(+process.versions.node.split(".")[0]>=24?0:1)'"""
        """ && node -e 'console.log(process.getuid()+" "+process.getgid())'"""
    )
    user = ['--user', str(service['user'])] if service.get('user') else []
    out = common.run(
        'docker', 'run', '--rm', *user, '--entrypoint', 'sh', image, '-c', probe, capture=True
    ).split()
    common.require(
        len(out) == 2 and all(x.isdecimal() for x in out), 'Cannot determine the container user'
    )
    return image, prior, (int(out[0]), int(out[1]))


def docker_config():
    """The host config.js inside the container: CAPTCHA Plus or no start at all."""
    return (
        '// Managed by Electerm Web CAPTCHA Plus installer; do not edit.\n'
        f'import {{ assertCompatibleHost }} from "file://{MOUNT}/host-guard.js"\n'
        f'import {{ loadHostState }} from "file://{MOUNT}/host-state.js"\n'
        f'import {{ createExtension }} from "file://{MOUNT}/index.js"\n'
        '// Refuse to start rather than run without CAPTCHA Plus.\n'
        "assertCompatibleHost(new URL('.', import.meta.url))\n"
        f'loadHostState("{HOST_STATE}")\n'
        'export const extensions = [createExtension()]\n'
    )


def manual_registration(path, name, home, queue):
    """Instructions when the Compose file cannot be edited safely."""
    return (
        'Add these lines to the volumes: list of service '
        + name
        + ' in '
        + str(path)
        + ' (block style), then rerun the installer:\n'
        + compose_registration.block(home, '      ', queue)
    )


def prepare_home(home, uid, gid, queue):
    """host/ (and queue/ for the root host agent) before the container mounts them."""
    if os.geteuid() == 0:
        docker_host.root_dir(home)
    docker_host.ensure_host_dir(home, gid)
    if queue:
        docker_host.ensure_queue(home, uid, gid)


def check_http(cmd, name, extension):
    # Probe the service from inside its container without credentials.
    # A loaded management route must refuse unauthenticated access.
    probe = r"""const port=process.env.PORT||5577;
const base=(process.env.BASE_PATH||'').replace(/\/$/,'');
const url='http://127.0.0.1:'+port+base;
const expected=process.argv[1]==='1';
(async()=>{for(let i=0;i<30;i++){try{
 const root=await fetch(url+'/',{signal:AbortSignal.timeout(1500)});
 if(root.ok){if(!expected)process.exit(0);
 const settings=await fetch(url+'/captcha-settings/',{signal:AbortSignal.timeout(1500),redirect:'manual'});
 if(settings.status===401||settings.status===403)process.exit(0);}
 }catch{}await new Promise(r=>setTimeout(r,1000));}process.exit(1)})()"""
    common.run(*cmd, 'exec', '-T', name, 'node', '-e', probe, '1' if extension else '0')
    print(lang.t('HTTP 启动检查通过。', 'HTTP startup probe passed.'))


def recreate(cmd, name, wait=True):
    common.run(
        *cmd,
        'up',
        '-d',
        '--no-deps',
        '--pull',
        'never',
        '--force-recreate',
        *(['--wait', '--wait-timeout', '45'] if wait else []),
        name,
    )


def retire_override(home):
    """Keep a pre-0.9.0 override file in backups/; nothing reads it any more."""
    override = home / LEGACY_OVERRIDE
    if override.is_file() and not override.is_symlink():
        (home / 'backups').mkdir(mode=0o700, exist_ok=True)
        target = deploy.reserve_backup(home / 'backups' / LEGACY_OVERRIDE)
        override.rename(target)
        print(
            lang.t(
                '旧版 Compose 覆盖文件已停用，保留在：',
                'Retired the pre-0.9.0 Compose override; kept at: ',
            )
            + str(target)
        )


def docker(args):
    path, cmd, name, service = compose_base(args)
    home = path.parent / ('.captcha-plus-' + name)
    common.require(not home.is_symlink(), 'Refusing symlink installer paths.')
    if args.action == 'status':
        return docker_locked(args, path, cmd, name, service, home)
    if standalone.is_record(path):
        home.mkdir(mode=0o755, parents=True, exist_ok=True)
    with common.operation_lock(home / 'install.lock', common.GUARD_WAIT_SECONDS):
        return docker_locked(args, path, cmd, name, service, home)


def docker_locked(args, path, cmd, name, service, home):
    if args.action != 'status' and standalone.is_record(path):
        standalone.recover(path.parent.name)
        standalone.save(path, standalone.load(path))
    destination = home / 'extension'
    override = home / LEGACY_OVERRIDE
    common.require(
        not home.is_symlink() and not destination.is_symlink() and not override.is_symlink(),
        'Refusing symlink installer paths.',
    )
    # The root host agent's request folder exists only for Docker hosts
    # administered as root; others keep the user-level updater's folder.
    queue = os.geteuid() == 0
    if args.action == 'status':
        if deploy.managed(destination):
            state, _ = compose_registration.status(path, home)
            messages.say('Extension version:', deploy.version(destination))
            messages.say('Compose registration:', state, '·', path)
            common.run(*cmd, 'ps', name)
        else:
            messages.say('No installer-managed Docker extension.')
        return
    project = args.project_name
    if args.action == 'uninstall':
        common.require(deploy.managed(destination), 'No installer-managed Docker extension.')
        image, prior, _ = docker_preflight(cmd, name, service, path, home)
        before = path.read_bytes()
        report.stage('remove')
        report.touched()
        changed = compose_registration.unregister(path, name, home, project)
        try:
            recreate(cmd, name)
            check_http(cmd, name, False)
        except BaseException:
            if changed:
                compose_registration.write(path, before.decode())
            rollback = cmd + (['-f', str(override)] if prior == 'override' else [])
            recreate(rollback, name, wait=False)
            raise
        retire_override(home)
        print(
            lang.t('已从 Compose 文件注销扩展。', 'Extension unregistered from the Compose file.')
        )
        return
    common.require(args.action != 'upgrade' or deploy.managed(destination), 'Install first.')
    common.require(
        not destination.exists() or deploy.managed(destination),
        'Unmanaged extension directory exists.',
    )
    common.require(
        not override.exists()
        or (deploy.managed(destination) and managed_override(override, destination, name)),
        'Unmanaged or modified Compose override exists; preserve it for manual integration.',
    )
    keep = deploy.keep_backups(getattr(args, 'keep_backups', None))
    image, prior, (uid, gid) = docker_preflight(cmd, name, service, path, home)
    registered, _ = compose_registration.status(path, home)
    common.require(
        registered != 'edited',
        'The CAPTCHA Plus mounts in ' + str(path) + ' were edited; restore or remove them first',
    )
    if registered == 'absent':
        compose_registration.writable(path)
        try:
            if not standalone.is_record(path):
                compose_registration.locate(path.read_bytes().decode(), name)
        except compose_registration.Unsupported as exc:
            raise common.InstallError(
                str(exc) + '. ' + manual_registration(path, name, home, queue)
            ) from None
    report.stage('prepare')
    stage = deploy.stage_release(
        destination,
        deploy.ref_for(args.version),
        docker_image=image,
        tianai=args.tianai,
        previous=destination if deploy.managed(destination) else None,
    )
    (stage / 'docker-config.js').write_text(docker_config())
    home.mkdir(parents=True, exist_ok=True)
    before = path.read_bytes()
    state_file = home / compose_registration.STATE
    state_before = state_file.read_bytes() if state_file.exists() else None
    backup = None
    swapped = False
    report.stage('switch')
    report.touched()
    try:
        backup = deploy.activate(stage, destination)
        swapped = True
        prepare_home(home, uid, gid, queue)
        docker_host.write_host_file(
            home, 'deployment.json', docker_host.deployment_json(path, name), gid
        )
        compose_registration.register(path, name, home, project, queue)
        common.run(*cmd, 'config', '--quiet')
        recreate(cmd, name)
        report.stage('verify')
        check_http(cmd, name, True)
        # What Docker actually created: from this Compose file, with every
        # CAPTCHA Plus mount (a stale or second Compose file is a failure).
        info = docker_host.inspect(docker_host.container_id(cmd, name))
        docker_host.verify_created(info, path, home)
        docker_host.write_environment(path, home, info, gid)
        common.run(
            *cmd,
            'exec',
            '-T',
            name,
            'node',
            '-e',
            "const p=require('/opt/electerm-captcha-plus/package.json'); console.log('Extension version:',p.version)",
        )
        deploy.mark_healthy(destination)
    except BaseException:
        if swapped:
            deploy.restore(destination, backup)
            if path.read_bytes() != before:
                compose_registration.write(path, before.decode())
            if state_before is None:
                state_file.unlink(missing_ok=True)
            else:
                state_file.write_bytes(state_before)
            if prior:
                rollback = cmd + (['-f', str(override)] if prior == 'override' else [])
                recreate(rollback, name, wait=False)
            else:
                common.run(*cmd, 'rm', '-s', '-f', name)
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    retire_override(home)
    # For the automatic backup made before this run (manager/backups.py).
    args.retired = backup
    args.healthy = True
    if backup:
        print(lang.t('旧版本保留在：', 'Previous extension retained at: ') + str(backup))
    deploy.prune_extension_backups(destination, keep)
    if standalone.is_record(path):
        print(
            lang.t(
                f'CAPTCHA Plus 已成为容器 {path.parent.name} 的一部分；需要修改容器选项或镜像时，用 docker run 重新创建，'
                '宿主代理会把 CAPTCHA Plus 加入新容器。',
                f'CAPTCHA Plus is part of container {path.parent.name}; to change its options or image, run it '
                'again with docker run: the host agent adds CAPTCHA Plus to the new container.',
            )
        )
        return
    print(
        lang.t(
            f'CAPTCHA Plus 已注册在 {path}（BEGIN/END Electerm Web CAPTCHA Plus 注释之间）：编辑该文件时请保留这些行。',
            f'CAPTCHA Plus is registered in {path} (between its BEGIN/END Electerm Web CAPTCHA Plus comments): '
            'keep those lines when editing the file.',
        )
    )
