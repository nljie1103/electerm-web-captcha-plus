"""Quick installer tests; never touch real host configuration or containers."""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import quick_install as q


class Terminal:
    def __init__(self, data):
        self.reader = io.StringIO(data)
        self.writer = io.StringIO()

    def readline(self):
        return self.reader.readline()

    def write(self, s):
        return self.writer.write(s)

    def flush(self):
        pass


class QuickInstallTests(unittest.TestCase):
    def test_exit_no_changes(self):
        with patch.object(q, 'source_candidates', return_value=[]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q.common, 'run') as run:
            q.wizard(Terminal('0\n'))
            run.assert_not_called()

    def test_source_stopped_dispatch(self):
        path = Path('/fixture/electerm-web')
        with patch.object(q, 'source_candidates', return_value=[path]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=[]), patch.object(
            q, 'source_registered', return_value=False
        ), patch.object(q.common, 'run') as run:
            # No unit; then the component screen, where Enter means all of them.
            q.wizard(Terminal('\n\n'))
            run.assert_called_once_with(
                'bash',
                q.common.ROOT / 'install.sh',
                'source',
                'install',
                '--host',
                str(path),
                '--stopped',
                '--tianai',
                '--online-update',
                '--web-repair',
            )

    def test_docker_upgrade_reuses_project(self):
        path = Path('/fixture/compose.yml')
        with patch.object(q, 'source_candidates', return_value=[]), patch.object(
            q, 'compose_candidates', return_value=[path]
        ), patch.object(q, 'compose_project', return_value='existing-project'), patch.object(
            q, 'compose_registered', return_value=True
        ), patch.object(q.common, 'run') as run:
            q.wizard(Terminal(''))
            run.assert_called_once_with(
                'bash',
                q.common.ROOT / 'install.sh',
                'docker',
                'upgrade',
                '--compose-file',
                str(path),
                '--project-name',
                'existing-project',
            )

    def test_closed_input_or_invalid_choice_runs_nothing(self):
        for answers in ('', '9\n'):
            with patch.object(q, 'source_candidates', return_value=[]), patch.object(
                q, 'compose_candidates', return_value=[]
            ), patch.object(q.common, 'run') as run:
                with self.assertRaises(q.common.InstallError):
                    q.wizard(Terminal(answers))
                run.assert_not_called()

    def test_unique_source_and_unit_no_path_questions(self):
        host = Path('/fixture/electerm-web')
        tty = Terminal('\n')
        with patch.object(q, 'source_candidates', return_value=[host]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=['custom.service']), patch.object(
            q, 'source_registered', return_value=False
        ), patch.object(q.common, 'run') as run:
            q.wizard(tty)
            run.assert_called_once_with(
                'bash',
                q.common.ROOT / 'install.sh',
                'source',
                'install',
                '--host',
                str(host),
                '--systemd',
                'custom.service',
                '--tianai',
                '--online-update',
                '--web-repair',
            )
        # Detection was unambiguous: after the components, install.py's plan
        # is the only question.
        self.assertNotIn('(Y/n)', tty.writer.getvalue())
        self.assertNotIn('(y/N)', tty.writer.getvalue())
        self.assertNotIn('number or path', tty.writer.getvalue())
        self.assertNotIn('unit or number', tty.writer.getvalue())

    def test_registered_defaults_upgrade(self):
        host = Path('/fixture/electerm-web')
        tty = Terminal('')
        with patch.object(q, 'source_candidates', return_value=[host]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=['custom.service']), patch.object(
            q, 'source_registered', return_value=True
        ), patch.object(q.common, 'run') as run:
            q.wizard(tty)
            self.assertIn('upgrade', run.call_args.args)
            # Components and permissions stay as they are.
            for option in ('--online-update', '--web-repair', '--tianai'):
                self.assertNotIn(option, run.call_args.args)
        self.assertNotIn('Tianai', tty.writer.getvalue())
        self.assertNotIn('(Y/n)', tty.writer.getvalue())

    def test_ambiguous_or_missing_paths(self):
        paths = [Path('/one'), Path('/two')]
        self.assertEqual(q.choose_path(Terminal('2\n'), paths, 'Host'), paths[1])
        self.assertEqual(q.choose_path(Terminal('/manual\n'), [], 'Host'), Path('/manual'))
        with self.assertRaises(q.common.InstallError):
            q.choose_path(Terminal(''), [], 'Host')

    def test_systemd_match_requires_host_and_known_command(self):
        host = Path('/home/ubuntu/electerm-web')
        record = {
            'WorkingDirectory': str(host),
            'ExecStart': '{ path=/opt/node ; argv[]=/opt/node /home/ubuntu/electerm-web/src/app/app.js ; ignore_errors=no ; }',
        }
        self.assertTrue(q.unit_matches_host(record, host))
        self.assertFalse(q.unit_matches_host(record, Path('/other/electerm-web')))
        self.assertFalse(
            q.unit_matches_host(
                {**record, 'ExecStart': '{ argv[]=/bin/echo src/app/app.js ; }'}, host
            )
        )
        self.assertTrue(
            q.unit_matches_host({**record, 'ExecStart': '{ argv[]=/usr/bin/npm run prod ; }'}, host)
        )

    def test_systemd_aliases_and_multiple_matches(self):
        host = Path('/home/ubuntu/electerm-web')
        record = {
            'WorkingDirectory': str(host),
            'ExecStart': '{ argv[]=/usr/bin/node src/app/app.js ; }',
        }
        with patch.object(
            q,
            'systemd_units',
            return_value={
                'a.service': record,
                'b.service': record,
                'other.service': {**record, 'WorkingDirectory': '/elsewhere'},
            },
        ):
            self.assertEqual(q.systemd_candidates(host), ['a.service', 'b.service'])
            self.assertEqual(q.choose_unit(Terminal('2\n'), host), 'b.service')

    def test_source_and_compose_found_asks_which(self):
        with patch.object(q, 'source_candidates', return_value=[Path('/fixture')]), patch.object(
            q, 'compose_candidates', return_value=[Path('/fixture/compose.yml')]
        ), patch.object(q.common, 'run') as run:
            tty = Terminal('0\n')
            q.wizard(tty)
            run.assert_not_called()
        self.assertIn('Existing source host', tty.writer.getvalue())

    def test_registered_compose_defaults_upgrade(self):
        path = Path('/fixture/compose.yml')
        with patch.object(q, 'source_candidates', return_value=[]), patch.object(
            q, 'compose_candidates', return_value=[path]
        ), patch.object(q, 'compose_registered', return_value=True), patch.object(
            q, 'compose_project', return_value='existing-project'
        ), patch.object(q.common, 'run') as run:
            q.wizard(Terminal(''))
            self.assertIn('upgrade', run.call_args.args)

    def test_data_path_does_not_print_other_env_values(self):
        with patch.object(
            q.subprocess, 'run', return_value=type('Result', (), {'stdout': '/fixture/data\n'})()
        ):
            self.assertEqual(q.source_data_path(Path('/fixture')), '/fixture/data')
        with patch.object(
            q.subprocess,
            'run',
            return_value=type('Result', (), {'stdout': '/fixture/data\nsecret'})(),
        ):
            self.assertIsNone(q.source_data_path(Path('/fixture')))

    def test_new_deployment_asks_its_facts_and_components_then_runs_one_plan(self):
        with tempfile.TemporaryDirectory() as root:
            dest = str(Path(root) / 'new')
            for answer, options in (
                ('', ['--tianai', '--online-update', '--web-repair']),
                ('5', []),
                ('2', ['--online-update']),
            ):
                with patch.object(q.shutil, 'which', return_value='/usr/bin/docker'), patch.object(
                    q.common, 'run'
                ) as run:
                    q.create_new(Terminal(f'{dest}\n8090\n\n{answer}\n'))
                run.assert_called_once_with(
                    'bash',
                    q.common.ROOT / 'install.sh',
                    'docker',
                    'create',
                    '--directory',
                    dest,
                    '--port',
                    '8090',
                    *options,
                )
            with patch.object(q.shutil, 'which', return_value='/usr/bin/docker'), patch.object(
                q.common, 'run'
            ) as run:
                q.create_new(Terminal(f'{dest}\n8090\n\n0\n'))
                run.assert_not_called()

    def test_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
            q.shutil, 'which', return_value='/usr/bin/docker'
        ), patch.object(q.common, 'run'):
            with self.assertRaises(q.common.InstallError):
                q.create_new(Terminal(root + '\n'))


