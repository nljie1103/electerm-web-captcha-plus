"""The deployment chooser and status show what tells deployments apart.

Type and path, Compose project and service (or the systemd unit), the
container, the backend address, the installed CAPTCHA Plus version, every
HTTPS domain in front of the deployment and its state. A deployment with
several domains is one entry; separate deployments stay separate; facts
that cannot be read are shown as unknown without breaking the list.
"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

import manage_cli  # noqa: E402
import quick_install  # noqa: E402
import tui  # noqa: E402
from manager import command, inventory, listeners, nginx_sites, overview, status  # noqa: E402


class En:
    lang = 'en'
    tty = None

    def t(self, zh, en):
        return en

    def paint(self, _color, text):
        return text


class Zh(En):
    lang = 'zh'

    def t(self, zh, en):
        return zh


def container(port='15577', state='running', name='a-electerm-web-1', ports=None, **more):
    """docker inspect of a service that listens on 5577 inside its container."""
    bindings = ports or [{'HostIp': '127.0.0.1', 'HostPort': port}]
    return {
        'Id': '0123456789abcdef',
        'Name': '/' + name,
        'State': {'Status': state},
        'Config': {'Env': ['PORT=5577']},
        'HostConfig': {'PortBindings': {'5577/tcp': bindings}},
        'NetworkSettings': {'Ports': {'5577/tcp': bindings} if state == 'running' else {}},
        'Mounts': [],
        **more,
    }


class Fake:
    """A deployment as Target describes it, without Docker or systemd."""

    standalone = False
    home = Path('/srv/a/.captcha-plus-electerm-web')

    def __init__(
        self,
        kind='docker',
        path='/srv/a/compose.yaml',
        service='electerm-web',
        unit=None,
        info=None,
    ):
        self.kind, self.path, self.unit = kind, Path(path), unit
        self.service, self.project = service, 'a' if kind == 'docker' else None
        self.version, self.status, self.info = '0.16.1', 'running', info

    def container(self):
        return self.info

    def installed(self):
        return self.version

    def registered(self):
        return bool(self.version)

    def state(self):
        return self.status

    def listener(self, info=None):
        return ('127.0.0.1', 15577, '')

    def answers(self, listener=None):
        return 'loaded'


@contextlib.contextmanager
def patches(*managers):
    with contextlib.ExitStack() as stack:
        for manager in managers:
            stack.enter_context(manager)
        yield


class Facts(unittest.TestCase):
    def read(self, target, sites=None, recorded=(), nginx='running', listening=()):
        """overview.read with what this host's Nginx and sockets would say.
        asked: the ports at which a site that proxies to 127.0.0.1 reaches it."""
        self.asked = []

        def found(reaches):
            ports = (80, 5577, 6000, 15577)
            self.asked += [port for port in ports if reaches('127.0.0.1', port)]
            return sites if sites is None else {'others': [], **sites}

        def sockets(port):
            return [listeners.Socket(address, 1, 1) for address in listening]

        with patches(
            patch.object(nginx_sites, 'sites', found),
            patch.object(nginx_sites, 'recorded', lambda target: list(recorded)),
            patch.object(nginx_sites, 'presence', lambda: {'state': nginx}),
            patch.object(overview.docker_host, 'registration', lambda info, home: 'extension'),
            patch.object(listeners, 'sockets', sockets),
            patch.object(status, 'PANEL_ROOTS', ()),
        ):
            return overview.read(target)

    def first(self, item, ui=None):
        return dict(overview.headline(ui or En(), item))

    def test_the_five_things_people_know_a_deployment_by_come_first(self):
        item = self.read(Fake(info=container()), {'names': ['a.example.com', 'b.example.com']})
        self.assertEqual(self.asked, [15577])
        text = overview.label(En(), item)
        for line, words in zip(
            text.split('\n'),
            (
                'Domains         a.example.com, b.example.com',
                '   Deployment      Docker Compose',
                '   Backend         127.0.0.1:15577',
                '   Service         Running',
                '   Extension       Loaded',
                '   Path            /srv/a/compose.yaml',
                '   Container       a-electerm-web-1 (0123456789ab); service electerm-web; project a',
                '   CAPTCHA Plus    v0.16.1',
            ),
        ):
            self.assertEqual(line, words)
        text = overview.label(Zh(), item)
        for words in (
            '当前域名        a.example.com、b.example.com',
            '部署方式        Docker Compose',
            '后端地址        127.0.0.1:15577',
            '服务状态        运行中',
            '扩展状态        已加载',
        ):
            self.assertIn(words, text)
        # Several domains are one deployment; its port in the container is not its address.
        self.assertEqual(text.count('a.example.com'), 1)
        self.assertNotIn('5577 ', text.replace('15577', ''))
        self.assertEqual(
            overview.short(En(), item),
            'Current deployment: a.example.com and 1 more · Docker Compose · 127.0.0.1:15577 · a-electerm-web-1',
        )

    def test_the_address_is_the_hosts_and_says_what_it_is(self):
        both = [{'HostIp': '0.0.0.0', 'HostPort': '15577'}, {'HostIp': '::', 'HostPort': '15577'}]
        for info, words, port in (
            (container(ports=both), '0.0.0.0:15577 (every interface), [::]:15577 (every interface)', 15577),
            (container(ports=[{'HostIp': '192.0.2.7', 'HostPort': '80'}, both[1]]), '192.0.2.7:80, [::]:15577 (every interface)', None),
            (container(ports=[{'HostIp': '::1', 'HostPort': '15577'}]), '[::1]:15577', None),
            (container(state='exited'), '127.0.0.1:15577 (configured; the service is not running)', 15577),
            (container(HostConfig={}, NetworkSettings={}), 'not published on this host (container port 5577)', None),
            (None, 'unknown (cannot be read)', None),
        ):  # fmt: skip
            item = self.read(Fake(info=info), {'names': []})
            self.assertEqual(self.first(item)['Backend'], words)
            self.assertEqual(self.asked, [port] if port else [])
        host = container(HostConfig={'NetworkMode': 'host'})
        item = self.read(Fake(info=host), {'names': []}, listening=['127.0.0.1', '::'])
        self.assertEqual(
            self.first(item)['Backend'],
            '[::]:5577 (every interface) (recognized by its configured address; the process cannot be looked at)',
        )

    def test_a_source_host_is_where_it_really_listens(self):
        fake = Fake('source', '/srv/web', service=None, unit='electerm-web.service')
        for config, found, running, words, port in (
            (('127.0.0.1', 6000, ''), ['127.0.0.1'], 'active', '127.0.0.1:6000', [6000]),
            (('localhost', 6000, ''), [], 'active', 'localhost:6000 (configured; nothing listens there now)', [6000]),
            (('', 6000, ''), ['::'], 'active', '[::]:6000 (every interface)', [6000]),
            (('0.0.0.0', 6000, ''), ['0.0.0.0'], 'active', '0.0.0.0:6000 (every interface)', [6000]),
            # Something else has the port of a stopped service.
            (('', 6000, ''), ['0.0.0.0'], 'inactive', '[::]:6000 (every interface) (configured; the service is not running, and another program listens there)', []),
        ):  # fmt: skip
            fake.status = running
            # Its unit's only process holds every socket there is.
            with patch.object(overview.systemd, 'source_listen', lambda path, unit: config), patch.object(listeners, 'of_unit', lambda unit, command: {1}), patch.object(listeners, 'held', lambda pids: ({1}, True)):  # noqa: B023  # fmt: skip
                item = self.read(fake, {'names': ['web.example.com']}, listening=found)
            self.assertEqual(self.first(item)['Backend'], words)
            self.assertEqual(self.asked, port)
        self.assertIn(
            'unknown (another program listens on its address', self.first(item)['Domains']
        )
        text = overview.label(En(), item)
        self.assertIn('Deployment      Source code', text)
        self.assertIn('systemd         electerm-web.service', text)

    def test_domains_say_where_they_are_known_from(self):
        fake = Fake(info=container())
        for sites, recorded, nginx, words in (
            (None, [], 'running', 'unknown (the Nginx configuration cannot be read, and the deployment has no record)'),
            (None, ['a.example', 'b.example'], 'running', 'a.example, b.example (as recorded in the deployment; the Nginx configuration cannot be read)'),
            (None, ['a.example'], 'absent', 'a.example (as recorded in the deployment; no Nginx on this host)'),
            ({'names': []}, [], 'running', 'none (no HTTPS site proxies to it)'),
            ({'names': ['a.example']}, ['a.example'], 'running', 'a.example'),
            ({'names': ['a.example']}, ['old.example'], 'running', 'a.example; recorded as well: old.example (not in Nginx)'),
        ):  # fmt: skip
            item = self.read(fake, sites, recorded, nginx)
            self.assertEqual(self.first(item)['Domains'], words)
        miss = {'kind': 'http-only', 'names': ['plain.example'], 'place': '/x:1', 'directive': 'x'}
        text = self.first(self.read(fake, {'names': [], 'others': [miss]}))['Domains']
        self.assertIn('none (no HTTPS site proxies to it); sites the repair cannot handle: ', text)
        self.assertIn('plain.example (HTTP only)', text)
        item = self.read(Fake(info=container(HostConfig={}, NetworkSettings={})))
        self.assertIn('no local port Nginx could proxy to', self.first(item)['Domains'])

    def test_what_cannot_be_read_hides_nothing_else(self):
        fake = Fake()
        fake.version, fake.status = None, 'unknown'
        fake.listener = lambda info=None: None
        lines = overview.label(En(), self.read(fake)).split('\n')
        self.assertEqual(len(lines), 8, lines)
        for words in (
            'Backend         unknown (cannot be read)',
            'Service         Unknown',
            'Extension       Not installed',
            'Path            /srv/a/compose.yaml',
            'Container       none; service electerm-web; project a',
            'CAPTCHA Plus    not installed',
        ):
            self.assertIn(words, [line.strip() for line in lines])
        with patch.object(tui.overview, 'read', side_effect=OSError):
            self.assertEqual(
                tui.deployment_label(En(), 'docker', '/srv/a.yaml', None, 'electerm-web'),
                'Docker Compose: /srv/a.yaml · electerm-web',
            )

    def test_a_container_without_captcha_plus_is_said_to_be_so(self):
        with patch.object(overview.docker_host, 'registration', lambda info, home: 'base'):
            fake = Fake(info=container())
            with patches(
                patch.object(nginx_sites, 'sites', lambda reaches: None),
                patch.object(nginx_sites, 'recorded', lambda target: []),
            ):
                item = overview.read(fake)
        self.assertEqual(self.first(item)['Extension'], 'Not loaded: password-only sign-in')
        fake.version = None
        fake.installed = lambda: '0.16.0'
        text = self.first(self.read(fake))['Extension']
        self.assertEqual(text, 'Not installed (files and data of v0.16.0 are kept)')

    def test_a_docker_run_container_is_no_compose_project(self):
        with tempfile.TemporaryDirectory() as work:
            record = Path(work) / 'electerm-solo' / 'container.json'
            target = Fake(path=record, info=container(name='electerm-solo'))
            target.standalone, target.project, target.version = True, 'standalone-electerm-solo', None  # fmt: skip
            text = overview.label(En(), self.read(target))
            self.assertIn('Deployment      Standalone Docker container', text)
            self.assertIn('Container       electerm-solo (0123456789ab)', text)
            self.assertIn('Record          none', text)
            for word in ('Compose', 'standalone-', 'container.json'):
                self.assertNotIn(word, text)
            # Installed: its record exists and is named, still no project.
            record.parent.mkdir()
            record.write_text('{}')
            text = overview.label(En(), self.read(target))
            self.assertIn('Record          ' + str(record), text)
            self.assertNotIn('Compose', text)
        entry = inventory.Entry('docker', record, None, 'electerm-web')
        self.assertEqual(
            manage_cli.describe(En(), entry), 'Docker container (docker run): electerm-solo'
        )

    def test_long_values_and_narrow_terminals_keep_their_columns(self):
        names = [f'very-long-name-{i}.example.com' for i in range(4)]
        item = self.read(Fake(info=container()), {'names': names})
        for room in (40, 60, 100, 300):
            with patch.object(overview, 'columns', lambda: room):  # noqa: B023
                lines = overview.aligned(overview.headline(Zh(), item))
            self.assertEqual(sum(line.startswith('当前域名') for line in lines), 1)
            left = overview.width('当前域名') + 4
            for name in names:
                (line,) = [line for line in lines if name in line]
                self.assertTrue(line.startswith(('当前域名    ', ' ' * left)), line)
            if room >= 60:
                self.assertLessEqual(max(map(overview.width, lines)), room)
        self.assertEqual(len(overview.aligned([('a', 'b')])), 1)


class Listing(unittest.TestCase):
    """What was recorded and what is found, as one list."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        p = patch.object(command, 'STATE', self.root / 'state')
        p.start()
        self.addCleanup(p.stop)

    def file(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('services: {}\n')
        return path

    def listed(self, *found, records=()):
        command.save([command.entry(kind, path, self.root / 'x', service, None, unit) for kind, path, service, unit in records])  # fmt: skip
        with patch.object(inventory, '_found', lambda: list(found)):
            entries, gone = inventory.listed()
        return [(e.path.name, e.name, e.recorded) for e in entries], [e.path.name for e in gone]

    def test_records_and_discovery_are_reconciled(self):
        a, b = self.file('a/a.yaml'), self.file('b/b.yaml')
        for found, records, expected in (
            # Two services of a file, one of them recorded.
            ([('docker', a, ['web', 'two'])], [('docker', a, 'web', None)], [('a.yaml', 'two', False), ('a.yaml', 'web', True)]),
            # A record from before services were kept belongs to the only one.
            ([('docker', a, ['web'])], [('docker', a, None, None)], [('a.yaml', 'web', True)]),
            # Docker is stopped: what is recorded is still there.
            ([], [('docker', a, 'web', None)], [('a.yaml', 'web', True)]),
            ([('docker', a, [None])], [('docker', a, 'web', None)], [('a.yaml', 'web', True)]),
            # A source host with two units is two services.
            ([('source', b.parent, ['x.service', 'y.service'])], [('source', b.parent, None, 'y.service')], [('b', 'x.service', False), ('b', 'y.service', True)]),
            # Started by a wrapper that detection does not recognize.
            ([('source', b.parent, [None])], [('source', b.parent, None, 'y.service')], [('b', 'y.service', True)]),
        ):  # fmt: skip
            self.assertEqual(self.listed(*found, records=records), (expected, []))

    def test_the_order_is_that_of_the_instances(self):
        a, b = self.file('a/a.yaml'), self.file('b/b.yaml')
        both = [('docker', b, 'web', None), ('source', a.parent, None, 'z.service'), ('docker', a, 'web', None)]  # fmt: skip
        first = self.listed(records=both)
        self.assertEqual(first, self.listed(records=both[::-1]))
        self.assertEqual([name for name, _, _ in first[0]], ['a.yaml', 'b.yaml', 'a'])

    def test_a_missing_file_is_told_and_takes_no_number(self):
        a = self.file('a/a.yaml')
        records = [('docker', self.root / 'gone' / 'g.yaml', 'web', None), ('docker', a, 'web', None)]  # fmt: skip
        self.assertEqual(self.listed(records=records), ([('a.yaml', 'web', True)], ['g.yaml']))


class Chooser(unittest.TestCase):
    def test_installer_chooser_lists_the_facts_and_falls_back_to_the_path(self):
        out = io.StringIO()
        tty = type('T', (), {'write': out.write, 'flush': lambda self: None})()
        paths = [Path('/srv/one.yaml'), Path('/srv/two.yaml')]
        item = Facts().read(Fake(info=container()), {'names': ['a.example']})
        for read, choice, words in (
            (lambda target: item, '2', '15577'),
            (lambda target: (_ for _ in ()).throw(OSError()), '1', '1. Docker Compose: /srv/one.yaml'),
        ):  # fmt: skip
            out.truncate(0)
            with patches(
                patch.object(tui.overview, 'read', read),
                patch.object(tui, 'Target', lambda *args: None),
                patch.object(quick_install, 'ask', lambda tty, prompt, default=None: choice),  # noqa: B023
            ):
                chosen = quick_install.choose_path(tty, paths, 'Compose file', 'docker')
            self.assertEqual(chosen, paths[int(choice) - 1])
            self.assertIn(words, out.getvalue())


class Identity(unittest.TestCase):
    """One record per deployment: never one per spelling of its path or per domain."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        p = patch.object(command, 'STATE', self.root / 'state')
        p.start()
        self.addCleanup(p.stop)

    def test_a_file_recorded_under_a_link_and_its_real_path_is_one_deployment(self):
        real = self.root / 'srv'
        real.mkdir()
        (real / 'compose.yaml').write_text('services: {}\n')
        (self.root / 'link').symlink_to(real)
        old, new = self.root / 'old', self.root / 'new'
        command.save(
            [
                {
                    **command.entry('docker', real / 'compose.yaml', old, 'electerm-web'),
                    'path': str(self.root / 'link' / 'compose.yaml'),
                },
                command.entry('docker', real / 'compose.yaml', new, 'electerm-web'),
            ]
        )
        entries = command.load()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['path'], str((real / 'compose.yaml').resolve()))
        self.assertEqual(entries[0]['destination'], str(new))

    def test_separate_deployments_and_missing_files_are_kept(self):
        records = [
            command.entry('docker', self.root / 'one.yaml', self.root / 'a', 'electerm-web'),
            command.entry('docker', self.root / 'one.yaml', self.root / 'b', 'electerm-web-2'),
            command.entry(
                'docker', self.root / 'gone' / 'two.yaml', self.root / 'b', 'electerm-web'
            ),
        ]
        command.save(records)
        self.assertEqual(len(command.load()), 3)


if __name__ == '__main__':
    unittest.main()
