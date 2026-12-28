"""The deployment chooser and status show what tells deployments apart.

Type and path, Compose project and service (or the systemd unit), the
container, the backend address, the installed CAPTCHA Plus version, every
HTTPS domain in front of the deployment and its state. A deployment with
several domains is one entry; separate deployments stay separate; facts
that cannot be read are shown as unknown without breaking the list.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))

import manage_cli  # noqa: E402
import quick_install  # noqa: E402
import tui  # noqa: E402
from manager import command, common, nginx_sites, overview  # noqa: E402


class En:
    lang = 'en'
    tty = None

    def t(self, zh, en):
        return en


class Zh(En):
    lang = 'zh'

    def t(self, zh, en):
        return zh


class Fake:
    """A deployment as tui.Target describes it, without Docker or systemd."""

    def __init__(
        self, kind='docker', path='/srv/a/compose.yaml', service='electerm-web', unit=None
    ):
        self.kind, self.path, self.unit = kind, Path(path), unit
        self.service, self.project = service, 'a' if kind == 'docker' else None
        self.version, self.status = '0.11.0', 'running'

    def compose_cmd(self):
        return ['docker', 'compose', '-f', str(self.path), '-p', self.project]

    def installed(self):
        return self.version

    def state(self):
        return self.status


def docker(container_id='0123456789abcdef', name='a-electerm-web-1', port='5577', state='running'):
    """A command runner answering `compose ps` and `docker inspect` for one container."""
    info = {
        'Id': container_id,
        'Name': '/' + name,
        'State': {'Status': state},
        'Config': {'Env': ['PORT=5577']},
        'NetworkSettings': {'Ports': {'5577/tcp': [{'HostIp': '127.0.0.1', 'HostPort': port}]}},
        'Mounts': [],
    }
    calls = []

    def run(*args, capture=False):
        calls.append(args)
        if 'ps' in args:
            return container_id + '\n'
        if args[:2] == ('docker', 'inspect'):
            return json.dumps([info])
        raise common.InstallError('unexpected ' + ' '.join(args))

    run.calls = calls
    return run


@contextlib.contextmanager
def patches(*managers):
    with contextlib.ExitStack() as stack:
        for manager in managers:
            stack.enter_context(manager)
        yield


def broken(*args, capture=False):
    raise common.InstallError('Cannot connect to the Docker daemon')


class Facts(unittest.TestCase):
    def test_every_field_of_a_docker_deployment_with_two_domains_is_one_entry(self):
        seen = []

        def domains(port):
            seen.append(port)
            return ['a.example.com', 'b.example.com']

        with patch.object(overview.docker_host, 'registration', lambda info, home: 'extension'):
            item = overview.facts(Fake(), run=docker(), domains=domains)
        self.assertEqual(seen, [5577])
        text = overview.label(En(), item)
        first, *rest = text.split('\n')
        self.assertEqual(first, 'Docker Compose: /srv/a/compose.yaml')
        for expected in (
            'Compose project: a, service: electerm-web',
            'Container: a-electerm-web-1 (0123456789ab), running',
            'Backend: 127.0.0.1:5577',
            'CAPTCHA Plus: v0.11.0',
            'Domains: a.example.com, b.example.com',
            'State: running',
        ):
            self.assertIn(expected, [line.strip() for line in rest], text)
        self.assertEqual(text.count('a.example.com'), 1)

    def test_a_container_running_without_captcha_plus_is_flagged(self):
        item = overview.facts(Fake(), run=docker(), domains=lambda port: [])
        self.assertIn(
            'State: running; the container does not load CAPTCHA Plus', overview.label(En(), item)
        )

    def test_chinese_labels(self):
        item = overview.facts(Fake(), run=docker(), domains=lambda port: ['a.example.com'])
        text = overview.label(Zh(), item)
        for expected in (
            'Compose 项目：a，服务：electerm-web',
            '容器：',
            '后端地址：127.0.0.1:5577',
            '域名：a.example.com',
            '状态：运行中',
        ):
            self.assertIn(expected, text)

    def test_a_docker_run_container_is_no_compose_project(self):
        with tempfile.TemporaryDirectory() as work:
            record = Path(work) / 'electerm-solo' / 'container.json'
            target = Fake(path=record)
            target.project = 'standalone-electerm-solo'
            target.version = None
            run = docker(name='electerm-solo')
            item = overview.facts(target, run=run, domains=lambda port: [])
            text = overview.label(En(), item)
            self.assertIn('Docker container (docker run): electerm-solo', text)
            self.assertIn('Installation record: none', text)
            for word in ('Compose', 'standalone-', 'container.json'):
                self.assertNotIn(word, text)
            self.assertIn(
                '独立 Docker 容器（docker run）：electerm-solo', overview.label(Zh(), item)
            )
            # Installed: its record exists and is named, still no project.
            record.parent.mkdir()
            record.write_text('{}')
            text = overview.label(En(), item)
            self.assertIn('Installation record: ' + str(record), text)
            self.assertNotIn('Compose', text)
        # Also where only the path is known.
        with patch.object(tui, 'deployment_facts', side_effect=OSError):
            self.assertEqual(
                tui.deployment_label(En(), 'docker', record, None, 'electerm-web'),
                'Docker container (docker run): electerm-solo',
            )
        self.assertEqual(
            manage_cli.describe(En(), ('docker', record, None, 'electerm-web', None)),
            'Docker container (docker run): electerm-solo',
        )
        self.assertEqual(
            manage_cli.describe(En(), ('docker', '/srv/a.yaml', None, 'electerm-web', None)),
            'Docker Compose /srv/a.yaml · electerm-web',
        )

    def test_unreadable_facts_are_shown_as_unknown_without_failing(self):
        fake = Fake()
        fake.version, fake.status = None, 'unknown'
        item = overview.facts(
            fake, run=broken, domains=lambda port: self.fail('no port to look up')
        )
        lines = [line.strip() for line in overview.lines(En(), item)]
        self.assertIn('Container: none', lines)
        self.assertIn('Backend: unknown', lines)
        self.assertIn('CAPTCHA Plus: not installed', lines)
        self.assertIn(
            'Domains: Unknown (the Nginx configuration cannot be read, and the deployment has no record)',
            lines,
        )
        self.assertIn('State: unknown', lines)

    def test_a_port_published_beyond_loopback_is_shown_and_not_looked_up(self):
        run = docker()
        info = json.loads(run('docker', 'inspect', 'x'))
        info[0]['NetworkSettings']['Ports']['5577/tcp'] = [
            {'HostIp': '0.0.0.0', 'HostPort': '5577'}
        ]

        def exposed(*args, capture=False):
            return json.dumps(info) if args[:2] == ('docker', 'inspect') else 'id\n'

        item = overview.facts(Fake(), run=exposed, domains=lambda port: self.fail('looked up'))
        self.assertEqual(item['backend'], '0.0.0.0:5577')
        self.assertIsNone(item['domains'])

    def test_no_https_site_and_a_stopped_container(self):
        item = overview.facts(Fake(), run=docker(state='exited'), domains=lambda port: [])
        text = overview.label(En(), item)
        self.assertIn('Domains: no HTTPS site proxies to it', text)
        self.assertIn('a-electerm-web-1 (0123456789ab), stopped', text)

    def test_source_deployment_shows_its_unit_and_backend(self):
        fake = Fake('source', '/srv/web', service=None, unit='electerm-web.service')
        item = overview.facts(
            fake,
            run=broken,
            domains=lambda port: ['web.example.com'] if port == 6000 else [],
            probe=lambda path, unit: ('127.0.0.1', 6000, ''),
        )
        text = overview.label(En(), item)
        self.assertTrue(text.startswith('Source: /srv/web\n'))
        self.assertIn('systemd unit: electerm-web.service', text)
        self.assertIn('Backend: 127.0.0.1:6000', text)
        self.assertIn('Domains: web.example.com', text)

    def test_what_cannot_be_read_is_unknown_or_from_the_deployments_own_record(self):
        fake = Fake('source', '/srv/web', service=None, unit='electerm-web.service')

        def facts(found, recorded):
            with patches(
                patch.object(nginx_sites, 'sites', lambda port: found),
                patch.object(nginx_sites, 'recorded', lambda target: recorded),
            ):
                item = overview.facts(
                    fake, run=broken, probe=lambda path, unit: ('127.0.0.1', 6000, '')
                )
            return overview.label(En(), item)

        self.assertIn(
            'Domains: Unknown (the Nginx configuration cannot be read, and', facts(None, [])
        )
        text = facts(None, ['a.example', 'b.example'])
        self.assertIn('Domains: a.example, b.example (as recorded in the deployment;', text)
        miss = {'kind': 'http-only', 'names': ['plain.example'], 'place': '/x:1', 'directive': 'x'}
        text = facts({'names': [], 'others': [miss]}, [])
        self.assertIn('no HTTPS site proxies to it; sites the repair cannot handle: ', text)
        self.assertIn('plain.example (HTTP only)', text)


class Chooser(unittest.TestCase):
    """The menus list one entry per deployment, with its facts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, name, value in ((command, 'STATE', self.root / 'state'),):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def facts(self, target):
        """Facts as Docker would report them, per Compose file."""
        domains = {
            'one': ['a.example.com', 'b.example.com'],
            'two': ['a.example.com'],
        }[Path(target.path).parent.name]
        return {
            'kind': target.kind,
            'path': str(target.path),
            'project': Path(target.path).parent.name,
            'service': target.service or 'electerm-web',
            'container': {
                'name': Path(target.path).parent.name + '-web-1',
                'id': 'abc',
                'state': 'running',
            },
            'backend': '127.0.0.1:5577',
            'version': '0.11.0',
            'state': 'running',
            'domains': domains,
        }

    def compose(self, name):
        d = self.root / name
        d.mkdir()
        (d / 'compose.yaml').write_text('services: {}\n')
        return (d / 'compose.yaml').resolve()

    def test_menu_shows_each_deployment_once_with_all_its_domains(self):
        one, two = self.compose('one'), self.compose('two')
        (self.root / 'link').symlink_to(one.parent)
        shown = []

        class Ui(En):
            def menu(self, title, items, header=()):
                shown.extend(items)
                return '0'

        menu = tui.Menu.__new__(tui.Menu)
        menu.ui, menu.options = Ui(), type('O', (), {'deployment': None})()
        with contextlib.ExitStack() as stack:
            stack.enter_context(
                patch.object(
                    tui.detect,
                    'compose_candidates',
                    lambda: [self.root / 'link' / 'compose.yaml', one, two],
                )
            )
            stack.enter_context(patch.object(tui.detect, 'source_candidates', lambda: []))
            stack.enter_context(patch.object(tui.overview, 'facts', self.facts))
            stack.enter_context(patch.object(tui.detect, 'compose_project', lambda path: None))
            self.assertFalse(menu.detect())
        docker = [label for key, label in shown if label.startswith('Docker Compose')]
        self.assertEqual(len(docker), 2, shown)
        self.assertIn('Domains: a.example.com, b.example.com', docker[0])
        self.assertIn('Container: one-web-1 (abc), running', docker[0])
        self.assertIn('Domains: a.example.com', docker[1])
        self.assertNotIn('b.example.com', docker[1])
        for label in docker:
            for field in (
                'Compose project:',
                'Backend: 127.0.0.1:5577',
                'CAPTCHA Plus: v0.11.0',
                'State: running',
            ):
                self.assertIn(field, label)

    def test_management_command_chooser_uses_the_same_entries(self):
        one, two = self.compose('one'), self.compose('two')
        items = [
            ('docker', one, None, 'electerm-web', True),
            ('docker', two, None, 'electerm-web', True),
        ]
        shown = []

        class Ui(En):
            def menu(self, title, entries, header=()):
                shown.extend(entries)
                return '2'

        with patches(
            patch.object(tui.overview, 'facts', self.facts),
            patch.object(tui.detect, 'compose_project', lambda path: None),
            patch.object(manage_cli.sys.stdin, 'isatty', lambda: True),
        ):
            self.assertEqual(manage_cli.pick(Ui(), items, None, True), items[1])
        self.assertIn('Domains: a.example.com, b.example.com', shown[0][1])
        self.assertIn('Container: two-web-1', shown[1][1])

    def test_installer_chooser_lists_the_facts_and_falls_back_to_the_path(self):
        one, two = self.compose('one'), self.compose('two')
        out = io.StringIO()
        tty = type(
            'T',
            (),
            {'write': out.write, 'readline': lambda self: '1\n', 'flush': lambda self: None},
        )()
        with patches(
            patch.object(tui.overview, 'facts', self.facts),
            patch.object(tui.detect, 'compose_project', lambda path: None),
            patch.object(quick_install, 'ask', lambda tty, prompt, default=None: '2'),
        ):
            self.assertEqual(
                quick_install.choose_path(tty, [one, two], 'Compose file', 'docker'), two
            )
        text = out.getvalue()
        self.assertIn('a.example.com, b.example.com', text)
        self.assertIn('two-web-1', text)
        out.truncate(0)
        with patches(
            patch.object(tui.overview, 'facts', lambda target: (_ for _ in ()).throw(OSError())),
            patch.object(tui.detect, 'compose_project', lambda path: None),
            patch.object(quick_install, 'ask', lambda tty, prompt, default=None: '1'),
        ):
            self.assertEqual(
                quick_install.choose_path(tty, [one, two], 'Compose file', 'docker'), one
            )
        self.assertIn(f'1. Docker Compose: {one}', out.getvalue())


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