class NewDeployment(unittest.TestCase):
    """install.sh docker create: one plan, private files, nothing left after a failure."""

    def create(self, dest, answer, install=None, options=('--tianai',)):
        import host_actions
        import install as installer
        from manager import access, consent, docker_install, report

        args = installer.parser().parse_args(
            ['docker', 'create', '--directory', str(dest), '--port', '8090', *options]
        )
        self.tty = Terminal(answer)
        self.addCleanup(report.reset)
        self.addCleanup(consent.reset)
        report.reset()
        consent.reset()
        with contextlib.ExitStack() as stack:
            for target, name, value in (
                (host_actions.shutil, 'which', lambda name: '/usr/bin/docker'),
                (host_actions.common, 'run', lambda *a, **k: ''),
                (host_actions.os, 'geteuid', lambda: 1000),
                (docker_install, 'docker', install or (lambda args: None)),
                (access.UserDockerAccess, 'apply', lambda self: None),
                (host_actions.results, 'deployment_facts', lambda target: None),
                (installer, 'install_command', lambda record, first: None),
            ):
                stack.enter_context(patch.object(target, name, value))
            stack.enter_context(patch('sys.stderr', io.StringIO()))
            stack.enter_context(patch.object(host_actions.subprocess, 'run', self.docker))
            return host_actions.run_create(args, tty=self.tty)

    def setUp(self):
        self.calls = []

    def docker(self, args, **kwargs):
        self.calls.append(args)
        return subprocess.CompletedProcess(args, 0, '', '')

    def test_fresh_config_private_and_pinned(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(
            os.environ, {'SERVER_PASS': 'fixture-overridden'}
        ):
            dest = Path(root) / 'new'
            seen = []
            self.create(dest, 'y\n', lambda args: seen.append((args.action, args.tianai)))
            self.assertNotIn('SERVER_PASS', os.environ)
            self.assertEqual(self.tty.writer.getvalue().count('(y/N)'), 1)
            self.assertEqual(seen, [('install', True)])
            env = (dest / '.env').read_text()
            self.assertNotIn('fixture-overridden', env)
            self.assertIn('ELECTERM_WEB_TAG=6.8.6', env)
            self.assertIn('ELECTERM_WEB_PORT=8090', env)
            self.assertEqual((dest / '.env').stat().st_mode & 0o777, 0o600)
            self.assertRegex(
                (dest / 'compose.yml').read_text(), r'^name: electerm-captcha-[a-f0-9]{12}\n'
            )
            self.assertGreater(len(env.splitlines()[0].split('=', 1)[1]), 32)

    def test_fresh_deployment_declined_creates_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / 'new'
            for answer in ('n\n', ''):
                self.assertIs(self.create(dest, answer), False)
                self.assertFalse(dest.exists())

    def test_failed_fresh_deployment_is_removed(self):
        from manager import report

        def fail(args):
            raise subprocess.CalledProcessError(1, 'docker')

        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / 'new'
            with self.assertRaises(subprocess.CalledProcessError):
                self.create(dest, 'y\n', fail)
            self.assertFalse(dest.exists())
            self.assertTrue(any('--volumes' in call for call in self.calls))
            # The removal is looked up again before it is called verified.
            self.assertIn('ps', self.calls[-1])
            self.assertEqual(report._state['rollback'], 'verified')

    def test_the_plan_names_the_sites_a_console_repair_may_change(self):
        # Before the deployment exists: its Nginx sites are found by its port.
        import docker_cli
        import host_actions
        from manager import consent
        from proxy_repair import docker_job, nginx_route

        def site(name):
            file = Path(f'/etc/nginx/{name}.conf')
            return {'domain': name, 'config': file, 'configs': [file], 'real_ip': None, 'ignored': []}  # fmt: skip

        found = {'sites': [site('a.example'), site('b.example')], 'source': 'Nginx', 'skipped': []}
        args = SimpleNamespace(domain=None, online_update=False, web_repair=True, grant_hours=None)
        dep = SimpleNamespace(compose=Path('/srv/n/compose.yml'), service='electerm-web')
        plan = consent.Plan('test')
        with patch.object(nginx_route, 'detect_sites', lambda *a, **k: found), patch.object(
            docker_cli, 'plan_update', lambda *a, **k: None
        ), patch.object(docker_job, 'helper_for', lambda *a: Path('/x/helper')):
            host_actions.FreshAccess(args, dep, 8090, None).plan(plan)
        self.assertEqual(plan.items['docker-repair-grant']['domains'], ['a.example', 'b.example'])
        for name in ('a.example', 'b.example'):
            self.assertIn(f'{name} → /etc/nginx/{name}.conf', plan.render())

    def test_refuses_overwrite_and_bad_values(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(q.common.InstallError):
                self.create(root, 'y\n')
            for options in (('--port', '80'), ('--origin', 'https://a.example/x')):
                with self.assertRaises(q.common.InstallError):
                    self.create(Path(root) / 'new', 'y\n', options=options)
                self.assertFalse((Path(root) / 'new').exists())


if __name__ == '__main__':
    unittest.main()
