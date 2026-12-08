"""Quick installer tests; never touch real host configuration or containers."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import quick_install as q


class Terminal:
    def __init__(self, data):
        self.reader=io.StringIO(data)
        self.writer=io.StringIO()
    def readline(self): return self.reader.readline()
    def write(self,s): return self.writer.write(s)
    def flush(self): pass


class QuickInstallTests(unittest.TestCase):
    def test_exit_no_changes(self):
        with patch.object(q,'source_candidates',return_value=[]), patch.object(q,'compose_candidates',return_value=[]), patch.object(q.manager,'run') as run:
            q.wizard(Terminal('0\n'))
            run.assert_not_called()

    def test_source_stopped_dispatch(self):
        path=Path('/fixture/electerm-web')
        with patch.object(q,'source_candidates',return_value=[path]), patch.object(q,'compose_candidates',return_value=[]), patch.object(q.manager,'run') as run:
            q.wizard(Terminal('\n\n\n\ny\nn\n'))
            run.assert_called_once_with('bash',q.manager.ROOT/'install.sh','source','install','--host',str(path),'--stopped')

    def test_docker_upgrade_reuses_project(self):
        path=Path('/fixture/compose.yml')
        with patch.object(q,'source_candidates',return_value=[]), patch.object(q,'compose_candidates',return_value=[path]), patch.object(q,'compose_project',return_value='existing-project'), patch.object(q.manager,'run') as run:
            q.wizard(Terminal('\nupgrade\n\ny\ny\n'))
            run.assert_called_once_with('bash',q.manager.ROOT/'install.sh','docker','upgrade','--compose-file',str(path),'--project-name','existing-project','--tianai')

    def test_cancel_and_eof(self):
        path=Path('/fixture/compose.yml')
        for answers in ('1\ninstall\n1\nn\n','1\ninstall\n1\n'):
            with patch.object(q,'source_candidates',return_value=[]), patch.object(q,'compose_candidates',return_value=[path]), patch.object(q,'compose_project',return_value=None), patch.object(q.manager,'run') as run:
                with self.assertRaises(q.manager.InstallError): q.wizard(Terminal(answers))
                run.assert_not_called()

    def test_fresh_config_private_and_pinned(self):
        with tempfile.TemporaryDirectory() as root:
            dest=Path(root)/'new'
            with patch.object(q.shutil,'which',return_value='/usr/bin/docker'), patch.object(q.manager,'run') as run, patch.dict(os.environ,{'SERVER_PASS':'fixture-overridden'}):
                q.create_new(Terminal(str(dest)+'\n8090\n\ny\n'))
                self.assertNotIn('SERVER_PASS',os.environ)
            env=(dest/'.env').read_text()
            self.assertNotIn('fixture-overridden',env)
            self.assertIn('ELECTERM_WEB_TAG=6.3.6',env)
            self.assertIn('ELECTERM_WEB_PORT=8090',env)
            self.assertEqual((dest/'.env').stat().st_mode & 0o777,0o600)
            self.assertRegex((dest/'compose.yml').read_text(),r'^name: electerm-captcha-[a-f0-9]{12}\n')
            self.assertGreater(len(env.splitlines()[0].split('=',1)[1]),32)
            self.assertEqual(run.call_count,2)

    def test_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as root, patch.object(q.shutil,'which',return_value='/usr/bin/docker'), patch.object(q.manager,'run'):
            with self.assertRaises(q.manager.InstallError):
                q.create_new(Terminal(root+'\n'))


if __name__=='__main__':
    unittest.main()
