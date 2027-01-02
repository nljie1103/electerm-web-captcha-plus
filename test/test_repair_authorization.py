"""Install-time web repair authorization: inference, confirmation, F20 (offline)."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config  # noqa: E402
from manager import common, consent, host_env
from proxy_repair import env_file, nginx_route, repair_plan, root_helper, terminal_setup


def vhost(name, port=5577, listen='443 ssl'):
    return f"""server {{
    listen {listen};
    server_name {name};
    location / {{
        proxy_pass http://127.0.0.1:{port};
        proxy_set_header Host $host;
    }}
}}
"""


def dump(*sites, main='/etc/nginx/nginx.conf'):
    parts = [f'# configuration file {main}:\nhttp {{ include /etc/nginx/sites-enabled/*; }}\n']
    for index, text in enumerate(sites):
        parts.append(f'# configuration file /etc/nginx/sites-enabled/site{index}:\n{text}')
    return ''.join(parts)


class InferenceTests(unittest.TestCase):
    def test_origin_hostname_accepts_only_canonical_https(self):
        cases = {
            'https://electerm.example': 'electerm.example',
            'https://electerm.example/': None,
            'https://electerm.example:8443': 'electerm.example',
            'https://electerm.example:443': None,
            'https://user@electerm.example': None,
            'http://electerm.example': None,
            'https://Electerm.example': None,
            '': None,
        }
        for origin, expected in cases.items():
            with self.subTest(origin=origin):
                self.assertEqual(repair_plan.origin_hostname({'PUBLIC_ORIGIN': origin}), expected)

    def test_tls_proxy_hostnames_lists_only_matching_tls_sites(self):
        files = proxy_config.split_dump(
            dump(
                vhost('electerm.example'),
                vhost('plain.example', listen='80'),
                vhost('other-port.example', port=8080),
                vhost('a.example b.example *.wild.example'),
            )
        )
        self.assertEqual(
            proxy_config.candidate_hostnames(files, 5577),
            ['a.example', 'b.example', 'electerm.example'],
        )

    def test_syntax_nginx_accepts_in_unrelated_files_is_no_obstacle(self):
        # Inline Lua, ${variables}, quotes inside a word and a brace that ends one.
        unrelated = (
            'server { listen 80; server_name lua.example;\n'
            '  location / { content_by_lua_block { local t = {a = "}"} -- } it\'s\n ngx.say([[ } ]]) } }\n'
            '  location ~ ^/x { set $y ${host}z; if ($http_user_agent ~* "a|b") { return 403; } add_header X it\'s; }\n}\n'
        )
        files = proxy_config.split_dump(dump(unrelated, vhost('electerm.example')))
        self.assertEqual(proxy_config.candidate_hostnames(files, 5577), ['electerm.example'])


class DetectRouteTests(unittest.TestCase):
    def detect(self, text, env=None, domain=None):
        """(domain, source, nginx, config, layout) of the first site found."""
        found = self.sites(text, env, domain)
        first = found['sites'][0]
        return first['domain'], found['source'], found['nginx'], first['config'], found['layout']

    def test_public_origin_wins(self):
        result = self.detect(
            dump(vhost('electerm.example'), vhost('other.example')),
            {'PUBLIC_ORIGIN': 'https://electerm.example'},
        )
        self.assertEqual(result[:2], ('electerm.example', 'PUBLIC_ORIGIN'))
        self.assertEqual(result[3], Path('/etc/nginx/sites-enabled/site0'))
        self.assertEqual(result[4], 'system')

    def test_unique_nginx_site_needs_no_input(self):
        result = self.detect(dump(vhost('electerm.example')))
        self.assertEqual(result[:2], ('electerm.example', 'Nginx'))

    def sites(self, text, env=None, domain=None):
        with patch.object(
            nginx_route, 'running_nginx', return_value=(Path('/usr/sbin/nginx'), [])
        ), patch.object(
            nginx_route, 'loaded_files', return_value=proxy_config.split_dump(text)
        ), patch.object(proxy_config, 'root_owned'), patch.object(
            Path, 'lstat', return_value=SimpleNamespace(st_uid=0)
        ):
            return nginx_route.detect_sites(env or {}, 5577, domain)

    def test_sites_that_carry_this_deployments_proof_are_found_again(self):
        """After a repair, authorizing, upgrading the helper or repairing again."""
        helper = Path('/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper')
        ours = proxy_config.PRIVATE_DIR / (helper.parent.name + '.conf')
        other = proxy_config.PRIVATE_DIR / 'fedcba9876543210.conf'
        plain = dump(vhost('one.example'))

        def proved(include):
            at = plain.index('proxy_pass http://127.0.0.1:5577;') + len(
                'proxy_pass http://127.0.0.1:5577;'
            )
            return (
                plain[:at]
                + proxy_config.include_line(include)
                + plain[at:]
                + f'\n# configuration file {include}:\n'
                + proxy_config.private_header('a' * 64)
            )

        def planned(text, domain=None):
            files = proxy_config.split_dump(text)
            with patch.object(
                nginx_route, 'running_nginx', return_value=(Path('/usr/sbin/nginx'), [])
            ), patch.object(nginx_route, 'loaded_files', return_value=files), patch.object(
                proxy_config, 'root_owned'
            ), patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0)):
                return nginx_route.planned_sites({}, 5577, domain, helper)

        for text in (plain, proved(ours)):
            self.assertEqual([s['domain'] for s in planned(text)['sites']], ['one.example'])
        # The proof of another deployment is not ours to ignore.
        with self.assertRaisesRegex(common.InstallError, 'already sets a proxy proof header'):
            planned(proved(other))
        with self.assertRaisesRegex(common.InstallError, 'two.example does not proxy'):
            planned(proved(ours), 'two.example')

    def test_several_sites_of_one_deployment_are_one_plan_without_a_question(self):
        result = self.detect(dump(vhost('one.example'), vhost('two.example')))
        self.assertEqual(result[:2], ('one.example', 'Nginx'))
        found = self.sites(dump(vhost('one.example'), vhost('two.example')))
        self.assertEqual([s['domain'] for s in found['sites']], ['one.example', 'two.example'])
        self.assertEqual(
            [s['config'] for s in found['sites']],
            [Path('/etc/nginx/sites-enabled/site0'), Path('/etc/nginx/sites-enabled/site1')],
        )
        self.assertEqual(found['skipped'], [])

    def test_several_names_in_one_server_block(self):
        found = self.sites(dump(vhost('one.example two.example')))
        self.assertEqual(
            [(s['domain'], s['config'].name) for s in found['sites']],
            [('one.example', 'site0'), ('two.example', 'site0')],
        )

    def test_a_site_that_fails_the_checks_is_skipped_and_named(self):
        unsafe = vhost('bad.example').replace(
            'proxy_set_header Host $host;',
            'proxy_set_header Host $host;\n        set_real_ip_from 0.0.0.0/0;\n        real_ip_header X-Forwarded-For;',
        )
        found = self.sites(dump(vhost('good.example'), unsafe))
        self.assertEqual([s['domain'] for s in found['sites']], ['good.example'])
        self.assertEqual([d for d, _ in found['skipped']], ['bad.example'])

    def test_public_origin_keeps_the_other_hostnames_out_and_says_why(self):
        found = self.sites(
            dump(vhost('electerm.example'), vhost('other.example')),
            {'PUBLIC_ORIGIN': 'https://electerm.example'},
        )
        self.assertEqual([s['domain'] for s in found['sites']], ['electerm.example'])
        self.assertEqual([d for d, _ in found['skipped']], ['other.example'])
        self.assertIn('PUBLIC_ORIGIN', found['skipped'][0][1])

    def test_separate_deployments_are_never_merged_by_shared_names(self):
        # Another backend port is another deployment: its sites are not ours.
        found = self.sites(dump(vhost('one.example'), vhost('two.example', port=6677)))
        self.assertEqual([s['domain'] for s in found['sites']], ['one.example'])

    def test_the_repaired_site_of_another_deployment_is_no_obstacle(self):
        # Its private include is root's alone: looking at it fails for the
        # deployment user, as it did for a second source installation.
        include = proxy_config.PRIVATE_DIR / 'ffffffffffffffff.conf'
        header = 'proxy_set_header X-Electerm-Proxy-Token secret;\n'
        text = dump(vhost('one.example'), vhost('two.example', port=6677)) + (
            f'# configuration file {include}:\n{header}\n'
        )

        def sites(root, include_mode='8180'):
            """What detection finds; root answers for the closed directory."""

            def refuse(path, **_):
                if path.parent == proxy_config.PRIVATE_DIR:
                    raise PermissionError(13, 'Permission denied', str(path))
                return SimpleNamespace(st_uid=0, st_mode=0o100644)

            def run(*args, **_):
                self.assertEqual(args[0], 'sudo')
                paths = args[args.index('--') + 1 :]
                if args[1] == 'readlink':
                    return ''.join(f'{p}\n' for p in paths)
                return ''.join(
                    f'{root} 0 {include_mode if p == str(include) else "41ed"}\n' for p in paths
                )

            with patch.object(
                nginx_route, 'running_nginx', return_value=(Path('/usr/sbin/nginx'), [])
            ), patch.object(
                nginx_route, 'loaded_files', return_value=proxy_config.split_dump(text)
            ), patch.object(proxy_config, 'root_owned'), patch.object(
                Path, 'lstat', refuse
            ), patch.object(Path, 'stat', refuse), patch.object(common, 'run', run):
                return nginx_route.detect_sites({}, 5577)

        self.assertEqual([s['domain'] for s in sites(0)['sites']], ['one.example'])
        # Not looking away: what root sees must be root's alone as well.
        for case in ((1000,), (0, '81b6')):
            with self.assertRaises(ValueError) as caught:
                sites(*case)
            self.assertEqual(caught.exception.code, 'nginx-tree-untrusted')

    def test_no_matching_site_is_reported(self):
        with self.assertRaisesRegex(common.InstallError, 'no HTTPS Nginx site'):
            self.detect(dump(vhost('electerm.example', port=8080)))

    def test_origin_must_match_the_chosen_site(self):
        with self.assertRaises((common.InstallError, ValueError)):
            self.detect(dump(vhost('other.example')), {'PUBLIC_ORIGIN': 'https://electerm.example'})


MASTER = b'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf'


class NginxBinaryTests(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.object(proxy_config, 'root_owned'),
            patch.object(proxy_config, 'process', lambda pid, *a: {'title': MASTER}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def active(self, returncode=0):
        return patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=returncode)
        )

    def test_reads_the_running_binary_through_sudo(self):
        # F20: /proc/<pid>/exe of a root process is unreadable to the deployment user.
        calls = []

        def run(*args, capture=False, **kwargs):
            calls.append(args)
            if args[:2] == ('systemctl', 'show'):
                return 'MainPID=4242\nControlGroup=/system.slice/nginx.service\n'
            return '/www/server/nginx/sbin/nginx\n'

        with self.active(), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'select_master', return_value=(4242, {}, 'main')
        ) as select, patch.object(proxy_config, 'root_owned') as owned:
            # nginx -T repeats the running master's own options.
            self.assertEqual(
                nginx_route.running_nginx(),
                (
                    Path('/www/server/nginx/sbin/nginx'),
                    ['-c', '/www/server/nginx/conf/nginx.conf'],
                ),
            )
        select.assert_called_once_with(4242, set())
        self.assertIn(('sudo', 'readlink', '-e', '--', '/proc/4242/exe'), calls)
        owned.assert_called_once_with(Path('/www/server/nginx/sbin/nginx'))

    def test_generated_unit_without_main_pid_uses_its_control_group(self):
        # The BT/aaPanel arrangement: nginx.service runs, but MainPID is 0.
        def run(*args, capture=False, **kwargs):
            if args[:2] == ('systemctl', 'show'):
                return 'MainPID=0\nControlGroup=/system.slice/nginx.service\n'
            return '/www/server/nginx/sbin/nginx\n'

        with self.active(), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'unit_processes', return_value={7, 8}
        ) as members, patch.object(
            proxy_config, 'select_master', return_value=(7, {}, 'unit')
        ) as select:
            self.assertEqual(nginx_route.nginx_master(), (7, 'unit'))
            self.assertEqual(nginx_route.running_nginx()[0], Path('/www/server/nginx/sbin/nginx'))
        members.assert_called_with('/system.slice/nginx.service')
        select.assert_called_with(0, {7, 8})

    def test_no_nginx_at_all_or_a_replaced_binary_is_explained(self):
        with self.active(3), patch.object(Path, 'iterdir', return_value=[]):
            with self.assertRaisesRegex(
                common.InstallError, 'nginx.service is not running.*no other'
            ):
                nginx_route.running_nginx()

        def show(*args, capture=False, **kwargs):
            return 'MainPID=0\nControlGroup=/system.slice/nginx.service\n'

        with self.active(), patch.object(common, 'run', side_effect=show), patch.object(
            proxy_config, 'unit_processes', return_value=set()
        ), patch.object(Path, 'iterdir', return_value=[]):
            with self.assertRaisesRegex(common.InstallError, 'started outside systemd'):
                nginx_route.running_nginx()

        def run(*args, capture=False, **kwargs):
            if args[0] == 'sudo':
                raise subprocess.CalledProcessError(1, args)
            return 'MainPID=4242\n'

        with self.active(), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'select_master', return_value=(4242, {}, 'main')
        ):
            with self.assertRaisesRegex(common.InstallError, 'reload Nginx'):
                nginx_route.running_nginx()

    def test_nginx_warnings_are_not_shown_and_errors_are(self):
        # The reported terminal output: warnings about unrelated sites.
        done = SimpleNamespace(
            returncode=0,
            stdout=dump(vhost('electerm.example')),
            stderr='nginx: [warn] conflicting server name "x.example" on 0.0.0.0:443, ignored\n',
        )
        with patch.object(nginx_route.subprocess, 'run', return_value=done) as run:
            files = nginx_route.loaded_files(Path('/usr/sbin/nginx'), ['-c', '/opt/n.conf'])
        self.assertEqual(run.call_args.args[0][-3:], ['-c', '/opt/n.conf', '-T'])
        self.assertIn('/etc/nginx/sites-enabled/site0', files)
        done.returncode, done.stderr = 1, 'nginx: [emerg] unknown directive "x" in /etc/nginx/a:3\n'
        with patch.object(nginx_route.subprocess, 'run', return_value=done):
            with self.assertRaisesRegex(
                common.InstallError, r'unknown directive "x" in /etc/nginx/a:3'
            ):
                nginx_route.loaded_files(Path('/usr/sbin/nginx'))


class DaemonCandidateTests(unittest.TestCase):
    """A master outside nginx.service (the helper verifies it fully)."""

    def find(self, table, namespaces=None):
        with tempfile.TemporaryDirectory() as proc:
            for pid in [*table, 'stat']:
                (Path(proc) / str(pid)).mkdir()
            (Path(proc) / 'self' / 'ns').mkdir(parents=True)
            (Path(proc) / 'self' / 'ns' / 'mnt').symlink_to('mnt:[1]')
            with patch.object(
                proxy_config, 'process', lambda pid, proc: table.get(pid)
            ), patch.object(
                nginx_route,
                'read_link',
                lambda pid, name, ask: (namespaces or {}).get(int(pid), 'mnt:[1]'),
            ):
                return nginx_route.daemon_candidate(
                    common.InstallError('started outside systemd'), Path(proc)
                )

    def master(self, **changes):
        return {'root': True, 'ppid': 1, 'start': 1, 'title': MASTER, **changes}

    def test_the_one_master_is_found_whatever_its_path(self):
        worker = self.master(ppid=40, title=b'nginx: worker process')
        self.assertEqual(self.find({40: self.master(), 41: worker}), (40, 'daemon'))
        custom = self.master(title=b'nginx: master process /opt/nginx/sbin/nginx')
        self.assertEqual(self.find({40: custom, 41: worker}), (40, 'daemon'))

    def test_none_several_or_one_in_a_container_is_explained(self):
        with self.assertRaisesRegex(common.InstallError, 'started outside systemd'):
            self.find({40: self.master(root=False)})
        with self.assertRaisesRegex(common.InstallError, 'more than one Nginx'):
            self.find({40: self.master(), 42: self.master()})
        with self.assertRaisesRegex(common.InstallError, 'runs in a container'):
            self.find({40: self.master(ppid=900)}, {40: 'mnt:[7]'})
        # A container's master beside the host's own is not the host's.
        self.assertEqual(
            self.find({40: self.master(ppid=900), 42: self.master()}, {40: 'mnt:[7]'}),
            (42, 'daemon'),
        )


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        consent.reset()
        self.settings = Path('/nonexistent-settings')
        self.args = SimpleNamespace(host='/srv/electerm-web', systemd='electerm-web.service')
        self.env = {'HOST': '127.0.0.1', 'PUBLIC_ORIGIN': 'https://electerm.example'}

    def configure(self, answers, domain=None, detect=None):
        route = (
            'electerm.example',
            'PUBLIC_ORIGIN',
            Path('/usr/sbin/nginx'),
            Path('/etc/nginx/sites-enabled/site0'),
            'system',
            None,
        )
        tty = mock_open(read_data=''.join(answers))
        # Answers from memory, as io.StringIO: nothing is waiting at a terminal.
        tty.return_value.fileno.side_effect = io.UnsupportedOperation
        installs = []
        with patch.object(
            host_env, 'detect_host', return_value=Path('/srv/electerm-web')
        ), patch.object(
            repair_plan,
            'live_env',
            return_value=(Path('/srv/electerm-web/.env'), '', self.env, 5577),
        ), patch.object(
            nginx_route,
            'detect_sites',
            side_effect=lambda *a: (
                detect(*a)
                if detect
                else {
                    'sites': [
                        {
                            'domain': route[0],
                            'config': route[3],
                            'configs': [route[3]],
                            'real_ip': route[5],
                            'ignored': [],
                        }
                    ],
                    'source': route[1],
                    'nginx': route[2],
                    'layout': route[4],
                    'skipped': [],
                }
            ),
        ), patch('builtins.open', tty), patch.object(
            common, 'run', side_effect=lambda *a, **k: installs.append(a) or ''
        ), patch.object(proxy_config, 'root_owned'), patch.object(
            root_helper, 'fixed_sudo'
        ), patch.object(env_file, 'atomic_env'), patch.object(
            Path, 'exists', return_value=False
        ), patch.object(Path, 'is_symlink', return_value=False):
            terminal_setup.configure(self.args, self.settings, domain)
        return installs, ''.join(call.args[0] for call in tty().write.call_args_list)

    def test_one_confirmation_shows_the_inferred_plan_and_grants(self):
        installs, shown = self.configure(['y\n'])
        self.assertIn('electerm.example (PUBLIC_ORIGIN) → 127.0.0.1:5577', shown)
        self.assertIn('/etc/nginx/sites-enabled/site0 (system)', shown)
        self.assertEqual(shown.count('(y/N)'), 1)
        self.assertTrue(any('install' in call and '0440' in call for call in installs))

    def test_default_answer_grants_nothing(self):
        for answer in ('\n', 'n\n'):
            with self.subTest(answer=answer):
                installs, _ = self.configure([answer])
                self.assertEqual([call for call in installs if 'install' in call], [])

    def test_a_source_deployment_behind_two_domains_gets_one_plan_for_both(self):
        found = {
            'kind': 'authorize',
            'helper': Path('/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper'),
            'planfile': Path('/nonexistent-settings/proxy-repair.json'),
            'port': 5577,
            'unit': 'electerm-web.service',
            'web': True,
            'explicit': False,
            'stale': False,
            'domain': 'a.example',
            'domains': ['a.example', 'b.example'],
            'sites': [
                ['a.example', '/etc/nginx/sites-enabled/a'],
                ['b.example', '/etc/nginx/sites-enabled/b'],
            ],
            'skipped': [],
            'nginx': Path('/usr/sbin/nginx'),
            'config': Path('/etc/nginx/sites-enabled/a'),
            'layout': 'system',
        }
        private, written = [], []
        with patch.object(
            terminal_setup.sudo_rule,
            'install_authorization',
            lambda helper, plan, user, web: private.append(plan),
        ), patch.object(
            terminal_setup.env_file,
            'atomic_env',
            lambda path, text: written.append(json.loads(text)),
        ):
            self.assertTrue(terminal_setup.apply(found))
        self.assertEqual(private[0]['sites'], found['sites'])
        self.assertNotIn('domains', private[0])
        self.assertEqual(written[0]['domains'], ['a.example', 'b.example'])
        self.assertEqual(repair_plan.domains(written[0]), ['a.example', 'b.example'])
        self.assertEqual(terminal_setup.facts(found)['domains'], ['a.example', 'b.example'])
        self.assertEqual(repair_plan.domains({'domain': 'a.example'}), ['a.example'])

    def test_explicit_domain_declined_is_an_error(self):
        with self.assertRaisesRegex(common.InstallError, 'declined'):
            self.configure(['n\n'], domain='electerm.example')

    def test_detection_problem_skips_quietly_unless_explicit(self):
        def unsupported(*args):
            raise common.InstallError('no active nginx.service')

        installs, _ = self.configure([], detect=unsupported)
        self.assertEqual(installs, [])
        with self.assertRaisesRegex(common.InstallError, 'no active nginx.service'):
            self.configure([], domain='electerm.example', detect=unsupported)

    def test_terminal_configured_trust_is_left_alone(self):
        self.env = {
            **self.env,
            'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
            'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64,
        }
        installs, shown = self.configure(
            ['y\n'], detect=lambda *a: self.fail('must not inspect Nginx')
        )
        self.assertEqual((installs, shown), ([], ''))


if __name__ == '__main__':
    unittest.main()
