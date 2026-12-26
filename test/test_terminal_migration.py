"""Terminal repair through the helper (F17) and migration of terminal repairs (F6).

Mocked sudo, Nginx and filesystem owner; the real flow runs in
tools/ci/integration/terminal-migration.sh.
"""

import hashlib
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import provision_updater
import proxy_config
import proxy_config as pc
from manager import common, deploy, host_env
from proxy_repair import env_file, nginx_route, repair_plan, terminal_setup, web_job

HOST = Path('/home/deployer/electerm-web')
DOMAIN = 'login.example.test'
TOKEN = 'c' * 64
IDENTITY = hashlib.sha256((str(HOST) + '\0' + DOMAIN).encode()).hexdigest()[:16]
LEGACY = f'/etc/captcha-plus-nginx/{IDENTITY}.conf'
SITE = f"""server {{
    listen 443 ssl;
    server_name {DOMAIN};
    location / {{
        proxy_pass http://127.0.0.1:5577;{pc.include_line(LEGACY)}
        proxy_set_header Host $host;
    }}
}}
"""
ENV = {
    'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
    'PLUS_TRUSTED_PROXY_IPS': '127.0.0.1',
    'PLUS_TRUSTED_PROXY_TOKEN': TOKEN,
    'PUBLIC_ORIGIN': 'https://' + DOMAIN,
}


def dump(site=SITE):
    # As nginx -T prints it: the private include is part of the dump.
    return (
        '# configuration file /etc/nginx/nginx.conf:\nhttp { include sites-enabled/*; }\n\n'
        '# configuration file /etc/nginx/sites-enabled/electerm:\n' + site + '\n'
        '# configuration file ' + LEGACY + ':\n' + pc.private_header(TOKEN) + '\n'
    )


class LegacyDetectionTests(unittest.TestCase):
    def detect(self, site=SITE, env=ENV, proof=None, domain=None):
        def run(*args, capture=False, **kw):
            if args[:2] == ('sudo', 'cat'):
                return pc.private_header(TOKEN) if proof is None else proof
            raise AssertionError(args)

        def owned(path):
            # The deployment user cannot stat files in the root-only directory.
            if str(path).startswith(
                ('/etc/captcha-plus-nginx/', '/etc/nginx/captcha-plus-private/')
            ):
                raise PermissionError(13, 'Permission denied')

        with patch.object(
            nginx_route, 'running_nginx', return_value=(Path('/usr/sbin/nginx'), [])
        ), patch.object(
            nginx_route, 'loaded_files', return_value=pc.split_dump(dump(site))
        ), patch.object(common, 'run', side_effect=run), patch.object(
            proxy_config, 'root_owned', side_effect=owned
        ), patch('proxy_config.root_owned'), patch.object(
            Path, 'lstat', return_value=type('S', (), {'st_uid': 0})()
        ):
            return terminal_setup.legacy_terminal_repair(HOST, env, 5577, domain)

    def test_recognizes_the_terminal_repair_of_this_host(self):
        found = self.detect()
        self.assertEqual(found['domain'], DOMAIN)
        self.assertEqual(found['include'], Path(LEGACY))
        self.assertEqual(found['config'], Path('/etc/nginx/sites-enabled/electerm'))
        self.assertEqual(found['line'], pc.include_line(LEGACY))
        self.assertEqual(found['token'], TOKEN)
        # Inferred without PUBLIC_ORIGIN, from the only TLS site.
        self.assertEqual(
            self.detect(env={k: v for k, v in ENV.items() if k != 'PUBLIC_ORIGIN'})['domain'],
            DOMAIN,
        )

    def test_v0_6_4_include_directory(self):
        old = LEGACY.replace('/etc/captcha-plus-nginx', '/etc/nginx/captcha-plus-private')
        self.assertEqual(self.detect(site=SITE.replace(LEGACY, old))['include'], Path(old))

    def test_anything_else_is_not_migrated(self):
        other = hashlib.sha256((str(HOST) + '\0other.example').encode()).hexdigest()[:16]
        cases = {
            'no trust': ({**ENV, 'PLUS_LOGIN_IP_SOURCE': 'disabled'}, SITE),
            'other proxy': ({**ENV, 'PLUS_TRUSTED_PROXY_IPS': '198.51.100.10'}, SITE),
            'another host or domain': (ENV, SITE.replace(IDENTITY, other)),
            'two includes': (
                ENV,
                SITE.replace(
                    'proxy_set_header Host $host;',
                    'proxy_set_header Host $host;'
                    + pc.include_line(LEGACY).replace(IDENTITY, other),
                ),
            ),
            'hand-written include': (
                ENV,
                SITE.replace('; # Electerm Web CAPTCHA Plus', '; # mine'),
            ),
        }
        for name, (env, site) in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(self.detect(site=site, env=env))

    def test_a_different_proof_is_refused(self):
        with self.assertRaises(common.InstallError):
            self.detect(proof=pc.private_header('d' * 64))

    def test_explicit_domain_must_be_the_repaired_one(self):
        self.assertIsNone(self.detect(domain='other.example'))


