"""Docker host components: grants, trust, the Compose registration, the agent's request folder."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import docker_agent
import tui
from manager import command, common, compose_registration, docker_host, docker_install, lang
from proxy_repair import sudo_rule


class Grants(unittest.TestCase):
    def grant(self, **kw):
        g = docker_host.new_grant(
            'a.example.com',
            5577,
            '192.0.2.254',
            'web_default',
            '/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper',
            2,
            now=1000,
        )
        g.update(kw)
        return g

    def test_lifetime_and_single_use(self):
        g = self.grant()
        self.assertTrue(docker_host.valid_grant(g))
        self.assertEqual(g['expiresAt'], 1000 + 7200)
        self.assertEqual(docker_host.grant_state(g, now=1001), 'usable')
        self.assertEqual(docker_host.grant_state(g, now=1000 + 7200), 'expired')
        self.assertEqual(docker_host.grant_state(self.grant(consumedAt=1500), now=1600), 'consumed')
        self.assertEqual(docker_host.grant_state(None), 'none')
        with self.assertRaises(common.InstallError):
            docker_host.new_grant('a.example.com', 1, '192.0.2.254', 'n', '/h', 169)

    def test_grant_shape_is_strict(self):
        self.assertFalse(docker_host.valid_grant({**self.grant(), 'extra': 1}))
        self.assertFalse(docker_host.valid_grant(self.grant(gateway='192.0.2.0/24')))
        self.assertFalse(docker_host.valid_grant(self.grant(port='5577')))
        self.assertFalse(docker_host.valid_grant(self.grant(helper='relative/helper')))

    def test_trust_file_round_trip(self):
        values = docker_host.parse_trust(docker_host.trust_env('192.0.2.254', 'a' * 64))
        self.assertEqual(
            values,
            {
                'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
                'PLUS_TRUSTED_PROXY_IPS': '192.0.2.254',
                'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64,
            },
        )
        for bad in (
            'PLUS_LOGIN_IP_SOURCE=direct\n',
            'OTHER=1\n' + docker_host.trust_env('203.0.113.77', 'b' * 64),
        ):
            with self.assertRaises(common.InstallError):
                docker_host.parse_trust(bad)


class ContainerFacts(unittest.TestCase):
    def info(self, ports=None, networks=None, mounts=None):
        return {
            'Config': {'Env': ['PORT=5577', 'A=b=c']},
            'Mounts': mounts if mounts is not None else [],
            'NetworkSettings': {
                'Ports': ports
                if ports is not None
                else {'5577/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '5577'}]},
                'Networks': networks
                if networks is not None
                else {'web_default': {'Gateway': '192.0.2.254'}},
            },
        }

    def test_registration_is_read_from_the_mounts(self):
        home = Path('/c/.captcha-plus-web')
        data = {'Type': 'volume', 'Destination': '/home/electerm/data', 'Source': '/v'}
        ours = [
            {'Type': 'bind', 'Destination': target, 'Source': str(source)}
            for source, target, _ in compose_registration.mounts(home)
        ]
        self.assertEqual(
            docker_host.registration(self.info(mounts=[data, *ours]), home), 'extension'
        )
        # Without the request folder (installs made without root) it is still registered.
        self.assertEqual(docker_host.registration(self.info(mounts=ours[:3]), home), 'extension')
        self.assertEqual(docker_host.registration(self.info(mounts=[data]), home), 'base')
        # Releases before 0.9.0 mounted the extension and config.js only.
        self.assertEqual(docker_host.registration(self.info(mounts=ours[:2]), home), 'partial')
        moved = [{**ours[0], 'Source': '/elsewhere'}, *ours[1:]]
        self.assertEqual(docker_host.registration(self.info(mounts=moved), home), 'partial')

    def test_loopback_publish_and_single_gateway(self):
        self.assertEqual(docker_host.published_port(self.info(), 5577), 5577)
        self.assertEqual(docker_host.gateway(self.info()), ('web_default', '192.0.2.254'))
        self.assertEqual(docker_host.container_env(self.info())['A'], 'b=c')
        for ports in ({'5577/tcp': [{'HostIp': '0.0.0.0', 'HostPort': '5577'}]}, {}):
            with self.assertRaises(common.InstallError):
                docker_host.published_port(self.info(ports=ports), 5577)
        for networks in (
            {},
            {'a': {'Gateway': '192.0.2.254'}, 'b': {'Gateway': '198.51.100.254'}},
            {'a': {'Gateway': ''}},
        ):
            with self.assertRaises(common.InstallError):
                docker_host.gateway(self.info(networks=networks))


class ComposeRegistration(unittest.TestCase):
    COMPOSE = (
        '# deployed by the panel\n'
        'services:\n'
        '  web:\n'
        '    image: zxdong262/electerm-web:6.6.6   # pinned\n'
        '    ports:\n'
        '      - "127.0.0.1:5577:5577"\n'
        '    volumes:\n'
        '      - ./data:/home/electerm/data\n'
        '      # data\n'
        '  other:\n'
        '    image: nginx\n'
    )

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)
        self.path = self.root / 'docker-compose.yaml'
        self.path.write_text(self.COMPOSE)
        self.home = self.root / '.captcha-plus-web'
        self.home.mkdir()

    def tearDown(self):
        self.work.cleanup()

    def test_mounts_are_bind_only_and_read_only_except_the_request_folder(self):
        for v in compose_registration.model(self.home):
            self.assertEqual(v['type'], 'bind')
            self.assertFalse(v['bind']['create_host_path'])
            self.assertEqual(v.get('read_only', False), v['target'] != docker_host.QUEUE_TARGET)
            self.assertNotIn('docker.sock', v['source'])
        self.assertEqual(len(compose_registration.model(self.home, False)), 3)

    def test_insertion_changes_nothing_else_and_is_reversible(self):
        text = compose_registration.add(self.COMPOSE, self.home, 'web')
        self.assertEqual(compose_registration.remove(text), self.COMPOSE)
        self.assertTrue(text.startswith(self.COMPOSE.split('      # data')[0]))
        self.assertIn('  other:\n    image: nginx\n', text)
        self.path.write_text(text)
        self.assertEqual(compose_registration.status(self.path, self.home), ('registered', True))
        self.path.write_text(text.replace('read_only: true', 'read_only: false', 1))
        self.assertEqual(compose_registration.status(self.path, self.home), ('edited', None))

    def test_missing_volumes_key_is_added_and_removed(self):
        compose = 'services:\n  web:\n    image: zxdong262/electerm-web\n'
        text = compose_registration.add(compose, self.home, 'web', False)
        self.assertIn('    volumes:\n      # BEGIN', text)
        self.assertEqual(compose_registration.remove(text), compose)

    def test_unsupported_layouts_are_refused(self):
        for compose in (
            'services:\n  web:\n    image: x\n    volumes: *shared\n',
            'services:\n  web:\n    image: x\n    volumes: [ "./d:/home/electerm/data"\n',
            'x: &x\n  restart: always\nservices:\n  web:\n    <<: *x\n    image: x\n',
            'services: {web: {image: x}}\n',
            'services:\n\tweb:\n',
            'services:\n  web:\n    image: x\n---\nservices: {}\n',
        ):
            with self.subTest(compose=compose), self.assertRaises(compose_registration.Unsupported):
                compose_registration.add(compose, self.home, 'web')

    INLINE = (
        '[ "./d:/home/electerm/data" ]',
        "['./d:/home/electerm/data','x:/a]b']   # two",
        '[]',
        '[ ./d:/home/electerm/data, ]',
        '[ {type: volume, source: x, target: /x, volume: {nocopy: true}}, "./d:/home/electerm/data" ]',
        '[\n      "./d:/home/electerm/data", # ] not the end\n      # [ neither\n      "x:/it\'s"\n    ]',
        '&kept [ "./d:/home/electerm/data" ]',
    )

    def test_an_inline_list_is_extended_and_reversible(self):
        for volumes in self.INLINE[:-1]:
            for newline in ('\n', '\r\n'):
                compose = (
                    'services:\n  web:\n    image: x # pinned\n    volumes: ' + volumes
                    + '\n    ports: ["127.0.0.1:1:1"]\n  other: {image: y}\nvolumes: {x: {}}\n'
                ).replace('\n', newline)  # fmt: skip
                with self.subTest(volumes=volumes, newline=newline):
                    for queue in (True, False):
                        text = compose_registration.add(compose, self.home, 'web', queue)
                        self.assertEqual(compose_registration.remove(text), compose)
                        self.path.write_bytes(text.encode())
                        self.assertEqual(
                            compose_registration.status(self.path, self.home), ('registered', queue)
                        )
                        self.path.write_bytes(text.replace('read_only: true', '', 1).encode())
                        self.assertEqual(
                            compose_registration.status(self.path, self.home), ('edited', None)
                        )
        with self.assertRaises(compose_registration.Unsupported):
            compose_registration.add(
                'services:\n  web:\n    volumes: ' + self.INLINE[-1] + '\n', self.home, 'web'
            )

    @unittest.skipUnless(shutil.which('docker'), 'docker compose reads the file')
    def test_compose_reads_the_extended_list_as_meant(self):
        if subprocess.run(['docker', 'compose', 'version'], capture_output=True).returncode:
            self.skipTest('no docker compose')
        for volumes in (*self.INLINE[:-1], None):
            line = f'    volumes: {volumes}\n' if volumes else ''
            compose = 'services:\n  web:\n    image: x\n' + line + 'volumes: {x: {}}\n'
            with self.subTest(volumes=volumes):
                self.path.write_text(compose)
                self.assertTrue(
                    compose_registration.register(self.path, 'web', self.home, 'p', True)
                )
                self.assertTrue(compose_registration.unregister(self.path, 'web', self.home, 'p'))
                self.assertEqual(self.path.read_text(), compose)

    def test_a_refused_layout_is_explained_once_in_one_language_and_left_alone(self):
        compose = 'x: &x\n  restart: always\nservices:\n  web:\n    <<: *x\n    image: x\n'
        self.path.write_text(compose)
        for code, words, foreign in (
            ('en', 'Service uses YAML merge keys. The file was not changed.', '文件'),
            ('zh', '服务使用了 YAML 合并键（<<）。文件未被修改。', 'The file was not changed'),
        ):
            with self.subTest(lang=code), patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': code}):
                with self.assertRaises(compose_registration.Unsupported) as raised:
                    compose_registration.supported(self.path, 'web', self.home)
                text = str(raised.exception)
                self.assertIn(words, text)
                self.assertNotIn(foreign, text)
                self.assertIn(compose_registration.block(self.home, '      '), text)
        self.assertEqual(self.path.read_text(), compose)
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()), [self.home.name, self.path.name]
        )

    def test_register_verifies_backs_up_and_unregister_restores(self):
        checked = []
        with patch.object(
            compose_registration, 'check', side_effect=lambda *a: checked.append(a[-1])
        ):
            self.assertTrue(compose_registration.register(self.path, 'web', self.home, 'p', True))
            self.assertFalse(compose_registration.register(self.path, 'web', self.home, 'p', True))
            backups = list((self.home / 'backups').iterdir())
            self.assertEqual([b.read_text() for b in backups], [self.COMPOSE])
            self.assertTrue(compose_registration.unregister(self.path, 'web', self.home, 'p'))
            self.assertEqual(self.path.read_text(), self.COMPOSE)
            # Edited after registration: only the marked lines are removed.
            compose_registration.register(self.path, 'web', self.home, 'p', False)
            self.path.write_text(self.path.read_text().replace('6.6.6', '6.7.0'))
            compose_registration.unregister(self.path, 'web', self.home, 'p')
            self.assertEqual(self.path.read_text(), self.COMPOSE.replace('6.6.6', '6.7.0'))
        self.assertEqual(checked, [True, None, False, None])

    def test_check_refuses_any_other_change(self):
        base = {
            'services': {'web': {'image': 'x', 'volumes': [{'type': 'volume', 'target': '/d'}]}}
        }
        ours = json.loads(json.dumps(base))
        ours['services']['web']['volumes'] += compose_registration.model(self.home)
        other = json.loads(json.dumps(ours))
        other['services']['web']['privileged'] = True
        for new, ok in ((ours, True), (other, False)):
            with self.subTest(ok=ok), patch.object(
                compose_registration, '_config', side_effect=[new, base]
            ):
                if ok:
                    compose_registration.check(self.path, 'x', 'web', self.home, None, True)
                else:
                    with self.assertRaises(common.InstallError):
                        compose_registration.check(self.path, 'x', 'web', self.home, None, True)
        self.assertEqual(list(self.root.glob('.*check*')), [])

    def test_check_accepts_how_other_compose_releases_print_the_mounts(self):
        base = {
            'services': {'web': {'image': 'x', 'volumes': [{'type': 'volume', 'target': '/d'}]}}
        }
        for variant in ('omitted', 'empty'):
            ours = json.loads(json.dumps(base))
            for m in compose_registration.model(self.home):
                m = dict(m)
                if variant == 'omitted':
                    m.pop('bind')
                else:
                    m['bind'] = {}
                ours['services']['web']['volumes'].append(m)
            with self.subTest(variant=variant), patch.object(
                compose_registration, '_config', side_effect=[ours, base]
            ):
                compose_registration.check(self.path, 'x', 'web', self.home, None, True)
        # A mount that would create its host path is not one of ours.
        created = json.loads(json.dumps(base))
        created['services']['web']['volumes'] += [
            {**m, 'bind': {'create_host_path': True}} for m in compose_registration.model(self.home)
        ]
        with patch.object(compose_registration, '_config', side_effect=[created, base]):
            with self.assertRaises(common.InstallError):
                compose_registration.check(self.path, 'x', 'web', self.home, None, True)

    def test_legacy_override_is_recognized_exactly(self):
        dest = self.home / 'extension'
        override = self.home / 'compose.override.json'
        override.write_text(json.dumps(docker_install.legacy_override(dest, 'web')))
        self.assertTrue(docker_install.managed_override(override, dest, 'web'))
        edited = docker_install.legacy_override(dest, 'web')
        edited['services']['web']['privileged'] = True
        override.write_text(json.dumps(edited))
        self.assertFalse(docker_install.managed_override(override, dest, 'web'))

    def test_generated_config_guards_before_loading(self):
        text = docker_install.docker_config()
        lines = text.splitlines()
        self.assertLess(
            next(i for i, line in enumerate(lines) if line.startswith('assertCompatibleHost')),
            next(i for i, line in enumerate(lines) if 'createExtension()' in line),
        )
        self.assertIn(compose_registration.HOST_STATE, text)


class FileModes(unittest.TestCase):
    """Code scanning alerts 44, 47, 89 and 90: who may read what is written."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        umask = os.umask(0)
        self.addCleanup(os.umask, umask)

    def test_the_containers_group_reads_the_host_files_and_nobody_else(self):
        with patch.object(os, 'geteuid', return_value=1000):
            folder = docker_host.ensure_host_dir(self.home, os.getgid())
            path = docker_host.write_host_file(self.home, 'x.json', '{}', os.getgid())
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o750)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        docker_host.atomic_private(self.home / 'private', 'x')
        self.assertEqual(stat.S_IMODE((self.home / 'private').stat().st_mode), 0o600)

    def test_the_launcher_may_be_started_by_all_and_holds_no_secret(self):
        text = command.launcher_text(['/srv/a/extension'])
        self.assertNotRegex(text, r'(?i)(token|secret|password)\s*=')

    def test_the_repair_plan_is_private_from_its_first_byte(self):
        opened = []
        real = os.open

        def noted(path, flags, *mode, **more):
            opened.append((Path(path).name, bool(flags & os.O_EXCL), *mode))
            return real(path, flags, *mode, **more)

        with patch.object(os, 'open', noted):
            path = sudo_rule._plan_file(self.home, {'token': 'x' * 8})
        self.assertIn(('plan.json', True, 0o600), opened)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            sudo_rule._plan_file(self.home, {})


