"""A host with several deployments, for tests that run the real programs.

`electerm-captcha` (scripts/manage_cli.py), the menu and install.sh run as they
are, as separate processes, with or without a terminal. The settings stores
and the extension's own scripts are real as well. Only what would need a
machine of its own is replaced: `docker`, `systemctl` and `sudo` are
fake_programs.py, answering from a description of the host (world.json), and
one small web server per deployment answers as its service would, with the
CAPTCHAs the settings held when the service was last started.
"""

import contextlib
import http.server
import json
import os
import pty
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from fake_programs import ROOT, load, started, store

sys.path.insert(0, str(ROOT / 'scripts'))
KEYS = {
    'TURNSTILE_SITE_KEY': 'fixture-site',
    'TURNSTILE_SECRET_KEY': 'never-shown-turnstile',
    'TURNSTILE_HOSTNAME': 'login.example.com',
    'HCAPTCHA_SITE_KEY': '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0',
    'HCAPTCHA_SECRET_KEY': 'never-shown-hcaptcha-secret',
    'GEETEST_ID': 'fixture-geetest',
    'GEETEST_KEY': 'never-shown-geetest',
}


# The installer's own loops ask a service again every second for up to half a
# minute. What a stand-in answers changes only when a program tells it to, so the
# time in between passes at once: the same questions, in the same order, until
# the same deadline. Anything shorter is waited for as it is.
CLOCK = """import time


def quick(real=time.monotonic, wait=time.sleep, ahead=[0.0]):
    def sleep(seconds):
        if seconds < 1:
            wait(seconds)
        else:
            ahead[0] += seconds

    time.monotonic, time.sleep = lambda: real() + ahead[0], sleep


quick()
"""
# Replaces manager.environment.builtin() in every program of the host.
PANEL = """import importlib.util
import sys


class Panel:
    def find_spec(self, name, path, target=None):
        if name != 'manager.environment':
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        load = spec.loader.exec_module

        def exec_module(module):
            load(module)
            module.builtin = lambda path=None: ({marker!r}, {roots!r})

        spec.loader.exec_module = exec_module
        return spec


sys.meta_path.insert(0, Panel())
"""


