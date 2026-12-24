"""Root helper protocol 2 and its include-tree preflight (F2), mocked filesystem owner.

These run as an ordinary user: the "root" owner is the test's own uid and
ownership checks stop at the temporary tree. The real ownership checks, real
sudo and real Nginx are covered by tools/ci/integration/nginx-repair.sh.
"""

import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import proxy_config as pc


def load_helper():
    spec = importlib.util.spec_from_file_location(
        'proxy_root_under_test', SCRIPTS / 'proxy-root.py'
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TreeCase(unittest.TestCase):
    """A temporary Nginx layout whose files count as root-owned when not group/other-writable."""

    def setUp(self):
        # Directories must not be group-writable, whatever the caller's umask.
        previous = os.umask(0o022)
        self.addCleanup(os.umask, previous)
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name).resolve()
        self.conf_dir = self.root / 'etc/nginx'
        self.conf_dir.mkdir(parents=True)
        self.prefix = str(self.root / 'usr/share/nginx') + '/'
        Path(self.prefix).mkdir(parents=True)
        self.conf = str(self.conf_dir / 'nginx.conf')
        top = self.root

        def bounded(path):
            for p in (path, *path.parents):
                if p == top.parent:
                    break
                s = p.stat()
                pc.require(
                    s.st_uid == os.getuid() and not s.st_mode & 0o022,
                    'untrusted',
                    'nginx-tree-untrusted',
                )

        for patcher in (
            patch.object(pc, 'TRUSTED_UID', os.getuid()),
            patch.object(pc, 'root_owned', bounded),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.work.cleanup)

    def write(self, relative, text, mode=0o644):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def closure(self):
        return pc.include_closure(self.conf, self.prefix)

    def refused(self, code):
        with self.assertRaises(pc.ConfigError) as caught:
            self.closure()
        self.assertEqual(caught.exception.code, code)