@unittest.skipUnless(hasattr(os, 'O_PATH'), 'Linux only')
class RequestFolder(unittest.TestCase):
    """What the container may put in queue/ must never make the agent follow or open it."""

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.home = Path(self.work.name) / '.captcha-plus-web'
        (self.home / 'queue').mkdir(parents=True, mode=0o700)
        self.home.chmod(0o755)
        self.queue_dir = self.home / 'queue'
        root = patch.object(docker_host, 'root_dir', lambda path: None)
        root.start()
        self.addCleanup(root.stop)
        self.addCleanup(self.work.cleanup)
        self.queue = docker_agent.Queue(self.home)
        self.addCleanup(self.queue.close)

    def put(self, name, text, mode=0o600):
        path = self.queue_dir / name
        path.write_text(text)
        path.chmod(mode)
        return path

    def test_reads_a_private_request(self):
        self.put('request.json', '{"id": "x"}')
        self.assertEqual(self.queue.read('request.json'), {'id': 'x'})

    def test_refuses_links_fifos_large_and_shared_files(self):
        outside = Path(self.work.name) / 'outside.json'
        outside.write_text('{"secret": 1}')
        os.symlink(outside, self.queue_dir / 'request.json')
        with self.assertRaises((OSError, ValueError)):
            self.queue.read('request.json')
        (self.queue_dir / 'request.json').unlink()
        os.mkfifo(self.queue_dir / 'request.json')
        with self.assertRaises(ValueError):
            self.queue.read('request.json')
        (self.queue_dir / 'request.json').unlink()
        self.put('request.json', ' ' * 5000)
        with self.assertRaises(ValueError):
            self.queue.read('request.json')
        self.put('request.json', '{}', mode=0o644)
        with self.assertRaises(ValueError):
            self.queue.read('request.json')
        self.put('request.json', '{}')
        os.link(self.queue_dir / 'request.json', self.queue_dir / 'second')
        with self.assertRaises(ValueError):
            self.queue.read('request.json')

    def test_status_replaces_a_planted_link_instead_of_following_it(self):
        target = Path(self.work.name) / 'victim'
        target.write_text('keep')
        os.symlink(target, self.queue_dir / 'status.json')
        self.queue.write('status.json', {'state': 'idle'})
        self.assertEqual(target.read_text(), 'keep')
        s = (self.queue_dir / 'status.json').lstat()
        self.assertTrue(stat.S_ISREG(s.st_mode))
        self.assertEqual(stat.S_IMODE(s.st_mode), 0o600)
        self.queue.unlink('status.json')
        os.symlink(target, self.queue_dir / 'request.json')
        self.queue.unlink('request.json')
        self.assertTrue(target.exists())


