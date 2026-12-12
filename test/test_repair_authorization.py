"""Install-time web repair authorization: inference, confirmation, F20 (offline)."""

import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import mock_open, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config  # noqa: E402
from manager import common, host_env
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

    def test_ambiguous_sites_ask_once(self):
        asked = []
        result = self.detect(
            dump(vhost('one.example'), vhost('two.example')),
            choose=lambda hosts: asked.append(hosts) or 'two.example',
        )
        self.assertEqual(asked, [['one.example', 'two.example']])
        self.assertEqual(result[:2], ('two.example', 'selected'))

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
            return (
                '4242\n' if args[:2] == ('systemctl', 'show') else '/www/server/nginx/sbin/nginx\n'
            )

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'root_owned'
        ) as owned:
            self.assertEqual(nginx_route.nginx_binary(), Path('/www/server/nginx/sbin/nginx'))
        self.assertIn(('sudo', 'readlink', '-e', '--', '/proc/4242/exe'), calls)
        owned.assert_called_once_with(Path('/www/server/nginx/sbin/nginx'))

    def test_inactive_or_replaced_binary_is_explained(self):
        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=3)
        ):
            with self.assertRaisesRegex(common.InstallError, 'no active nginx.service'):
                nginx_route.nginx_binary()

        def run(*args, capture=False, **kwargs):
            if args[0] == 'sudo':
                raise subprocess.CalledProcessError(1, args)
            return '4242\n'

        with patch.object(
            root_helper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
        ), patch.object(common, 'run', side_effect=run):
            with self.assertRaisesRegex(common.InstallError, 'reload Nginx'):
                nginx_route.nginx_binary()


class ConfigureTests(unittest.TestCase):
    def setUp(self):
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
            nginx_route, 'detect_route', side_effect=detect or (lambda *a: route)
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
        self.assertIn('electerm.example  (PUBLIC_ORIGIN)', shown)
        self.assertIn('/etc/nginx/sites-enabled/site0  (system)', shown)
        self.assertEqual(shown.count('(y/N)'), 1)
        self.assertTrue(any('install' in call and '0440' in call for call in installs))

    def test_default_answer_grants_nothing(self):
        for answer in ('\n', 'n\n'):
            with self.subTest(answer=answer):
                installs, _ = self.configure([answer])
                self.assertEqual([call for call in installs if 'install' in call], [])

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