class IncludeClosureTests(TreeCase):
    def test_order_relative_and_glob_includes_match_nginx(self):
        self.write(
            'etc/nginx/nginx.conf', 'include mime.types;\nhttp {\n  include conf.d/*.conf;\n}\n'
        )
        self.write('etc/nginx/mime.types', 'types { text/html html; }\n')
        self.write('etc/nginx/conf.d/b.conf', 'server_tokens off;\n')
        self.write(
            'etc/nginx/conf.d/a.conf', 'include ' + str(self.root / 'etc/nginx/sites/x') + ';\n'
        )
        self.write('etc/nginx/sites/x', '# x\n')
        self.write('etc/nginx/conf.d/.hidden.conf', 'ignored by glob\n')
        names = list(self.closure())
        d = str(self.conf_dir) + '/'
        self.assertEqual(
            names,
            [self.conf, d + 'mime.types', d + 'conf.d/a.conf', d + 'sites/x', d + 'conf.d/b.conf'],
        )

    def test_group_or_other_writable_file_is_refused(self):
        self.write('etc/nginx/nginx.conf', 'include conf.d/*.conf;\n')
        self.write('etc/nginx/conf.d/evil.conf', 'load_module /tmp/x.so;\n', 0o666)
        self.refused('nginx-tree-untrusted')

    def test_writable_include_directory_is_refused_even_when_empty(self):
        self.write('etc/nginx/nginx.conf', 'include conf.d/*.conf;\n')
        (self.conf_dir / 'conf.d').mkdir()
        (self.conf_dir / 'conf.d').chmod(0o777)
        self.refused('nginx-tree-untrusted')

    def test_symlink_into_a_writable_directory_is_refused(self):
        self.write('etc/nginx/nginx.conf', 'include sites-enabled/*;\n')
        target = self.write('home/user/site', 'server_tokens off;\n')
        (self.root / 'home/user').chmod(0o777)
        (self.conf_dir / 'sites-enabled').mkdir()
        (self.conf_dir / 'sites-enabled/site').symlink_to(target)
        self.refused('nginx-tree-untrusted')

    def test_symlink_inside_trusted_directories_is_followed(self):
        self.write('etc/nginx/nginx.conf', 'include sites-enabled/*;\n')
        target = self.write('etc/nginx/sites-available/site', 'server_tokens off;\n')
        (self.conf_dir / 'sites-enabled').mkdir()
        (self.conf_dir / 'sites-enabled/site').symlink_to(target)
        self.assertEqual(
            self.closure()[str(self.conf_dir / 'sites-enabled/site')], b'server_tokens off;\n'
        )

    def test_missing_include_is_refused(self):
        self.write('etc/nginx/nginx.conf', 'include missing.conf;\n')
        self.refused('nginx-tree-untrusted')

    def test_modules_and_lua_code_must_be_trusted(self):
        self.write('etc/nginx/nginx.conf', 'load_module modules/x.so;\n')
        self.write('usr/share/nginx/modules/x.so', 'elf', 0o666)
        self.refused('nginx-tree-untrusted')
        (self.root / 'usr/share/nginx/modules/x.so').chmod(0o644)
        self.assertEqual(len(self.closure()), 1)
        self.write('etc/nginx/nginx.conf', 'http { init_by_lua_file lua/init.lua; }\n')
        self.write('usr/share/nginx/lua/init.lua', 'x=1', 0o664)
        self.refused('nginx-tree-untrusted')
        self.write('etc/nginx/nginx.conf', 'http { lua_package_path "$prefix/waf/?.lua;;"; }\n')
        (self.root / 'usr/share/nginx/waf').mkdir(mode=0o777)
        (self.root / 'usr/share/nginx/waf').chmod(0o777)
        self.refused('nginx-tree-untrusted')

    def test_unverifiable_configuration_is_refused(self):
        for text in (
            'perl_modules perl/lib;\n',
            'http { content_by_lua_block { ngx.say("x") \n',
            'include a b;\n',
        ):
            with self.subTest(text=text):
                self.write('etc/nginx/nginx.conf', text)
                self.refused('nginx-tree-unsupported')

    def test_wildcard_directories_are_followed_and_every_one_is_checked(self):
        self.write('etc/nginx/nginx.conf', 'include sites/*/x.conf;\n')
        self.write('etc/nginx/sites/a/x.conf', '# a\n')
        self.write('etc/nginx/sites/b/y.conf', '# not matched\n')
        self.assertIn(str(self.conf_dir / 'sites/a/x.conf'), self.closure())
        # b has no x.conf yet; whoever may write there could add one.
        (self.conf_dir / 'sites/b').chmod(0o777)
        self.refused('nginx-tree-untrusted')

    def test_lua_blocks_are_code_and_not_read_as_configuration(self):
        self.write(
            'etc/nginx/nginx.conf',
            'http { init_by_lua_block { x = "}" -- include /tmp/evil;\n y = [[ } ]] } include conf.d/*.conf; }\n',
        )
        self.write('etc/nginx/conf.d/a.conf', '# loaded\n')
        self.assertEqual(len(self.closure()), 2)

    def test_hash_inside_a_word_is_not_a_comment(self):
        self.write('etc/nginx/nginx.conf', 'include conf.d/a#b.conf;\n')
        self.write('etc/nginx/conf.d/a#b.conf', '# loaded\n')
        self.assertIn(str(self.conf_dir / 'conf.d/a#b.conf'), self.closure())