class Language(unittest.TestCase):
    def test_one_language_at_a_time(self):
        line = '  - 在线更新服务（以 root 运行） / online update worker, running as root'
        self.assertEqual(lang.pick(line, 'zh'), '  - 在线更新服务（以 root 运行）')
        self.assertEqual(lang.pick(line, 'en'), '  - online update worker, running as root')
        self.assertEqual(
            lang.pick('安装计划 / Execution plan: docker install', 'zh'), '安装计划: docker install'
        )
        self.assertEqual(lang.pick('plain text / with slash', 'zh'), 'plain text / with slash')
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(lang.pick('中文 / English'), '中文 / English')


class Redaction(unittest.TestCase):
    def test_menu_logs_never_keep_secrets(self):
        text = tui.redact(
            'SERVER_PASS=hunter2 token: abc PLUS_TRUSTED_PROXY_TOKEN=' + 'f' * 64 + ' ok'
        )
        self.assertNotIn('hunter2', text)
        self.assertNotIn('f' * 64, text)
        self.assertIn('ok', text)


if __name__ == '__main__':
    unittest.main()


class MenuComponents(unittest.TestCase):
    """All eight component combinations map to one installer run with one plan."""

    def test_every_combination(self):
        import itertools

        none = dict.fromkeys(tui.COMPONENTS, False)
        for kind, base in (
            ('docker', ['docker', 'install', '--compose-file', '/c/compose.yaml']),
            ('source', ['source', 'install', '--host', '/h', '--systemd', 'electerm.service']),
        ):
            for bits in itertools.product((False, True), repeat=3):
                chosen = dict(zip(tui.COMPONENTS, bits))
                steps = tui.install_steps(kind, base, chosen, none)
                self.assertEqual(len(steps), 1)
                first = steps[0]
                self.assertEqual(first[: len(base)], base)
                # Each option stands for itself; none implies another.
                self.assertEqual('--tianai' in first, chosen['tianai'])
                self.assertEqual('--online-update' in first, chosen['online_update'])
                self.assertEqual('--web-repair' in first, chosen['nginx'])
                self.assertEqual(len(first), len(base) + sum(bits))


