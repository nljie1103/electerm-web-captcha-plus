"""Quick installer tests; never touch real host configuration or containers."""

import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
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
        ), patch.object(q.manager, 'run') as run:
            q.wizard(Terminal('0\n'))
            run.assert_not_called()

    def test_source_stopped_dispatch(self):
        path = Path('/fixture/electerm-web')
        with patch.object(q, 'source_candidates', return_value=[path]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=[]), patch.object(
            q, 'source_registered', return_value=False
        ), patch.object(q.manager, 'run') as run:
            q.wizard(Terminal('\n\ny\nn\n'))
            run.assert_called_once_with(
                'bash',
                q.manager.ROOT / 'install.sh',
                'source',
                'install',
                '--host',
                str(path),
                '--stopped',
                '--online-update',
            )

    def test_docker_upgrade_reuses_project(self):
        path = Path('/fixture/compose.yml')
        with patch.object(q, 'source_candidates', return_value=[]), patch.object(
            q, 'compose_candidates', return_value=[path]
        ), patch.object(q, 'compose_project', return_value='existing-project'), patch.object(
            q, 'compose_registered', return_value=True
        ), patch.object(q.manager, 'run') as run:
            q.wizard(Terminal('upgrade\ny\ny\n'))
            run.assert_called_once_with(
                'bash',
                q.manager.ROOT / 'install.sh',
                'docker',
                'upgrade',
                '--compose-file',
                str(path),
                '--project-name',
                'existing-project',
                '--online-update',
            )

    def test_cancel_and_eof(self):
        path = Path('/fixture/compose.yml')
        for answers in ('install\nn\n', 'install\n'):
            with patch.object(q, 'source_candidates', return_value=[]), patch.object(
                q, 'compose_candidates', return_value=[path]
            ), patch.object(q, 'compose_project', return_value=None), patch.object(
                q, 'compose_registered', return_value=False
            ), patch.object(q.manager, 'run') as run:
                with self.assertRaises(q.manager.InstallError):
                    q.wizard(Terminal(answers))
                run.assert_not_called()

    def test_unique_source_and_unit_no_path_questions(self):
        host = Path('/fixture/electerm-web')
        tty = Terminal('\ny\nn\n')
        with patch.object(q, 'source_candidates', return_value=[host]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=['custom.service']), patch.object(
            q, 'source_registered', return_value=False
        ), patch.object(q.manager, 'run') as run:
            q.wizard(tty)
            run.assert_called_once_with(
                'bash',
                q.manager.ROOT / 'install.sh',
                'source',
                'install',
                '--host',
                str(host),
                '--systemd',
                'custom.service',
                '--online-update',
            )
        self.assertNotIn('number or path', tty.writer.getvalue())
        self.assertNotIn('unit or number', tty.writer.getvalue())

    def test_registered_defaults_upgrade(self):
        host = Path('/fixture/electerm-web')
        tty = Terminal('\n\n')
        with patch.object(q, 'source_candidates', return_value=[host]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'systemd_candidates', return_value=['custom.service']), patch.object(
            q, 'source_registered', return_value=True
        ), patch.object(q.manager, 'run') as run:
            q.wizard(tty)
            self.assertIn('upgrade', run.call_args.args)
            self.assertIn('--online-update', run.call_args.args)
            self.assertNotIn('--tianai', run.call_args.args)
        self.assertNotIn('Prepare Tianai Java?', tty.writer.getvalue())
        self.assertIn('(Y/n) [Y]', tty.writer.getvalue())

    def test_ambiguous_or_missing_paths(self):
        paths = [Path('/one'), Path('/two')]
        self.assertEqual(q.choose_path(Terminal('2\n'), paths, 'Host'), paths[1])
        self.assertEqual(q.choose_path(Terminal('/manual\n'), [], 'Host'), Path('/manual'))
        with self.assertRaises(q.manager.InstallError):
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

    def test_auto_mode_other_allows_new_or_exit(self):
        with patch.object(q, 'source_candidates', return_value=[Path('/fixture')]), patch.object(
            q, 'compose_candidates', return_value=[]
        ), patch.object(q, 'source_registered', return_value=False), patch.object(
            q.manager, 'run'
        ) as run:
            q.wizard(Terminal('other\n0\n'))
            run.assert_not_called()

    def test_registered_compose_defaults_upgrade(self):
        path = Path('/fixture/compose.yml')
        with patch.object(q, 'source_candidates', return_value=[]), patch.object(
            q, 'compose_candidates', return_value=[path]
        ), patch.object(q, 'compose_registered', return_value=True), patch.object(
            q, 'compose_project', return_value='existing-project'
        ), patch.object(q.manager, 'run') as run:
            q.wizard(Terminal('\n\n'))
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

    def test_fresh_config_private_and_pinned(self):
        with tempfile.TemporaryDirectory() as root:
            dest = Path(root) / 'new'
            with patch.object(q.shutil, 'which', return_value='/usr/bin/docker'), patch.object(
                q.manager, 'run'
            ) as run, patch.dict(os.environ, {'SERVER_PASS': 'fixture-overridden'}):
                q.create_new(Terminal(str(dest) + '\n8090\n\ny\n\n'))
                self.assertNotIn('SERVER_PASS', os.environ)
            env = (dest / '.env').read_text()
            self.assertNotIn('fixture-overridden', env)
            self.assertIn('ELECTERM_WEB_TAG=6.3.6', env)
            self.assertIn('ELECTERM_WEB_PORT=8090', env)
            self.assertEqual((dest / '.env').stat().st_mode & 0o777, 0o600)
            self.assertRegex(
                (dest / 'compose.yml').read_text(), r'^name: electerm-captcha-[a-f0-9]{12}\n'
            )
            self.assertGreater(len(env.splitlines()[0].split('=', 1)[1]), 32)
            self.assertEqual(run.call_count, 2)

    def test_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as root, patch.object(
            q.shutil, 'which', return_value='/usr/bin/docker'
        ), patch.object(q.manager, 'run'):
            with self.assertRaises(q.manager.InstallError):
                q.create_new(Terminal(root + '\n'))


if __name__ == '__main__':
    unittest.main()