class DumpTests(TreeCase):
    def dump(self, files):
        return b''.join(
            b'# configuration file ' + name.encode() + b':\n' + data + b'\n'
            for name, data in files.items()
        )

    def test_exact_dump_passes_and_spoofed_markers_do_not_split_it(self):
        self.write('etc/nginx/nginx.conf', '# configuration file /etc/shadow:\ninclude a.conf;\n')
        self.write('etc/nginx/a.conf', '')
        files = self.closure()
        pc.verify_dump(self.dump(files), files)

    def test_unverified_missing_or_changed_files_fail(self):
        self.write('etc/nginx/nginx.conf', 'include a.conf;\n')
        self.write('etc/nginx/a.conf', 'x;\n')
        files = self.closure()
        extra = self.dump({**files, '/tmp/other.conf': b'y;\n'})
        missing = self.dump({self.conf: files[self.conf]})
        changed = self.dump({**files, str(self.conf_dir / 'a.conf'): b'z;\n'})
        for dump in (extra, missing, changed, self.dump(files) + b'trailing'):
            with self.subTest(dump=dump), self.assertRaises(pc.ConfigError):
                pc.verify_dump(dump, files)

    def test_nginx_build_paths(self):
        debian = "nginx version: nginx/1.22.1\nconfigure arguments: --with-cc-opt='-g -O2' --prefix=/usr/share/nginx --conf-path=/etc/nginx/nginx.conf --http-log-path=/var/log/nginx/access.log\n"
        self.assertEqual(pc.nginx_paths(debian), ('/usr/share/nginx/', '/etc/nginx/nginx.conf'))
        panel = 'configure arguments: --user=www --group=www --prefix=/www/server/nginx --with-http_ssl_module\n'
        self.assertEqual(
            pc.nginx_paths(panel), ('/www/server/nginx/', '/www/server/nginx/conf/nginx.conf')
        )
        self.assertEqual(
            pc.nginx_paths('configure arguments:\n'),
            ('/usr/local/nginx/', '/usr/local/nginx/conf/nginx.conf'),
        )
        with self.assertRaises(pc.ConfigError):
            pc.nginx_paths('configure arguments: --prefix=nginx\n')


SITE = """server {
    listen 443 ssl;
    server_name fixture.example;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host $host;
    }
}
"""


