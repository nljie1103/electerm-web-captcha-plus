"""`docker`, `systemctl` and `sudo` of the host in fake_host.py: they answer from
its description (world.json). A file of its own because every command starts
dozens of them.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get('FAKE_ROOT') or Path(__file__).resolve().parents[1])
MOUNT = '/opt/electerm-captcha-plus'
STORE = """
const { openSecurityStore } = await import(process.argv[1])
const store = openSecurityStore(process.argv[2])
const patch = JSON.parse(process.argv[3])
if (patch) store.save(store.read().revision, patch)
const { value, revision } = store.read()
console.log(JSON.stringify({ revision, value, change: store.captchaChange(), events: store.listAudit().map(e => e.event) }))
store.close()
"""


def load(world):
    return json.loads(Path(world).read_text())


def store(settings, patch=None):
    done = subprocess.run(
        ['node', '--no-warnings', '--input-type=module', '-e', STORE, str(ROOT / 'settings/store.js'), str(settings), json.dumps(patch)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return json.loads(done.stdout)


def failing(world, what):
    """Whether this step is to fail now; 'x:2' fails the second time only."""
    data = load(world)
    seen = data.setdefault('seen', {})
    seen[what] = seen.get(what, 0) + 1
    Path(world).write_text(json.dumps(data))
    return what in data.get('fail', ()) or f'{what}:{seen[what]}' in data.get('fail', ())


def started(world, name, data):
    """The service reads its settings, as the real one does at every start."""
    folder = Path(world).parent / 'loaded'
    folder.mkdir(exist_ok=True)
    value = store(Path(data) / 'captcha-plus')['value']
    (folder / name).write_text(value.get('CAPTCHA_TYPE', 'none'))
    with open(Path(world).parent / 'calls', 'a') as out:
        out.write('start ' + name + '\n')


def docker(world, args):
    data = load(world)
    services = {
        s['id']: {**s, 'file': path, 'project': c['project'], 'service': name}
        for path, c in data['compose'].items()
        for name, s in c['services'].items()
    }

    def info(s):
        home = Path(s['file']).parent / ('.captcha-plus-' + s['service'])
        mounts = [
            {'Type': 'bind', 'Source': str(source), 'Destination': target}
            for source, target in (
                (home / 'extension', MOUNT),
                (home / 'extension' / 'docker-config.js', '/app/electerm-web/config.js'),
                (home / 'host', '/opt/electerm-captcha-plus-host'),
            )
            if s.get('installed')
        ]
        ports = [{'HostIp': address, 'HostPort': str(port)} for address, port in s['ports']]
        running = s['state'] == 'running'
        return {
            'Id': s['id'] * 8,
            'Name': '/' + s['name'],
            'Image': 'sha256:' + 'a' * 64,
            'State': {'Status': s['state'], 'Running': running},
            'Config': {'Env': [f'PORT={s["port"]}', *s.get('env', [])], 'Image': s['image'], 'Labels': {}},
            'HostConfig': {'NetworkMode': 'default', 'PortBindings': {f'{s["port"]}/tcp': ports}},
            'NetworkSettings': {'Ports': {f'{s["port"]}/tcp': ports} if running and ports else {}},
            'Mounts': [*mounts, {'Type': 'volume', 'Source': s['data'], 'Destination': '/home/electerm/data'}],
        }  # fmt: skip

    def inside(s, command):
        """docker exec: the container's paths are the checkout and its data."""
        if s['state'] != 'running' or not command:
            return 1
        if command[0] == 'cat':
            print('{"version": "6.8.6"}')
            return 0
        lost = False
        command = [c.replace(MOUNT, str(ROOT)) if c.startswith(MOUNT) else c for c in command]
        if any(c.endswith('login-captcha.js') for c in command):
            action = command[command.index(next(c for c in command if c.endswith('.js'))) + 1]
            if failing(world, 'script-' + action):
                return 137
            lost = failing(world, 'lost-' + action)
        if any(c.endswith('inspect-settings.js') for c in command) and failing(world, 'summary'):
            return 137
        port = s['ports'][0][1] if s['ports'] else s['port']
        env = {**os.environ, 'DB_PATH': s['data'], 'PORT': str(port), 'ENABLE_AUTH': '1'}
        env.update(item.split('=', 1) for item in s.get('env', []))
        # Carried out, but whoever asked never hears of it.
        out = subprocess.DEVNULL if lost else None
        return (
            137
            if subprocess.run(['node', *command[1:]], env=env, stdout=out).returncode or lost
            else 0
        )

    if args[:2] == ['compose', 'ls']:
        print(json.dumps([{'Name': c['project'], 'ConfigFiles': path} for path, c in data['compose'].items()]))  # fmt: skip
        return 0
    if args[0] == 'compose':
        path = os.path.realpath(args[args.index('-f') + 1])
        found = data['compose'].get(path)
        if not found:
            return 1
        rest = args[args.index('-f') + 2 :]
        rest = rest[2:] if rest[0] == '-p' else rest
        verb, rest = rest[0], rest[1:]
        mine = {s['service']: s for s in services.values() if s['file'] == path}
        if verb == 'config':
            if '--images' in rest:
                print('\n'.join(s['image'] for s in mine.values()))
            elif '--quiet' not in rest:
                shown = {name: {'image': s['image']} for name, s in mine.items()}
                print(json.dumps({'name': found['project'], 'services': shown}))
            return 0
        names = [r for r in rest if r in mine]
        if verb == 'ps':
            print('\n'.join(s['id'] for n, s in mine.items() if not names or n in names))
            return 0
        if verb == 'exec':
            return inside(mine[rest[1]], rest[2:])
        for name in names:
            if verb == 'stop':
                continue
            if failing(world, 'restart'):
                return 1
            started(world, mine[name]['name'], mine[name]['data'])
        return 0
    if args[0] == 'inspect':
        s = next((s for s in services.values() if args[-1] in (s['id'], s['id'] * 8)), None)
        if not s:
            return 1
        # The one format the installer asks for is the state.
        print(s['state'] if '--format' in args else json.dumps([info(s)]))
        return 0
    if args[0] == 'exec':
        s = next(s for s in services.values() if args[1] == s['id'] * 8)
        return inside(s, args[2:])
    if args[0] == 'ps':
        if '--format' in args:
            return 0
        wanted = ' '.join(args)
        for s in services.values():
            if f'project={s["project"]} ' in wanted and wanted.endswith('service=' + s['service']):
                print(s['id'] * 8)
        return 0
    if args[0] == 'run':
        if failing(world, 'check'):
            return 1
        mounts = dict(
            reversed(re.search(r'src=([^,]+),dst=([^,]+)', a).groups()) for a in args if 'src=' in a
        )
        command = args[args.index('node') + 2 :]
        for inner, outer in mounts.items():
            command = [c.replace(inner, outer, 1) if c.startswith(inner) else c for c in command]
        return subprocess.run(['node', *command]).returncode
    return 1


