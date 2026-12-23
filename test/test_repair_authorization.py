"""Install-time web repair authorization: inference, confirmation, F20 (offline)."""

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
            'https://electerm.example:8443': None,
            'http://electerm.example': None,
            'https://Electerm.example': None,
            '': None,
        }
        for origin, expected in cases.items():
            with self.subTest(origin=origin):
                self.assertEqual(nginx_route.origin_hostname({'PUBLIC_ORIGIN': origin}), expected)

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
            nginx_route.tls_proxy_hostnames(files, 5577),
            ['a.example', 'b.example', 'electerm.example'],
        )

    def test_unparseable_unrelated_file_is_skipped(self):
        files = {
            '/etc/nginx/nginx.conf': 'server_name broken {',
            '/etc/nginx/sites-enabled/x': vhost('electerm.example'),
        }
        self.assertEqual(nginx_route.tls_proxy_hostnames(files, 5577), ['electerm.example'])


class DetectRouteTests(unittest.TestCase):
    def detect(self, text, env=None, domain=None, choose=None):
        with patch.object(
            nginx_route, 'nginx_binary', return_value=Path('/usr/sbin/nginx')
        ), patch.object(common, 'run', return_value=text), patch.object(
            proxy_config, 'root_owned'
        ), patch.object(proxy_config, 'root_owned'), patch.object(
            Path, 'lstat', return_value=SimpleNamespace(st_uid=0)
        ):
            return nginx_route.detect_route(env or {}, 5577, domain, choose)

    def test_public_origin_wins(self):
        result = self.detect(
            dump(vhost('electerm.example'), vhost('other.example')),
            {'PUBLIC_ORIGIN': 'https://electerm.example'},
        )
        self.assertEqual(result[:2], ('electerm.example', 'PUBLIC_ORIGIN'))
        self.assertEqual(result[3], Path('/etc/nginx/sites-enabled/site0'))
        self.assertEqual(result[4], 'system')

    def test_unique_nginx_site_needs_no_input(self):
        result = self.detect(
            dump(vhost('electerm.example')), choose=lambda hosts: self.fail('must not ask')
        )
        self.assertEqual(result[:2], ('electerm.example', 'Nginx'))

    def sites(self, text, env=None, domain=None):
        with patch.object(
            nginx_route, 'nginx_binary', return_value=Path('/usr/sbin/nginx')
        ), patch.object(common, 'run', return_value=text), patch.object(
            proxy_config, 'root_owned'
        ), patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0)):
            return nginx_route.detect_sites(env or {}, 5577, domain)

    def test_several_sites_of_one_deployment_are_one_plan_without_a_question(self):
        result = self.detect(
            dump(vhost('one.example'), vhost('two.example')),
            choose=lambda hosts: self.fail('a deployment is never chosen by domain'),
        )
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

    def test_no_matching_site_is_reported(self):
        with self.assertRaisesRegex(common.InstallError, 'no HTTPS Nginx site'):
            self.detect(dump(vhost('electerm.example', port=8080)))

    def test_origin_must_match_the_chosen_site(self):
        with self.assertRaises((common.InstallError, ValueError)):
            self.detect(dump(vhost('other.example')), {'PUBLIC_ORIGIN': 'https://electerm.example'})