class HelperTests(TreeCase):
    """proxy-root.py itself, with Nginx, systemctl and chown replaced."""

    def setUp(self):
        super().setUp()
        self.helper = load_helper()
        self.home = self.root / 'usr/local/lib/captcha-plus-proxy/0123456789abcdef'
        self.home.mkdir(parents=True)
        self.private = self.root / 'etc/captcha-plus-nginx'
        self.site = self.write('etc/nginx/sites-available/electerm', SITE)
        self.write('etc/nginx/nginx.conf', 'http {\n    include sites-enabled/*;\n}\n')
        (self.conf_dir / 'sites-enabled').mkdir()
        (self.conf_dir / 'sites-enabled/electerm').symlink_to(self.site)
        self.calls = []
        self.plan = {
            'domain': 'fixture.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': str(self.site),
            'token': 'a' * 64,
            'identity': self.home.name,
        }

        def invoke(*args, output='stdout'):
            self.calls.append(args[1:])
            if args[1:] == ('-V',):
                return (
                    'configure arguments: --prefix='
                    + self.prefix
                    + ' --conf-path='
                    + self.conf
                    + '\n'
                ).encode()
            if args[1:] == ('-T',):
                files = pc.include_closure(self.conf, self.prefix)
                return b''.join(
                    b'# configuration file ' + n.encode() + b':\n' + d + b'\n'
                    for n, d in files.items()
                )
            return b''

        for patcher in (
            patch.object(self.helper, 'HOME', self.home),
            patch.object(self.helper, 'PRIVATE_DIR', self.private),
            patch.object(self.helper, 'invoke', invoke),
            patch.object(self.helper, 'reload_master', lambda *a: self.calls.append(('reload',))),
            # A native nginx.service master (MainPID); reload goes through systemctl.
            patch.object(
                self.helper,
                'verify_nginx',
                lambda p: (1, {'start': 0, 'title': pc.MASTER_TITLE + b'nginx'}, 'main'),
            ),
            patch.object(self.helper, 'root_owned', pc.root_owned),
            patch.object(pc, 'SYSTEM_CONFIG', self.conf_dir),
            patch('os.fchown'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def nginx_parses(self):
        return [c for c in self.calls if c and c[0] in ('-T', '-t')]

    def test_untrusted_include_is_refused_before_nginx_parses_anything(self):
        self.write('etc/nginx/sites-enabled/zz-evil', 'error_log /tmp/marker;\n', 0o666)
        for operation in (self.helper.apply, self.helper.reload_nginx):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(self.helper.Failure) as caught:
                    operation(self.plan)
                self.assertEqual(caught.exception.code, 'nginx-tree-untrusted')
        self.assertEqual(self.nginx_parses(), [])
        self.assertEqual(self.site.read_text(), SITE)

    def test_apply_rollback_commit_and_revoke_restore_the_exact_site(self):
        h = self.helper
        h.apply(self.plan)
        include = self.private / (self.home.name + '.conf')
        self.assertEqual(self.site.read_text().count(pc.include_line(include)), 1)
        self.assertEqual(include.read_text(), pc.private_header('a' * 64))
        self.assertTrue((self.home / 'pending.json').exists())
        with self.assertRaises(h.Failure) as caught:
            h.apply(self.plan)
        self.assertEqual(caught.exception.code, 'repair-pending')
        self.assertTrue(h.rollback(self.plan))
        self.assertEqual(self.site.read_text(), SITE)
        self.assertFalse(include.exists())
        h.apply(self.plan)
        h.commit(self.plan)
        self.assertFalse((self.home / 'pending.json').exists())
        self.assertEqual(list(self.home.glob('backup-*')), [])
        h.apply(self.plan)  # already installed: verified, unchanged
        self.assertFalse((self.home / 'pending.json').exists())
        (self.home / 'plan.json').write_text('{}')
        h.revoke(self.plan)
        self.assertEqual(self.site.read_text(), SITE)
        self.assertFalse(include.exists())
        self.assertFalse(self.home.exists())
        for call in self.calls:
            if call and call[0] in ('-T', '-t'):
                self.assertIn(('-V',), self.calls[: self.calls.index(call)])

    def test_rollback_and_revoke_refuse_a_site_edited_since_the_repair(self):
        h = self.helper
        h.apply(self.plan)
        self.site.write_text(self.site.read_text() + '# edited\n')
        with self.assertRaises(h.Failure) as caught:
            h.rollback(self.plan)
        self.assertEqual(caught.exception.code, 'site-edited')
        with self.assertRaises(h.Failure):
            h.revoke(self.plan)
        self.assertTrue(self.home.exists())

    def test_status_reports_only_fixed_fields(self):
        with patch.object(sys, 'argv', ['helper', 'status']), patch.object(
            os, 'geteuid', return_value=0
        ), patch.object(self.helper, 'load_plan', return_value=self.plan), patch(
            'builtins.print'
        ) as out:
            self.helper.main()
        self.assertEqual(json.loads(out.call_args.args[0]), {'protocol': 2, 'pending': False})

    def run_status(self):
        with patch.object(sys, 'argv', ['helper', 'status']), patch.object(
            os, 'geteuid', return_value=0
        ), patch.object(self.helper, 'load_plan', return_value=self.plan), patch(
            'builtins.print'
        ) as out:
            self.helper.main()
        return out

    def test_an_operation_waits_for_one_already_running(self):
        # Regression (helper-busy race): the update worker's periodic check
        # held the lock while an administrator's repair asked for a check,
        # which failed at once with helper-busy. It now waits for the lock.
        import fcntl
        import threading
        import time

        holder = open(self.home / 'lock', 'w')  # noqa: SIM115 - closed by the timer
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        threading.Timer(0.5, holder.close).start()
        started = time.monotonic()
        out = self.run_status()
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertEqual(json.loads(out.call_args.args[0]), {'protocol': 2, 'pending': False})

    def test_a_lock_held_too_long_is_reported_busy_without_changes(self):
        import fcntl

        holder = open(self.home / 'lock', 'w')  # noqa: SIM115
        self.addCleanup(holder.close)
        fcntl.flock(holder, fcntl.LOCK_EX)
        with patch.object(self.helper, 'LOCK_WAIT', 1):
            with self.assertRaises(self.helper.Failure) as caught:
                self.run_status()
        self.assertEqual(caught.exception.code, 'helper-busy')
        self.assertEqual(self.site.read_text(), SITE)

    def test_operations_are_fixed(self):
        for argv in (
            ['helper'],
            ['helper', 'revoke', 'x'],
            ['helper', 'shell'],
            ['helper', 'apply', '--config=/tmp/x'],
        ):
            with self.subTest(argv=argv), patch.object(sys, 'argv', argv), patch.object(
                os, 'geteuid', return_value=0
            ):
                with self.assertRaises(self.helper.Failure) as caught:
                    self.helper.main()
                self.assertEqual(caught.exception.code, 'invalid-request')
        with patch.object(sys, 'argv', ['helper', 'check']), self.assertRaises(self.helper.Failure):
            self.helper.main()

    def test_protocol_mismatch_fails_closed(self):
        with patch.object(pc, 'PROTOCOL', 1), self.assertRaises(SystemExit), patch(
            'sys.stderr'
        ) as err:
            load_helper()
        self.assertIn(
            'helper-upgrade-required', ''.join(c.args[0] for c in err.write.call_args_list)
        )


SECOND = """server {
    listen 443 ssl;
    server_name second.example third.example;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host $host;
    }
}
server {
    listen 443 ssl;
    server_name fourth.example;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host $host;
    }
}
"""


class MultiSiteHelperTests(HelperTests):
    """One deployment behind several domains: one plan, one proof, every site."""

    def setUp(self):
        super().setUp()
        self.second = self.write('etc/nginx/sites-available/second', SECOND)
        (self.conf_dir / 'sites-enabled/second').symlink_to(self.second)
        self.include = self.private / (self.home.name + '.conf')
        self.line = pc.include_line(self.include)

    def plan_for(self, *names):
        where = {'fixture.example': self.site}
        where.update(
            {n: self.second for n in ('second.example', 'third.example', 'fourth.example')}
        )
        return {**self.plan, 'sites': [[n, str(where[n])] for n in ('fixture.example',) + names]}

    def test_every_site_gets_the_proof_once_and_revoke_removes_all(self):
        h = self.helper
        plan = self.plan_for('second.example', 'third.example', 'fourth.example')
        h.apply(plan)
        self.assertEqual(self.site.read_text().count(self.line), 1)
        # Two names in one server block share its location: one line there.
        self.assertEqual(self.second.read_text().count(self.line), 2)
        self.assertTrue(h.rollback(plan))
        self.assertEqual((self.site.read_text(), self.second.read_text()), (SITE, SECOND))
        self.assertFalse(self.include.exists())
        h.apply(plan)
        h.commit(plan)
        self.assertEqual(list(self.home.glob('backup-*')), [])
        h.apply(plan)  # already installed: nothing changes
        self.assertFalse((self.home / 'pending.json').exists())
        h.revoke(plan)
        self.assertEqual((self.site.read_text(), self.second.read_text()), (SITE, SECOND))
        self.assertFalse(self.include.exists())

    def test_a_domain_added_later_joins_without_touching_the_others(self):
        h = self.helper
        h.apply(self.plan)
        h.commit(self.plan)
        first = self.site.read_text()
        plan = self.plan_for('fourth.example')
        h.apply(plan)
        self.assertEqual(self.site.read_text(), first)
        self.assertEqual(self.second.read_text().count(self.line), 1)
        # Rolling the addition back keeps the proof the first site uses.
        self.assertTrue(h.rollback(plan))
        self.assertTrue(self.include.exists())
        self.assertEqual((self.site.read_text(), self.second.read_text()), (first, SECOND))

    def test_a_proof_outside_the_planned_routes_is_refused(self):
        h = self.helper
        plan = self.plan_for('fourth.example')
        h.apply(plan)
        h.commit(plan)
        # The plan shrinks while the site still carries the proof.
        with self.assertRaises(h.Failure) as caught:
            h.apply(self.plan)
        self.assertEqual(caught.exception.code, 'nginx-site-changed')

    def test_a_planned_domain_served_by_another_file_is_refused(self):
        h = self.helper
        plan = {
            **self.plan,
            'sites': [['fixture.example', str(self.site)], ['fourth.example', str(self.site)]],
        }
        with self.assertRaises(h.Failure) as caught:
            h.apply(plan)
        self.assertEqual(caught.exception.code, 'nginx-site-changed')
        self.assertEqual((self.site.read_text(), self.second.read_text()), (SITE, SECOND))

    def test_inspect_says_per_domain_where_it_is_served_and_whether_it_is_proved(self):
        h = self.helper
        plan = self.plan_for('second.example', 'fourth.example')

        def seen():
            report = h.inspect(plan)
            self.assertEqual((report['protocol'], report['pending']), (h.PROTOCOL, False))
            return {s['domain']: s.get('proof') or s['refused'] for s in report['sites']}

        self.assertEqual(set(seen().values()), {'missing'})
        site = h.inspect(plan)['sites'][0]
        self.assertEqual((site['address'], site['port'], site['ignored']), ('127.0.0.1', 443, []))
        h.apply(plan)
        h.commit(plan)
        self.assertEqual(set(seen().values()), {'active'})
        # A panel writes one site again, without the proof.
        self.second.write_text(SECOND)
        self.assertEqual(
            seen(),
            {'fixture.example': 'active', 'second.example': 'missing', 'fourth.example': 'missing'},
        )

    def test_a_removed_domain_loses_its_proof_and_does_not_block_the_others(self):
        h = self.helper
        plan = self.plan_for('second.example', 'fourth.example')
        h.apply(plan)
        h.commit(plan)
        # One name leaves the file, then the whole file is deleted.
        self.second.write_text(SECOND.replace('fourth.example', 'fifth.example'))
        report = {s['domain']: s for s in h.inspect(plan)['sites']}
        self.assertEqual(report['fourth.example']['refused'], 'nginx-route-missing')
        h.apply(plan)
        h.commit(plan)
        self.assertEqual(self.second.read_text().count(self.line), 1)
        (self.conf_dir / 'sites-enabled/second').unlink()
        self.second.unlink()
        self.site.write_text(SITE)
        h.apply(plan)
        h.commit(plan)
        self.assertEqual(self.site.read_text().count(self.line), 1)
        # None left: the reason is the answer, and nothing changes.
        self.site.write_text(SITE.replace('fixture.example', 'gone.example'))
        with self.assertRaises(h.Failure) as caught:
            h.apply(plan)
        self.assertEqual(caught.exception.code, 'nginx-route-missing')
        self.assertNotIn(self.line, self.site.read_text())
        # Uninstalling still works with whatever is left.
        h.revoke(plan)
        self.assertFalse(self.include.exists())

    def test_a_journal_from_v0_10_0_rolls_back(self):
        h = self.helper
        h.apply(self.plan)
        journal = self.home / 'pending.json'
        record = json.loads(journal.read_text())['files'][0]
        record.pop('config')
        journal.write_text(json.dumps(record))
        self.assertTrue(h.rollback(self.plan))
        self.assertEqual(self.site.read_text(), SITE)
        self.assertFalse(self.include.exists())

    def test_plans_with_invalid_sites_are_refused(self):
        h = self.helper
        good = self.plan_for('fourth.example')
        bad = [
            {**good, 'sites': []},
            {**good, 'sites': good['sites'][::-1]},
            {**good, 'sites': good['sites'] + [good['sites'][1]]},
            {**good, 'sites': good['sites'] + [['x.example', 'relative/site']]},
            {**good, 'sites': [[n, c] for n, c in good['sites']] + [['bad host', str(self.site)]]},
            {**good, 'sites': good['sites'] * 9},
        ]
        plan_file = self.home / 'plan.json'
        with patch.object(h, 'root_owned', lambda path: None):
            for plan in [good] + bad:
                plan_file.write_text(json.dumps(plan))
                plan_file.chmod(0o600)
                if plan is good:
                    self.assertEqual(h.load_plan()['sites'], good['sites'])
                    continue
                with self.subTest(sites=plan['sites']), self.assertRaises(h.Failure):
                    h.load_plan()


class ReleasedHelperTests(unittest.TestCase):
    def test_known_protocol_1_digests_are_the_released_files(self):
        import subprocess

        root = SCRIPTS.parent
        for tag in ('v0.6.6', 'v0.6.7'):
            try:
                helper = subprocess.run(
                    ['git', '-C', str(root), 'show', tag + ':scripts/proxy-root.py'],
                    check=True,
                    stdout=subprocess.PIPE,
                ).stdout
                config = subprocess.run(
                    ['git', '-C', str(root), 'show', tag + ':scripts/proxy_config.py'],
                    check=True,
                    stdout=subprocess.PIPE,
                ).stdout
            except (OSError, subprocess.CalledProcessError):
                self.skipTest('release tags unavailable in this checkout')
            from proxy_repair import root_helper

            self.assertEqual(
                root_helper.RELEASED_HELPERS['helper'].get(hashlib.sha256(helper).hexdigest()), 1
            )
            self.assertEqual(
                root_helper.RELEASED_HELPERS['proxy_config.py'].get(
                    hashlib.sha256(config).hexdigest()
                ),
                1,
            )

    def test_the_previous_release_helper_is_recognized_for_upgrade(self):
        # v0.11.0 changed the helper (several sites per plan). A host with the
        # v0.10.0 files must read as a known protocol-2 release, so the
        # installer replaces them instead of leaving them for manual review.
        import subprocess

        root = SCRIPTS.parent
        try:
            helper, config = (
                subprocess.run(
                    ['git', '-C', str(root), 'show', 'v0.10.0:' + name],
                    check=True,
                    stdout=subprocess.PIPE,
                ).stdout
                for name in ('scripts/proxy-root.py', 'scripts/proxy_config.py')
            )
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('release tags unavailable in this checkout')
        from proxy_repair import root_helper

        for name, data in (('helper', helper), ('proxy_config.py', config)):
            digest = hashlib.sha256(data).hexdigest()
            self.assertEqual(root_helper.RELEASED_HELPERS[name].get(digest), 2, name)


if __name__ == '__main__':
    unittest.main()


class MasterReloadTests(unittest.TestCase):
    """A master without a systemd main PID is reloaded by signal, not by an init script."""

    def setUp(self):
        self.helper = load_helper()
        self.plan = {'nginx': '/www/server/nginx/sbin/nginx'}
        self.found = {'start': 100, 'title': b'nginx: master process /www/server/nginx/sbin/nginx'}

    def reload(self, how, children, start=100, stopping=()):
        """children: the worker PIDs at each look; stopping: old workers' titles, one per look."""
        calls, kills = [], []
        generations = iter(children)
        titles = iter(stopping)

        def process(pid):
            if pid == 20:
                return {'start': start, 'title': b'nginx: master process'}
            return {'start': 1, 'title': next(titles)}

        with patch.object(self.helper, 'nginx_tree', lambda p, found: ({}, [])), patch.object(
            self.helper, 'invoke', lambda *a, **k: calls.append(a) or b''
        ), patch.object(self.helper, 'verify_nginx', lambda p: (20, self.found, how)), patch.object(
            self.helper, 'workers', lambda master: next(generations)
        ), patch.object(self.helper, 'process', process), patch.object(
            self.helper.os, 'kill', lambda pid, sig: kills.append((pid, sig))
        ), patch.object(self.helper.time, 'sleep', lambda s: None):
            self.helper.reload_nginx(self.plan)
        return calls, kills

    def test_native_unit_reloads_through_systemctl(self):
        calls, kills = self.reload('main', [{21}, {21}, {22}, {22}])
        self.assertIn(('/usr/bin/systemctl', 'reload', 'nginx.service'), calls)
        self.assertEqual(kills, [])

    def test_generated_unit_master_gets_sighup_and_new_workers(self):
        calls, kills = self.reload('unit', [{21, 22}, {21, 22}, {21, 22, 23}, {23}])
        self.assertEqual(kills, [(20, self.helper.signal.SIGHUP)])
        self.assertNotIn(('/usr/bin/systemctl', 'reload', 'nginx.service'), calls)

    def test_the_old_workers_stop_accepting_before_anything_is_checked(self):
        working, stopping = b'nginx: worker process', b'nginx: worker process is shutting down'
        looks = iter([{21}, {21, 22}, {21, 22}, {21, 22}, {21, 22}, 'never looked at'])
        # A WebSocket can keep an old worker alive for days; it only has to stop accepting.
        self.reload('main', looks, stopping=[working, working, stopping])
        self.assertEqual(next(looks), 'never looked at')

    def test_reload_without_new_workers_fails(self):
        for how in ('unit', 'main'):
            with self.assertRaises(self.helper.Failure) as caught:
                self.reload(how, [{21}] * 200)
            self.assertEqual(caught.exception.code, 'nginx-unavailable')

    def test_a_replaced_master_is_never_signalled(self):
        with self.assertRaises(self.helper.Failure):
            self.reload('unit', [{21}] * 3, start=999)


class VerifyNginxFallbackTests(unittest.TestCase):
    """nginx.service without a main PID or member, or not running: the master is identified by evidence."""

    def setUp(self):
        self.helper = load_helper()
        self.plan = {'nginx': '/www/server/nginx/sbin/nginx'}
        self.found = {
            'start': 100,
            'title': b'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf',
        }
        self.searched = []

    def verify(self, main_pid, active=True):
        def invoke(*args, output='stdout'):
            if args[1:2] == ('is-active',) and not active:
                raise self.helper.subprocess.CalledProcessError(3, args)
            if args[:2] == ('/usr/bin/systemctl', 'show'):
                return f'MainPID={main_pid}\nControlGroup=\nExecStart=\n'.encode()
            if args[1:] == ('-V',):
                return b'nginx version: nginx/1.26.3\nconfigure arguments: --prefix=/www/server/nginx\n'
            return b''

        def daemon_master(binary):
            self.searched.append(binary)
            return 30, self.found, 'daemon'

        def select(pid, members):
            raise pc.ConfigError('no master in the unit', 'nginx-unavailable')

        with patch.object(self.helper, 'invoke', invoke), patch.object(
            self.helper, 'select_master', select
        ), patch.object(self.helper, 'daemon_master', daemon_master), patch.object(
            self.helper, 'runs_file', lambda pid, binary: True
        ), patch.object(self.helper, 'process', lambda pid: {'start': 100}), patch.object(
            self.helper.Path, 'resolve', lambda path: Path(self.plan['nginx'])
        ):
            return self.helper.verify_nginx(self.plan)

    def test_master_outside_the_unit_is_identified_by_evidence(self):
        self.assertEqual(self.verify(0), (30, self.found, 'daemon'))
        # Another unit (openresty.service) or a manual start: no nginx.service at all.
        self.assertEqual(self.verify(0, active=False), (30, self.found, 'daemon'))
        self.assertEqual(self.searched, [self.plan['nginx']] * 2)

    def test_a_named_main_process_is_never_replaced_by_a_search(self):
        with self.assertRaises(self.helper.Failure) as caught:
            self.verify(55)
        self.assertEqual(caught.exception.code, 'nginx-unavailable')
        self.assertEqual(self.searched, [])