def systemctl(world, args):
    data = load(world)
    units = data['units']
    if args[0] in ('list-unit-files', 'list-units'):
        print('\n'.join(name + ' enabled' for name in units))
        return 0
    if args[0] == 'show':
        if 'MainPID' in args:
            print('0')
            return 0
        for name in (a for a in args if a in units):
            unit = units[name]
            print(f'Id={name}\nLoadState=loaded\nWorkingDirectory={unit["cwd"]}\nUser=root')
            print(
                f'ExecStart={{ path=/usr/bin/node ; argv[]={unit["start"]} ; ignore_errors=no }}\n'
            )
        return 0
    unit = units.get(args[-1])
    if args[0] == 'is-active':
        state = unit['state'] if unit else 'inactive'
        if '--quiet' not in args:
            print(state)
        return 0 if state == 'active' else 3
    if args[0] == 'start' and unit:
        if failing(world, 'restart'):
            return 1
        started(world, args[-1], unit['data'])
    return 0


def program():
    world = os.environ['FAKE_WORLD']
    name, args = Path(sys.argv[0]).name, sys.argv[1:]
    if name == 'sudo':
        args = [a for a in args if a not in ('-n', '--')]
        if args[0].startswith('-'):
            return 0
        os.execvp(args[0], args)
    with open(Path(world).parent / 'programs', 'a') as out:
        out.write(json.dumps([name, *args]) + '\n')
    return {'docker': docker, 'systemctl': systemctl}[name](world, args)


if __name__ == '__main__':
    sys.exit(program())