class NginxBinaryTests(unittest.TestCase):
    def test_reads_the_running_binary_through_sudo(self):
        # F20: /proc/<pid>/exe of a root process is unreadable to the deployment user.
        calls = []

        def run(*args, capture=False, **kwargs):
            calls.append(args)
            if args[:2] == ('systemctl', 'show'):
                return 'MainPID=4242\nControlGroup=/system.slice/nginx.service\n'
            return '/www/server/nginx/sbin/nginx\n'

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'select_master', return_value=(4242, {}, 'main')
        ) as select, patch.object(proxy_config, 'root_owned') as owned:
            self.assertEqual(nginx_route.nginx_binary(), Path('/www/server/nginx/sbin/nginx'))
        select.assert_called_once_with(4242, set())
        self.assertIn(('sudo', 'readlink', '-e', '--', '/proc/4242/exe'), calls)
        owned.assert_called_once_with(Path('/www/server/nginx/sbin/nginx'))

    def test_generated_unit_without_main_pid_uses_its_control_group(self):
        # The BT/aaPanel arrangement: nginx.service runs, but MainPID is 0.
        def run(*args, capture=False, **kwargs):
            if args[:2] == ('systemctl', 'show'):
                return 'MainPID=0\nControlGroup=/system.slice/nginx.service\n'
            return '/www/server/nginx/sbin/nginx\n'

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'unit_processes', return_value={7, 8}
        ) as members, patch.object(
            proxy_config, 'select_master', return_value=(7, {}, 'unit')
        ) as select, patch.object(proxy_config, 'root_owned'):
            self.assertEqual(nginx_route.nginx_master(), (7, 'unit'))
            self.assertEqual(nginx_route.nginx_binary(), Path('/www/server/nginx/sbin/nginx'))
        members.assert_called_with('/system.slice/nginx.service')
        select.assert_called_with(0, {7, 8})

    def test_inactive_unmanaged_or_replaced_binary_is_explained(self):
        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=3)
        ):
            with self.assertRaisesRegex(common.InstallError, 'no active nginx.service'):
                nginx_route.nginx_binary()

        def show(*args, capture=False, **kwargs):
            return 'MainPID=0\nControlGroup=/system.slice/nginx.service\n'

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=show), patch.object(
            proxy_config, 'unit_processes', return_value=set()
        ):
            with self.assertRaisesRegex(common.InstallError, 'started outside systemd'):
                nginx_route.nginx_binary()

        def run(*args, capture=False, **kwargs):
            if args[0] == 'sudo':
                raise subprocess.CalledProcessError(1, args)
            return 'MainPID=4242\n'

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'select_master', return_value=(4242, {}, 'main')
        ):
            with self.assertRaisesRegex(common.InstallError, 'reload Nginx'):
                nginx_route.nginx_binary()


class PanelCandidateTests(unittest.TestCase):
    """A BT/aaPanel master the panel restarted outside nginx.service (the helper verifies it fully)."""

    MASTER = (
        b'nginx: master process /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf'
    )

    def find(self, table, exes):
        with tempfile.TemporaryDirectory() as proc:
            for pid in [*table, 'self', 'stat']:
                (Path(proc) / str(pid)).mkdir()
            with patch.object(
                proxy_config, 'process', lambda pid, proc: table.get(pid)
            ), patch.object(nginx_route, 'read_exe', lambda pid: exes.get(int(pid))):
                return nginx_route.panel_candidate(
                    common.InstallError('started outside systemd'), Path(proc)
                )

    def master(self, **changes):
        return {'root': True, 'ppid': 1, 'start': 1, 'title': self.MASTER, **changes}

    def test_the_panel_master_is_found(self):
        table = {
            40: self.master(),
            41: self.master(ppid=40, title=b'nginx: worker process'),
            50: self.master(),
        }
        exes = {40: '/www/server/nginx/sbin/nginx', 50: '/usr/sbin/nginx'}
        self.assertEqual(self.find(table, exes), (40, 'panel'))

    def test_none_or_several_keep_the_reason(self):
        with self.assertRaisesRegex(common.InstallError, 'started outside systemd'):
            self.find({40: self.master(root=False)}, {40: '/www/server/nginx/sbin/nginx'})
        with self.assertRaisesRegex(common.InstallError, 'more than one BT/aaPanel master'):
            self.find(
                {40: self.master(), 42: self.master()},
                {40: '/www/server/nginx/sbin/nginx', 42: '/www/server/nginx/sbin/nginx'},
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
                    'sites': [{'domain': route[0], 'config': route[3], 'real_ip': route[5]}],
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
