"""Which Nginx master the repair acts on, and BT/aaPanel reverse-proxy sites.

Process tables and control groups here are simulated directory trees;
tools/ci/integration/nginx-repair.sh exercises the same code against a real
systemd, a generated LSB unit with MainPID 0 and a real Nginx.
"""

import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config as pc

STAT = '{pid} ({comm}) S {ppid} 1 1 0 -1 4194560 1 0 0 0 0 0 0 0 20 0 1 0 {start} 1 1 0 0 0\n'


class Processes:
    def __init__(self, root):
        self.proc = Path(root) / 'proc'
        self.cgroup = Path(root) / 'cgroup'

    def add(self, pid, title, uid=0, ppid=1, start=100, comm='nginx'):
        base = self.proc / str(pid)
        base.mkdir(parents=True)
        (base / 'status').write_text(f'Name:\t{comm}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n')
        (base / 'stat').write_text(STAT.format(pid=pid, comm=comm, ppid=ppid, start=start))
        (base / 'cmdline').write_bytes(title.encode() + b'\0' * 8)

    def unit(self, path, pids):
        directory = self.cgroup / path.lstrip('/')
        directory.mkdir(parents=True)
        (directory / 'cgroup.procs').write_text(''.join(f'{p}\n' for p in pids))


class SelectMasterTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.p = Processes(work.name)
        self.bt = 'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf'

    def select(self, main, members):
        return pc.select_master(main, members, self.p.proc)

    def test_native_unit_main_pid(self):
        self.p.add(10, 'nginx: master process /usr/sbin/nginx -g daemon on; master_process on;')
        pid, found, how = self.select(10, set())
        self.assertEqual((pid, how, found['start']), (10, 'main', 100))

    def test_main_pid_that_is_not_a_root_master_is_refused(self):
        self.p.add(11, 'nginx: worker process', uid=33)
        self.p.add(12, 'nginx: master process /usr/sbin/nginx', uid=1000)
        for pid in (11, 12, 13):
            with self.subTest(pid=pid), self.assertRaises(pc.ConfigError):
                self.select(pid, set())

    def test_generated_lsb_unit_without_main_pid(self):
        # The reported BT/aaPanel condition: Nginx runs, nginx.service MainPID=0.
        self.p.add(20, self.bt)
        self.p.add(21, 'nginx: worker process', uid=1001, ppid=20)
        self.p.add(22, 'nginx: cache manager process', uid=1001, ppid=20)
        self.p.unit('/system.slice/nginx.service', [20, 21, 22])
        members = pc.unit_processes('/system.slice/nginx.service', self.p.cgroup)
        self.assertEqual(members, {20, 21, 22})
        pid, found, how = self.select(0, members)
        self.assertEqual((pid, how), (20, 'unit'))
        self.assertTrue(found['title'].startswith(pc.MASTER_TITLE))

    def test_cgroup_v1_systemd_hierarchy(self):
        self.p.add(20, self.bt)
        self.p.unit('/systemd/system.slice/nginx.service', [20])
        self.assertEqual(pc.unit_processes('/system.slice/nginx.service', self.p.cgroup), {20})

    def test_master_outside_the_unit_is_refused_with_the_reason(self):
        # Started outside systemd (for example by a panel running the init
        # script directly): a master exists, but not in nginx.service.
        self.p.add(30, self.bt)
        with self.assertRaisesRegex(pc.ConfigError, 'started outside systemd') as caught:
            self.select(0, set())
        self.assertEqual(caught.exception.code, 'nginx-unavailable')

    def test_two_masters_in_the_unit_are_ambiguous(self):
        self.p.add(40, self.bt)
        self.p.add(41, self.bt, start=200)
        with self.assertRaisesRegex(pc.ConfigError, 'more than one'):
            self.select(0, {40, 41})

    def test_non_root_process_titled_like_a_master_is_ignored(self):
        self.p.add(50, self.bt, uid=1000)
        self.p.add(51, self.bt)
        self.assertEqual(self.select(0, {50, 51})[0], 51)

    def test_unit_without_processes_has_no_members(self):
        # An init script started outside systemd leaves nginx.service active
        # (RemainAfterExit) with no process, and systemd reports no control
        # group: the reason given is then the master outside the unit.
        self.p.add(30, self.bt)
        self.assertEqual(pc.unit_processes('', self.p.cgroup), set())
        with self.assertRaisesRegex(pc.ConfigError, 'started outside systemd'):
            self.select(0, pc.unit_processes('', self.p.cgroup))

    def test_unexpected_control_groups_are_refused(self):
        for cgroup in (
            'system.slice/nginx.service',
            '/system.slice/../x/nginx.service',
            '/system.slice/other.service',
        ):
            with self.subTest(cgroup=cgroup), self.assertRaises(pc.ConfigError):
                pc.unit_processes(cgroup, self.p.cgroup)

    def test_vanished_process(self):
        self.assertIsNone(pc.process(99, self.p.proc))