class AgentRelease(unittest.TestCase):
    def test_older_release_refused_while_the_agent_runs(self):
        import docker_cli
        import provision_updater

        dep = type('Dep', (), {'home': Path('/nonexistent')})()
        with patch.object(provision_updater, 'docker_agent_state', return_value='active'):
            with self.assertRaises(common.InstallError):
                docker_cli.require_agent_release(dep, 'v0.8.2')
            docker_cli.require_agent_release(dep, 'v0.9.0')
        with patch.object(provision_updater, 'docker_agent_state', return_value='absent'):
            docker_cli.require_agent_release(dep, 'v0.8.2')


class PersistenceGuard(unittest.TestCase):
    """The host agent's guard: Compose registration restored, a container without
    CAPTCHA Plus recreated or stopped, never left running with the password only."""

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        root = Path(self.work.name)
        self.dep = docker_host.Deployment(root / 'compose.yaml', 'web', 'p')
        self.dep.home.mkdir()
        (self.dep.home / 'agent').mkdir(mode=0o700)
        self.guard = docker_agent.Guard(self.dep)
        self.ours = [
            {'Type': 'bind', 'Destination': t, 'Source': str(s)}
            for s, t, _ in compose_registration.mounts(self.dep.home)
        ]

    def tearDown(self):
        self.work.cleanup()

    def info(self, mounts, started='t1', running=True):
        return {'Id': 'c1', 'State': {'Running': running, 'StartedAt': started}, 'Mounts': mounts}

    def run_guard(self, compose, containers, probe_ok=True):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[:2] + cmd[2:3])
            code = int(not probe_ok) if probe_ok in (True, False) else probe_ok
            code = code if cmd[:2] == ['docker', 'exec'] else 0
            return type('R', (), {'returncode': code, 'stdout': '', 'stderr': ''})()

        with patch.object(compose_registration, 'status', return_value=compose), patch.object(
            compose_registration, 'register'
        ) as register, patch.object(
            self.dep.__class__, 'container', side_effect=containers
        ), patch.object(docker_install, 'recreate') as recreate, patch.object(
            docker_agent.subprocess, 'run', side_effect=fake_run
        ), patch.object(docker_agent, 'save_state'), patch.object(
            docker_agent, 'load_state', return_value={'seen': [], 'releases': {}, 'history': []}
        ):
            self.guard.due = 0
            self.guard.run()
        return register, recreate, calls

    def test_compose_registration_is_restored(self):
        register, recreate, calls = self.run_guard(('absent', None), [None])
        register.assert_called_once()
        recreate.assert_not_called()

    def test_container_without_captcha_plus_is_recreated(self):
        register, recreate, calls = self.run_guard(
            ('registered', True), [self.info([]), self.info(self.ours, 't2')]
        )
        recreate.assert_called_once()
        self.assertIn(['docker', 'exec', 'c1'], calls)
        self.assertNotIn(['docker', 'stop', '-t'], calls)
        # Killed before the recreation: no graceful stop while it serves
        # sign-in with the password alone.
        self.assertEqual(calls[0], ['docker', 'kill', 'c1'])

    def test_proxy_trust_follows_the_network_gateway(self):
        # `docker compose down` and `up` can give the network another subnet:
        # the repaired proxy then connects from an address nobody trusts.
        from proxy_repair import docker_job

        host = self.dep.home / 'host'
        host.mkdir()
        token = 'c' * 64
        info = self.info(self.ours)
        info['NetworkSettings'] = {'Networks': {'n': {'Gateway': '192.0.2.129'}}}
        written, restarted = [], []
        for trusted, expected in (('192.0.2.1', 1), ('192.0.2.129', 0), (None, 0)):
            text = docker_host.trust_env(trusted, token) if trusted else None
            with self.subTest(trusted=trusted), patch.object(
                docker_host, 'read_host_file', return_value=text
            ), patch.object(
                docker_job, 'set_trust', lambda dep, value: written.append(value)
            ), patch.object(docker_job, 'restart', restarted.append):
                written.clear()
                restarted.clear()
                self.guard.verified = None
                self.run_guard(('registered', True), [info])
                self.assertEqual((len(written), len(restarted)), (expected, expected))
                if expected:
                    # Only the address changes; the private proof stays required.
                    self.assertEqual(written, [docker_host.trust_env('192.0.2.129', token)])

    def test_container_is_stopped_when_captcha_plus_does_not_answer(self):
        same = [self.info(self.ours)] * 2
        _, _, calls = self.run_guard(('registered', True), same, probe_ok=False)
        self.assertIn(['docker', 'stop', '-t'], calls)
        self.assertIsNone(self.guard.verified)

    def test_a_container_restarted_while_it_is_asked_is_not_stopped(self):
        stop, ask = ['docker', 'stop', '-t'], ['docker', 'exec', 'c1']
        first = self.info(self.ours)
        for after in (self.info(self.ours, 't2'), self.info(self.ours, 't1', False), None):
            # 137: `docker exec` ends with the container.
            _, _, calls = self.run_guard(('registered', True), [first, after], probe_ok=137)
            self.assertEqual((calls.count(ask), stop in calls), (1, False))
            self.assertIsNone(self.guard.verified)
            # The next run is asked again, and counts by itself.
            _, _, calls = self.run_guard(('registered', True), [self.info(self.ours, 't3')])
            self.assertEqual((calls.count(ask), stop in calls), (1, False))
            self.assertEqual(self.guard.verified, ('c1', 't3'))
            self.guard.verified = None
        # An answer without CAPTCHA Plus is one, whatever happens to that run.
        runs = [first, self.info(self.ours, 't2')]
        _, _, calls = self.run_guard(('registered', True), runs, probe_ok=2)
        self.assertIn(stop, calls)
        # One that ends each time before it answers is stopped in the end.
        for n in range(docker_agent.UNANSWERED_RUNS):
            runs = [self.info(self.ours, f'r{n}'), self.info(self.ours, f'r{n + 1}')]
            _, _, calls = self.run_guard(('registered', True), runs, probe_ok=137)
            self.assertEqual(stop in calls, n == docker_agent.UNANSWERED_RUNS - 1)

    def test_container_is_stopped_when_it_cannot_be_registered(self):
        _, recreate, calls = self.run_guard(('edited', None), [self.info([])])
        recreate.assert_not_called()
        self.assertEqual(calls[0], ['docker', 'kill', 'c1'])
        self.assertIn(['docker', 'stop', '-t'], calls)

    def test_a_container_with_captcha_plus_is_never_killed(self):
        _, _, calls = self.run_guard(('registered', True), [self.info(self.ours)])
        self.assertNotIn(['docker', 'kill', 'c1'], calls)

    def test_a_verified_start_is_not_probed_again(self):
        _, _, calls = self.run_guard(('registered', True), [self.info(self.ours)])
        self.assertIn(['docker', 'exec', 'c1'], calls)
        _, _, calls = self.run_guard(('registered', True), [self.info(self.ours)])
        self.assertEqual(calls, [])

    def test_nothing_is_restored_while_an_installer_runs(self):
        with common.operation_lock(self.dep.home / 'install.lock'):
            register, recreate, calls = self.run_guard(('absent', None), [self.info(self.ours)] * 2)
        register.assert_not_called()
        recreate.assert_not_called()
        self.assertEqual(calls, [])

    def test_a_container_without_captcha_plus_is_killed_while_an_installer_runs(self):
        """Holding install.lock must not let the host serve sign-in with the
        password alone; the guard looks again soon instead of in 5 seconds."""
        with common.operation_lock(self.dep.home / 'install.lock'):
            register, recreate, calls = self.run_guard(('absent', None), [self.info([])] * 2)
        register.assert_not_called()
        recreate.assert_not_called()
        self.assertEqual(calls, [['docker', 'kill', 'c1']])
        self.assertLessEqual(self.guard.due - time.monotonic(), docker_agent.BUSY_SECONDS)

    def test_a_container_killed_while_an_installer_ran_is_recreated_afterwards(self):
        with common.operation_lock(self.dep.home / 'install.lock'):
            self.run_guard(('registered', True), [self.info([])] * 2)
        self.assertTrue(self.guard.pending)
        stopped = self.info([], running=False)
        _, recreate, calls = self.run_guard(
            ('registered', True), [stopped, self.info(self.ours, 't2')]
        )
        recreate.assert_called_once()
        self.assertIn(['docker', 'exec', 'c1'], calls)
        self.assertFalse(self.guard.pending)

    def run_started(self, info):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[:2] + cmd[2:3])
            return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

        with patch.object(docker_host, 'inspect', side_effect=[info]), patch.object(
            docker_agent.subprocess, 'run', side_effect=fake_run
        ), patch.object(compose_registration, 'status') as status, patch.object(
            docker_agent, 'save_state'
        ), patch.object(
            docker_agent, 'load_state', return_value={'seen': [], 'releases': {}, 'history': []}
        ):
            self.guard.started(['c1'])
        status.assert_not_called()
        return calls

    def test_a_start_without_captcha_plus_is_killed_from_the_event_alone(self):
        """The kill comes before the lock, the Compose file and the recreation:
        the service answers sign-in about a second after it starts."""
        calls = self.run_started(self.info([]))
        self.assertEqual(calls, [['docker', 'kill', 'c1']])
        self.assertTrue(self.guard.pending)

    def test_a_start_with_captcha_plus_is_left_to_the_check(self):
        self.assertEqual(self.run_started(self.info(self.ours)), [])
        self.assertEqual(self.run_started(self.info(self.ours[:1])), [])
        self.assertFalse(self.guard.pending)

    def test_a_start_that_cannot_be_inspected_is_left_to_the_check(self):
        with patch.object(docker_host, 'inspect', side_effect=common.InstallError('gone')):
            self.guard.started(['c1'])
        self.assertFalse(self.guard.pending)

    def test_a_stopped_container_is_not_started_without_cause(self):
        _, recreate, _ = self.run_guard(('registered', True), [self.info([], running=False)])
        recreate.assert_not_called()

    def test_a_partial_registration_is_left_to_the_installer(self):
        partial = [m for m in self.ours][:1]
        with common.operation_lock(self.dep.home / 'install.lock'):
            _, _, calls = self.run_guard(('registered', True), [self.info(partial)] * 2)
        self.assertEqual(calls, [])