class Service(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.answer(401 if '/captcha-settings/' in self.path else 200, {})

    def do_POST(self):
        self.rfile.read(int(self.headers['Content-Length']))
        world = self.server.world
        data = load(world)
        status = 503 if 'page' in data.get('fail', ()) else 200
        types = (Path(world).parent / 'loaded' / self.server.key).read_text()
        types = data.get('page') or types
        self.answer(status, {'challenges': [{'type': t, 'id': t} for t in types.split(',')]})

    def answer(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Host:
    def __init__(self, case, quick=True):
        """quick=False: every wait takes its time, for a test about time."""
        self.clock = CLOCK if quick else ''
        work = tempfile.TemporaryDirectory()
        case.addCleanup(work.cleanup)
        self.case = case
        self.root = Path(work.name).resolve()
        self.servers = {}
        self.world = self.root / 'world.json'
        self.save({'compose': {}, 'units': {}})
        programs = self.root / 'bin'
        programs.mkdir()
        for name in ('docker', 'systemctl', 'sudo'):
            (programs / name).write_text(
                f'#!{sys.executable} -S\nimport sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n'
                'import fake_programs\nsys.exit(fake_programs.program())\n'
            )
            (programs / name).chmod(0o755)
        (self.root / 'home' / '.config' / 'electerm-captcha-plus').mkdir(parents=True)
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith('CAPTCHA_PLUS')},
            'PATH': f'{programs}{os.pathsep}{os.environ["PATH"]}',
            'HOME': str(self.root / 'home'),
            'FAKE_WORLD': str(self.world),
            'FAKE_ROOT': str(ROOT),
            'LANG': 'C.UTF-8',
            'COLUMNS': '100',
            'NO_COLOR': '1',
            'PYTHONPATH': str(self.customized()),
        }

    def customized(self, more=''):
        """What Python runs first in every program of this host."""
        folder = self.root / 'site'
        folder.mkdir(exist_ok=True)
        (folder / 'sitecustomize.py').write_text(self.clock + more)
        return folder

    def save(self, data):
        self.world.write_text(json.dumps(data))

    @contextlib.contextmanager
    def changed(self):
        data = load(self.world)
        yield data
        self.save(data)

    def fail(self, *steps, page=None):
        with self.changed() as data:
            data.update(fail=list(steps), seen={}, page=page)

    # Deployments

    def serve(self, key, address='127.0.0.1', port=0):
        server = http.server.ThreadingHTTPServer((address, port), Service)
        self.servers[key] = server
        server.key, server.world = key, self.world
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.case.addCleanup(server.server_close)
        self.case.addCleanup(server.shutdown)
        return server.server_address[1]

    def extension(self, folder):
        """The installed copy, as far as this host's own programs read it."""
        for name in ('scripts/login-captcha.js', 'scripts/inspect-settings.js', 'package.json'):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text((ROOT / name).read_text())
        for name in (
            'captcha',
            'failure-log.js',
            'limits',
            'login',
            'node_modules',
            'runtime',
            'settings',
        ):
            (folder / name).symlink_to(ROOT / name)
        (folder / '.captcha-plus-managed').write_text('fixture\n')

    def compose(self, folder, services, captcha='turnstile,hcaptcha', origin=None, installed=True):
        """A Compose file with these services; {name: settings store}. The
        first one has CAPTCHA Plus: the installer supports one per file."""
        from manager import compose_registration

        path = self.root / folder / 'compose.yaml'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'services: {}\n'
            + ''.join(
                compose_registration.block(path.parent / ('.captcha-plus-' + name), '', False)
                for name in services[:1]
                if installed
            )
        )
        out, described = {}, {}
        for service in services:
            name = f'{folder}-{service}-1'
            data = path.parent / ('data-' + service)
            settings = data / 'captcha-plus'
            data.mkdir()
            store(settings, {'CAPTCHA_TYPE': captcha, **KEYS})
            has = installed and service == services[0]
            if has:
                self.extension(path.parent / ('.captcha-plus-' + service) / 'extension')
            port = self.serve(name)
            started(self.world, name, data)
            described[service] = {
                'image': 'zxdong262/electerm-web:latest',
                'id': os.urandom(4).hex(),
                'name': name,
                'state': 'running',
                'port': 5577,
                'ports': [['127.0.0.1', port]],
                'data': str(data),
                'installed': has,
                'env': [f'PUBLIC_ORIGIN=https://{origin}'] if origin else [],
            }
            out[service] = settings
        with self.changed() as world:
            world['compose'][str(path)] = {'project': folder, 'services': described}
        return path, out

    def source(self, folder, unit, captcha='turnstile,hcaptcha', origin=None, address='127.0.0.1', port=0):  # fmt: skip
        path = self.root / folder
        for name, text in (
            ('package.json', '{"name": "electerm-web", "version": "6.8.6"}'),
            ('src/app/lib/browser-auth.js', ''),
            ('src/app/lib/extensions.js', 'getLoginExtension'),
            ('src/app/app.js', ''),
            ('config.js', ''),
        ):
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text)
        port = self.serve(unit, address, port)
        settings = path / 'data' / 'captcha-plus'
        settings.parent.mkdir()
        store(settings, {'CAPTCHA_TYPE': captcha, **KEYS})
        env = f'PORT={port}\nHOST={address}\nENABLE_AUTH=1\nSERVER_PASS=fixture-only\n'
        (path / '.env').write_text(env + (f'PUBLIC_ORIGIN=https://{origin}\n' if origin else ''))
        self.extension(path.parent / 'electerm-web-captcha-plus-installed')
        with self.changed() as world:
            world['units'][unit] = {
                'cwd': str(path),
                'start': f'/usr/bin/node {path}/src/app/app.js',
                'state': 'active',
                'data': str(path / 'data'),
            }
        started(self.world, unit, path / 'data')
        return path, settings

    def record(self, kind, path, service=None, unit=None):
        """What the installer writes after an installation."""
        folder = self.root / 'home' / '.local' / 'state' / 'electerm-captcha-plus'
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / 'installations.json'
        entries = json.loads(file.read_text())['installations'] if file.exists() else []
        destination = Path(path).parent / (f'.captcha-plus-{service}/extension' if kind == 'docker' else 'electerm-web-captcha-plus-installed')  # fmt: skip
        entries.append({'kind': kind, 'path': str(path), 'service': service, 'project': None, 'unit': unit, 'destination': str(destination)})  # fmt: skip
        file.write_text(json.dumps({'installations': entries}))

    def calls(self):
        file = self.root / 'calls'
        text = file.read_text().split('\n')[:-1] if file.exists() else []
        file.write_text('')
        return text

    def commands(self):
        """Every docker and systemctl command since the last call."""
        file = self.root / 'programs'
        found = (
            [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
        )
        file.unlink(missing_ok=True)
        return found

    def loaded(self, name):
        return (self.root / 'loaded' / name).read_text()

    def panel(self, *roots):
        """BaoTa is installed on this host and resets these directories. The
        programs run as they are; only the panel's own place is another one."""
        jobs = self.root / 'panel' / 'class' / 'jobs.py'
        jobs.parent.mkdir(parents=True, exist_ok=True)
        jobs.write_text('# not read any further\n')
        self.customized(PANEL.format(marker=str(jobs), roots=[str(r) for r in roots]))

    # Running the command

    def run(self, *args, stdin='', program='scripts/manage_cli.py', cwd=None):
        """Without a terminal: (exit code, output)."""
        done = subprocess.run(
            [sys.executable, str(ROOT / program), *args],
            input=stdin, capture_output=True, text=True, env=self.env, timeout=120, start_new_session=True,
            cwd=cwd or self.root,
        )  # fmt: skip
        return done.returncode, done.stdout + done.stderr

    def terminal(self, *args, answers=(), program='scripts/manage_cli.py', before=None, cwd=None):
        """At a terminal of its own: (exit code, transcript). Each answer is
        typed when a new prompt is waiting; before(n) runs before the nth."""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(cwd or self.root)
            os.execvpe(sys.executable, [sys.executable, str(ROOT / program), *args], self.env)
        answers, text, typed, deadline = list(answers), '', 0, time.monotonic() + 120
        prompt = re.compile(r'(?:：|: |\(y/N\): )$')
        while time.monotonic() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.4)
            if ready:
                try:
                    data = os.read(fd, 65536)
                except OSError:
                    break
                if not data:
                    break
                text += data.decode('utf8', 'replace')
                continue
            if prompt.search(text) and len(text) > typed:
                if not answers:
                    os.write(fd, b'\x04')
                    typed = len(text)
                    continue
                if before:
                    before(len(answers))
                os.write(fd, (answers.pop(0) + '\n').encode())
                typed = len(text)
        os.close(fd)
        _, status = os.waitpid(pid, 0)
        self.left = answers
        return os.WEXITSTATUS(status) if os.WIFEXITED(status) else -1, text.replace('\r\n', '\n')