class PanelMasterTests(unittest.TestCase):
    """A master the BT/aaPanel init script started outside nginx.service."""

    prefix, conf = '/www/server/nginx/', '/www/server/nginx/conf/nginx.conf'
    title = (
        'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf'
    )

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.p = Processes(work.name)
        self.binary = self.root / 'nginx'
        self.binary.write_bytes(b'nginx binary')
        self.copy = self.root / 'nginx-copy'
        self.copy.write_bytes(b'nginx binary')
        (self.root / 'fs').mkdir()
        (self.root / 'other-fs').mkdir()
        self.namespaces(self.p.proc / 'self', 'mnt:[1]', 'pid:[2]', self.root / 'fs')
        for patcher in (
            unittest.mock.patch.object(pc, 'PANEL_BINARY', self.binary),
            unittest.mock.patch.object(pc, 'trusted_path'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def namespaces(self, base, mnt, pid, root):
        (base / 'ns').mkdir(parents=True)
        (base / 'ns' / 'mnt').symlink_to(mnt)
        (base / 'ns' / 'pid').symlink_to(pid)
        (base / 'root').symlink_to(root)

    def master(self, pid, exe=None, mnt='mnt:[1]', root=None, **kwargs):
        self.p.add(pid, kwargs.pop('title', self.title), **kwargs)
        base = self.p.proc / str(pid)
        self.namespaces(base, mnt, 'pid:[2]', root or self.root / 'fs')
        (base / 'exe').symlink_to(exe or self.binary)

    def find(self, binary=None, prefix=None, conf=None):
        return pc.panel_master(
            binary or self.binary, prefix or self.prefix, conf or self.conf, self.p.proc
        )

    def test_the_one_verified_master_is_used(self):
        self.master(70)
        self.master(71, ppid=70, title='nginx: worker process')
        pid, found, how = self.find()
        self.assertEqual((pid, how), (70, 'panel'))
        self.assertEqual(found['start'], 100)

    def test_a_copy_of_the_binary_is_not_the_panel_binary(self):
        self.master(70, exe=self.copy)
        with self.assertRaisesRegex(pc.ConfigError, 'no root BT/aaPanel Nginx master'):
            self.find()

    def test_masters_in_another_namespace_or_root_are_refused(self):
        for case, kwargs in (
            ('mount namespace', {'mnt': 'mnt:[9]'}),
            ('root directory', {'root': self.root / 'other-fs'}),
        ):
            with self.subTest(case=case):
                pid = 80 if case == 'mount namespace' else 81
                self.master(pid, **kwargs)
                with self.assertRaises(pc.ConfigError):
                    self.find()

    def test_non_root_or_attached_processes_are_ignored(self):
        self.master(90, uid=1000)
        self.master(91, ppid=4242)
        with self.assertRaises(pc.ConfigError):
            self.find()

    def test_two_masters_are_ambiguous(self):
        self.master(70)
        self.master(72, start=200)
        with self.assertRaisesRegex(pc.ConfigError, 'More than one'):
            self.find()

    def test_only_the_panel_build_qualifies(self):
        self.master(70)
        with self.assertRaisesRegex(pc.ConfigError, 'not the BT/aaPanel one'):
            self.find(binary=self.copy)
        with self.assertRaisesRegex(pc.ConfigError, 'not the BT/aaPanel build'):
            self.find(prefix='/usr/share/nginx/')
        with self.assertRaisesRegex(pc.ConfigError, 'not the BT/aaPanel build'):
            self.find(conf='/etc/nginx/nginx.conf')

    def test_a_master_with_another_configuration_is_refused(self):
        self.master(
            70, title='nginx: master process /www/server/nginx/sbin/nginx -c /tmp/evil.conf'
        )
        with self.assertRaisesRegex(pc.ConfigError, 'configuration other than'):
            self.find()

    def test_the_binary_and_its_directories_must_be_root_owned(self):
        self.master(70)
        with unittest.mock.patch.object(
            pc, 'trusted_path', side_effect=pc.ConfigError('untrusted', 'nginx-tree-untrusted')
        ), self.assertRaises(pc.ConfigError):
            self.find()


class MasterOptionsTests(unittest.TestCase):
    prefix, conf = '/www/server/nginx/', '/www/server/nginx/conf/nginx.conf'

    def check(self, title):
        pc.master_options(title.encode(), self.prefix, self.conf)

    def test_accepted(self):
        for title in (
            'nginx: master process /www/server/nginx/sbin/nginx',
            'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf',
            'nginx: master process /www/server/nginx/sbin/nginx -cconf/nginx.conf',
            'nginx: master process /usr/sbin/nginx -g daemon on; master_process on;',
        ):
            with self.subTest(title=title):
                self.check(title)

    def test_refused(self):
        for title in (
            'nginx: master process /www/server/nginx/sbin/nginx -c /tmp/nginx.conf',
            'nginx: master process /www/server/nginx/sbin/nginx -p /tmp/',
            'nginx: master process /www/server/nginx/sbin/nginx -p/tmp/',
            'nginx: master process /www/server/nginx/sbin/nginx -c',
        ):
            with self.subTest(title=title), self.assertRaises(pc.ConfigError):
                self.check(title)


VHOST = """server
{
    listen 80;
    listen 443 ssl http2;
    server_name electerm.example;
    ssl_certificate /www/server/panel/vhost/cert/electerm.example/fullchain.pem;
    #PROXY-START
    include /www/server/panel/vhost/nginx/proxy/electerm.example/*.conf;
    #PROXY-END
    location ~ /\\.well-known { allow all; }
}
"""
# As the BT/aaPanel reverse-proxy feature writes it.
PROXY = """#PROXY-START/
location ^~ /
{
    proxy_pass http://127.0.0.1:5577;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header REMOTE-HOST $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_http_version 1.1;
    add_header X-Cache $upstream_cache_status;
    set $static_filecaQ 0;
    if ( $uri ~* "\\.(gif|png|jpg|css|js|woff|woff2)$" )
    {
        set $static_filecaQ 1;
        expires 1m;
    }
    if ( $static_filecaQ = 0 )
    {
        add_header Cache-Control no-cache;
    }
}
#PROXY-END/
"""
MAIN = '/www/server/nginx/conf/nginx.conf'
SITE = '/www/server/panel/vhost/nginx/electerm.example.conf'
PROXY_FILE = '/www/server/panel/vhost/nginx/proxy/electerm.example/0a1b2c3d.conf'


class PanelProxyLocationTests(unittest.TestCase):
    def files(self, proxy=PROXY, vhost=VHOST):
        return {
            MAIN: 'http { include /www/server/panel/vhost/nginx/*.conf; }\n',
            SITE: vhost,
            PROXY_FILE: proxy,
        }

    def test_location_in_the_proxy_subdirectory_is_the_route(self):
        files = self.files()
        name, offset = pc.locate_route(files, 'electerm.example', 5577)
        self.assertEqual(name, PROXY_FILE)
        self.assertEqual(
            files[name][:offset].rstrip()[-len('proxy_pass http://127.0.0.1:5577;') :],
            'proxy_pass http://127.0.0.1:5577;',
        )

    def test_included_names_follow_the_pattern(self):
        files = self.files()
        self.assertEqual(
            pc.included(files, '/www/server/panel/vhost/nginx/proxy/electerm.example/*.conf'),
            [PROXY_FILE],
        )
        self.assertEqual(pc.included(files, '/www/server/panel/vhost/nginx/proxy/other/*.conf'), [])
        self.assertEqual(
            pc.included({MAIN: '', '/www/server/nginx/conf/proxy.conf': ''}, 'proxy.conf'),
            ['/www/server/nginx/conf/proxy.conf'],
        )

    def test_if_blocks_that_could_change_headers_need_review(self):
        for inner in (
            'proxy_set_header X-Real-IP 203.0.113.77;',
            'return 403;',
            'proxy_pass http://127.0.0.1:9;',
            'location /x { }',
        ):
            proxy = PROXY.replace('expires 1m;', inner)
            with self.subTest(inner=inner), self.assertRaises(pc.ConfigError):
                pc.locate_route(self.files(proxy), 'electerm.example', 5577)

    def test_a_second_proxy_location_for_the_site_is_ambiguous(self):
        vhost = VHOST.replace(
            '#PROXY-END',
            'location / { proxy_pass http://127.0.0.1:5577; proxy_set_header Host $host; }',
        )
        with self.assertRaises(pc.ConfigError):
            pc.locate_route(self.files(vhost=vhost), 'electerm.example', 5577)

    def test_a_proxy_file_shared_by_two_server_blocks_is_one_route(self):
        vhost = VHOST + VHOST.replace('listen 80;\n', '')
        name, _ = pc.locate_route(self.files(vhost=vhost), 'electerm.example', 5577)
        self.assertEqual(name, PROXY_FILE)

    def test_layout_accepts_the_proxy_file_as_the_site(self):
        files = self.files()
        name, _ = pc.locate_route(files, 'electerm.example', 5577)
        owned = []
        original = pc.root_owned
        pc.root_owned = owned.append
        try:
            with unittest.mock.patch.object(Path, 'resolve', lambda self: self):
                layout, config = pc.config_layout(files, name)
        finally:
            pc.root_owned = original
        self.assertEqual((layout, config), ('panel', Path(PROXY_FILE)))


if __name__ == '__main__':
    unittest.main()