class StartWatcher(unittest.TestCase):
    def test_start_events_of_the_service_wake_the_guard(self):
        r, w = os.pipe()
        reader = os.fdopen(r)
        process = type('P', (), {'stdout': reader, 'poll': lambda self: None})()
        with patch.object(docker_agent.subprocess, 'Popen', return_value=process) as popen:
            watcher = docker_agent.StartWatcher(
                docker_host.Deployment('/srv/compose.yaml', 'web', 'proj').filters()
            )
            self.assertFalse(watcher.wait(0.05))
            os.write(w, b'abc\ndef\nabc\n')
            time.sleep(0.05)
            self.assertEqual(watcher.wait(1), ['abc', 'def'])
            self.assertEqual(watcher.wait(0.05), [])
        cmd = popen.call_args.args[0]
        self.assertEqual(cmd[:2], ['docker', 'events'])
        self.assertIn('label=com.docker.compose.project=proj', cmd)
        self.assertIn('label=com.docker.compose.service=web', cmd)
        self.assertIn('event=start', cmd)
        self.assertNotIn('event=create', cmd)
        # Docker 29 rejects the old top-level .ID field.
        self.assertEqual(cmd[-2:], ['--format', '{{.Actor.ID}}'])
        os.close(w)
        reader.close()

    def test_without_docker_events_it_waits_like_the_periodic_loop(self):
        with patch.object(docker_agent.subprocess, 'Popen', side_effect=OSError), patch.object(
            docker_agent.time, 'sleep'
        ) as sleep:
            self.assertEqual(docker_agent.StartWatcher([]).wait(3), [])
        sleep.assert_called_once_with(3)


