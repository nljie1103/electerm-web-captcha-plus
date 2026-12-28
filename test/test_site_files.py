"""Nginx files only root may look at: BT/aaPanel closes its site directories
to every other user, and the installer runs as an ordinary administrator.

Root's answers are mocked; tools/ci/integration/proxy-login.sh (panel) runs
the real commands against closed directories.
"""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config
from manager import common
from proxy_repair import site_files

MAIN = '/www/server/nginx/conf/nginx.conf'
VHOSTS = '/www/server/panel/vhost/nginx'
SITE = f'{VHOSTS}/login.example.test.conf'
PROXY = f'{VHOSTS}/proxy/login.example.test/abc_login.example.test.conf'
FILE, CLOSED, LINK, SHARED = 0o100600, 0o40600, 0o120777, 0o40775


class ClosedDirectories(unittest.TestCase):
    def setUp(self):
        self.modes = {SITE: FILE, PROXY: FILE, VHOSTS: CLOSED, '/www/server/panel/vhost': CLOSED}
        self.owners, self.links, self.asked = {}, {}, []

    def run_as_root(self, *args, capture=False):
        self.assertEqual((args[0], capture), ('sudo', True))
        paths = args[args.index('--') + 1 :]
        self.asked.append((args[1], len(paths)))
        if args[1] == 'readlink':
            self.assertEqual(args[2:4], ('-e', '--'))
            return ''.join(f'{self.links.get(p, p)}\n' for p in paths)
        self.assertEqual(args[1:4], ('stat', '-c', '%u %g %f'))
        return ''.join(f'{self.owners.get(p, 0)} 0 {self.modes.get(p, 0o40755):x}\n' for p in paths)

    def trusted(self, *names, call=None):
        with patch.object(common, 'run', self.run_as_root), patch.object(
            site_files, 'closed', lambda name: str(name).startswith('/www/server/panel/vhost/')
        ), patch.object(proxy_config, 'root_owned'):
            return call() if call else site_files.root_owned_only(names)

    def refused(self, *names):
        with self.assertRaises(ValueError) as caught:
            self.trusted(*names)
        self.assertEqual(caught.exception.code, 'nginx-tree-untrusted')
        return caught.exception.detail

    def test_the_administrators_sudo_looks_at_all_of_them_at_once(self):
        self.assertEqual(self.trusted(SITE, PROXY), {SITE: Path(SITE), PROXY: Path(PROXY)})
        self.assertEqual([command for command, _ in self.asked], ['readlink', 'stat'])

    def test_every_directory_and_the_file_must_be_roots_alone(self):
        for place, change in (
            (SITE, {'owners': 1000}),
            (SITE, {'modes': 0o100666}),
            (VHOSTS, {'owners': 1000}),
            ('/www/server', {'modes': SHARED}),
        ):
            with self.subTest(place=place, change=change):
                self.setUp()
                for table, value in change.items():
                    getattr(self, table)[place] = value
                detail = self.refused(SITE)
                self.assertEqual((detail['directive'], detail['file']), (place, SITE))

    def test_a_link_is_followed_and_both_ends_are_checked(self):
        target = '/srv/sites/login.conf'
        self.links[SITE], self.modes[SITE], self.modes[target] = target, LINK, FILE
        self.assertEqual(self.trusted(SITE), {SITE: Path(target)})
        self.owners[target] = 1000
        self.assertEqual(self.refused(SITE)['directive'], target)
        self.owners = {SITE: 1000}
        with self.assertRaisesRegex(common.InstallError, 'Untrusted configuration link'):
            self.trusted(SITE)

    def test_an_answer_that_does_not_fit_is_refused(self):
        self.links[SITE] = SITE + '\n/etc/other'
        with self.assertRaisesRegex(common.InstallError, 'Unexpected answer'):
            self.trusted(SITE)

        def gone(*args, **_):
            raise subprocess.CalledProcessError(1, args)

        with patch.object(self, 'run_as_root', gone), self.assertRaises(
            common.InstallError
        ) as caught:
            self.trusted(SITE)
        self.assertEqual(caught.exception.code, 'nginx-tree-untrusted')

    def test_the_layout_and_real_site_file_are_known(self):
        files = {MAIN: 'http {}', PROXY: 'location / {}'}
        found = self.trusted(call=lambda: self.layout(files, PROXY))
        self.assertEqual(found, ('panel', Path(PROXY)))
        with self.assertRaisesRegex(common.InstallError, 'Missing active'):
            self.trusted(call=lambda: self.layout(files, SITE))

    def layout(self, files, name):
        with patch.object(Path, 'lstat', return_value=type('S', (), {'st_uid': 0})()):
            return site_files.layout(files, name)

    def test_only_a_refusal_means_closed(self):
        for error, closed in (
            (PermissionError(13, 'no'), True),
            (FileNotFoundError(2, 'no'), False),
        ):
            with patch.object(Path, 'stat', side_effect=error):
                self.assertIs(site_files.closed(SITE), closed)


if __name__ == '__main__':
    unittest.main()