class TerminalRepairTests(unittest.TestCase):
    def test_runs_the_console_job_with_the_administrators_sudo(self):
        args = type(
            'Args',
            (),
            {
                'host': str(HOST),
                'systemd': 'electerm-web.service',
                'extension_dir': None,
                'domain': None,
            },
        )()
        settings = Path('/home/deployer/electerm-data/captcha-plus')
        with patch.object(repair_plan.os, 'geteuid', return_value=1000), patch.object(
            host_env, 'detect_host', return_value=HOST
        ), patch.object(deploy, 'managed', return_value=True), patch.object(
            deploy, 'version', return_value='0.7.1'
        ), patch.object(provision_updater, 'settings_path', return_value=settings), patch.object(
            env_file, 'parse_env', return_value={}
        ), patch.object(Path, 'read_text', return_value=''), patch.object(
            Path, 'is_dir', return_value=True
        ), patch.object(Path, 'is_symlink', return_value=False), patch.object(
            Path,
            'stat',
            return_value=type('S', (), {'st_uid': __import__('os').getuid(), 'st_mode': 0o40700})(),
        ), patch.object(terminal_setup, 'configure', return_value=True) as configure, patch.object(
            web_job, 'repair_job'
        ) as job:
            terminal_setup.terminal_repair(args)
        self.assertFalse(configure.call_args.kwargs['web'])
        self.assertTrue(job.call_args.kwargs['admin'])
        self.assertEqual(job.call_args.args[2][:2], ['source', 'upgrade'])

    def test_nothing_runs_without_a_configured_helper(self):
        args = type(
            'Args',
            (),
            {
                'host': str(HOST),
                'systemd': 'electerm-web.service',
                'extension_dir': None,
                'domain': None,
            },
        )()
        with patch.object(repair_plan.os, 'geteuid', return_value=1000), patch.object(
            host_env, 'detect_host', return_value=HOST
        ), patch.object(deploy, 'managed', return_value=True), patch.object(
            deploy, 'version', return_value='0.7.1'
        ), patch.object(provision_updater, 'settings_path', return_value=Path('/s')), patch.object(
            env_file, 'parse_env', return_value={}
        ), patch.object(Path, 'read_text', return_value=''), patch.object(
            Path, 'is_dir', return_value=True
        ), patch.object(Path, 'is_symlink', return_value=False), patch.object(
            Path,
            'stat',
            return_value=type('S', (), {'st_uid': __import__('os').getuid(), 'st_mode': 0o40700})(),
        ), patch.object(terminal_setup, 'configure', return_value=False), patch.object(
            web_job, 'repair_job'
        ) as job:
            with self.assertRaises(common.InstallError):
                terminal_setup.terminal_repair(args)
        job.assert_not_called()


if __name__ == '__main__':
    unittest.main()