class RetireOverride(unittest.TestCase):
    def test_pre_090_override_is_kept_in_backups(self):
        with tempfile.TemporaryDirectory() as work:
            home = Path(work)
            (home / 'compose.override.json').write_text('{}')
            docker_install.retire_override(home)
            self.assertFalse((home / 'compose.override.json').exists())
            kept = list((home / 'backups').glob('compose.override.json-backup-*'))
            self.assertEqual([k.read_text() for k in kept], ['{}'])
            docker_install.retire_override(home)


def _node_sqlite():
    import shutil
    import subprocess

    node = shutil.which('node')
    if not node:
        return None
    probe = subprocess.run([node, '-e', "require('node:sqlite')"], capture_output=True)
    return node if probe.returncode == 0 else None


@unittest.skipUnless(_node_sqlite(), 'needs Node with node:sqlite')
class BackupScript(unittest.TestCase):
    """The pre-update backup that runs inside the container (v0.13.0: the
    copy path is a bound parameter, not text inside the SQL)."""

    def run_script(self, home, *args):
        import subprocess

        return subprocess.run(
            [_node_sqlite(), '-e', docker_agent.BACKUP_SCRIPT, *args],
            env={'CAPTCHA_SETTINGS_DIR': str(home), 'PATH': os.environ.get('PATH', '')},
            capture_output=True,
            text=True,
        )

    def test_backup_and_prune_in_a_directory_with_a_quote(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "it's settings"
            home.mkdir()
            (home / 'settings.key').write_bytes(b'k' * 32)
            subprocess.run(
                [
                    _node_sqlite(),
                    '-e',
                    "const {DatabaseSync}=require('node:sqlite');"
                    'const d=new DatabaseSync(process.argv[1]);'
                    "d.exec('CREATE TABLE t(x)');d.exec(\"INSERT INTO t VALUES ('kept')\");d.close()",
                    str(home / 'settings.sqlite'),
                ],
                check=True,
            )
            names = []
            for _ in range(3):
                done = self.run_script(home, 'backup')
                self.assertEqual(done.returncode, 0, done.stderr)
                names.append(done.stdout.strip())
                copy = home / 'update-backups' / names[-1]
                self.assertEqual(stat.S_IMODE(os.stat(copy / 'settings.sqlite').st_mode), 0o600)
                self.assertEqual((copy / 'settings.key').read_bytes(), b'k' * 32)
                time.sleep(0.02)
            pruned = self.run_script(home, 'prune', '2')
            self.assertEqual(pruned.returncode, 0, pruned.stderr)
            self.assertEqual(sorted(os.listdir(home / 'update-backups')), sorted(names[1:]))
