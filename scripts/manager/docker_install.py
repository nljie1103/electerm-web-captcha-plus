"""Install, upgrade and remove the extension in a Docker Compose deployment."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import common, deploy, host_compat

MOUNT = '/opt/electerm-captcha-plus'
DOCKER_HOST = host_compat.CONTAINER_HOST
DATA = '/home/electerm/data'


def compose_base(args):
    if args.compose_file:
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
    common.require(path.is_file(), 'Compose file not found.')
    cmd = ['docker', 'compose', '-f', str(path)]
    if args.project_name:
        cmd += ['-p', args.project_name]
    config = json.loads(common.run(*cmd, 'config', '--format', 'json', capture=True))
    services = config.get('services', {})
    eligible = [
        name
        for name, s in services.items()
        if re.fullmatch(
            r'(?:docker\.io/)?zxdong262/electerm-web(?::[^@ ]+|@sha256:[a-f0-9]+)?',
            s.get('image', ''),
        )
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


def docker_preflight(cmd, name, service, path, override):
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
        target = v.get('target', '') if isinstance(v, dict) else ''
        for reserved in (DOCKER_HOST + '/config.js', MOUNT, DATA + '/captcha-plus'):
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
    prior_mode = None
    if ids:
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
            'Container uses other Compose files; preserve them and integrate manually.',
        )
        prior_mode = 'extension' if len(files) == 2 else 'base'
        prior_cmd = cmd + (['-f', str(override)] if prior_mode == 'extension' else [])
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
    )
    common.run('docker', 'run', '--rm', '--entrypoint', 'sh', image, '-c', probe)
    return image, prior_mode


def compose_override(destination, name):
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
    print('HTTP startup probe passed.')


def docker(args):
    path, cmd, name, service = compose_base(args)
    home = path.parent / ('.captcha-plus-' + name)
    common.require(not home.is_symlink(), 'Refusing symlink installer paths.')
    if args.action == 'status':
        return docker_locked(args, path, cmd, name, service, home)
    with common.operation_lock(home / 'install.lock'):
        return docker_locked(args, path, cmd, name, service, home)


def docker_locked(args, path, cmd, name, service, home):
    destination = home / 'extension'
    override = home / 'compose.override.json'
    common.require(
        not home.is_symlink() and not destination.is_symlink() and not override.is_symlink(),
        'Refusing symlink installer paths.',
    )
    combined = cmd + ['-f', str(override)]
    if args.action == 'status':
        if deploy.managed(destination) and override.is_file():
            print('Extension version:', deploy.version(destination))
            print('Compose override:', override)
            common.run(*combined, 'ps', name)
        else:
            print('No installer-managed Docker extension.')
        return
    if args.action == 'uninstall':
        common.require(
            deploy.managed(destination) and override.is_file(),
            'No installer-managed Docker extension.',
        )
        common.require(
            json.loads(override.read_text()) == compose_override(destination, name),
            'Modified Compose override; preserve it for manual integration.',
        )
        # Recreate only the selected service from its original Compose configuration.
        docker_preflight(cmd, name, service, path, override)
        disabled = deploy.reserve_backup(home / 'compose.disabled.json')
        try:
            common.run(
                *cmd,
                'up',
                '-d',
                '--no-deps',
                '--pull',
                'never',
                '--force-recreate',
                '--wait',
                '--wait-timeout',
                '45',
                name,
            )
            check_http(cmd, name, False)
        except BaseException:
            common.run(
                *combined, 'up', '-d', '--no-deps', '--pull', 'never', '--force-recreate', name
            )
            raise
        override.rename(disabled)
        print('Extension unregistered; code, official data volume and security database retained.')
        return
    common.require(
        args.action != 'upgrade' or (deploy.managed(destination) and override.is_file()),
        'Install first.',
    )
    common.require(
        not destination.exists() or deploy.managed(destination),
        'Unmanaged extension directory exists.',
    )
    common.require(
        not override.exists()
        or (
            deploy.managed(destination)
            and json.loads(override.read_text()) == compose_override(destination, name)
        ),
        'Unmanaged or modified Compose override exists; preserve it for manual integration.',
    )
    keep = deploy.keep_backups(getattr(args, 'keep_backups', None))
    image, prior_mode = docker_preflight(cmd, name, service, path, override)
    common.require(
        not override.with_suffix('.tmp').exists(),
        'Stale override temporary file; inspect it before retrying.',
    )
    stage = deploy.stage_release(
        destination,
        deploy.ref_for(args.version),
        docker_image=image,
        tianai=args.tianai,
        previous=destination if deploy.managed(destination) else None,
    )
    (stage / 'docker-config.js').write_text(
        '// Managed by Electerm Web CAPTCHA Plus installer.\nimport { createExtension } from "file://'
        + MOUNT
        + '/index.js"\nexport const extensions = [createExtension()]\n'
    )
    home.mkdir(parents=True, exist_ok=True)
    old_override = override.read_bytes() if override.exists() else None
    backup = None
    swapped = False
    try:
        backup = deploy.activate(stage, destination)
        swapped = True
        temporary = override.with_suffix('.tmp')
        common.require(
            not temporary.exists(), 'Stale override temporary file; inspect it before retrying.'
        )
        with temporary.open('x') as handle:
            json.dump(compose_override(destination, name), handle, indent=2)
        temporary.replace(override)
        common.run(*combined, 'config', '--quiet')
        common.run(
            *combined,
            'up',
            '-d',
            '--no-deps',
            '--pull',
            'never',
            '--force-recreate',
            '--wait',
            '--wait-timeout',
            '45',
            name,
        )
        check_http(combined, name, True)
        common.run(
            *combined,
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
            override.with_suffix('.tmp').unlink(missing_ok=True)
            if old_override is None:
                override.unlink(missing_ok=True)
            else:
                override.write_bytes(old_override)
            rollback = combined if prior_mode == 'extension' else cmd
            if prior_mode:
                common.run(
                    *rollback, 'up', '-d', '--no-deps', '--pull', 'never', '--force-recreate', name
                )
            else:
                common.run(*cmd, 'rm', '-s', '-f', name)
        raise
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    if backup:
        print('Previous extension retained at:', backup)
    deploy.prune_extension_backups(destination, keep)
    print('Keep the generated Compose override for future docker compose commands:', override)
