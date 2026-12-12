"""Validate generated boot service and private data detection without system changes."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import install as m
import provision_updater as p
from manager import common, deploy, source_install


class ProvisionTests(unittest.TestCase):
    def test_unit_identity_and_safe_quoting(self):
        name = p.unit_name('source', Path('/opt/host'), 'electerm-web.service')
        self.assertRegex(name, r'^captcha-plus-update-[a-f0-9]{16}\.service$')
        self.assertNotEqual(name, p.unit_name('source', Path('/other'), 'electerm-web.service'))
        self.assertEqual(p.quote('/home/a b/%x/$x'), '"/home/a b/%%x/$$x"')
        with self.assertRaises(common.InstallError):
            p.quote('path\nExecStart=other')
        content = p.render_unit(
            'ubuntu', Path('/home/ubuntu/installed'), ['--settings-dir', '/home/ubuntu/private']
        )
        self.assertIn('\nUser=ubuntu\n', content)
        self.assertIn('WantedBy=multi-user.target', content)
        self.assertNotIn('sudo ', content)
        self.assertIn('scripts/update-agent.py', content)

    def test_settings_path_matches_source_defaults_and_explicit(self):
        host = Path('/home/ubuntu/electerm-web')
        self.assertEqual(p.settings_path({}, host), host / 'data/captcha-plus')
        self.assertEqual(
            p.settings_path({'DB_PATH': '/opt/data'}, host), Path('/opt/data/captcha-plus')
        )
        self.assertEqual(p.settings_path({'DB_PATH': 'custom'}, host), host / 'custom/captcha-plus')
        self.assertEqual(
            p.settings_path({'CAPTCHA_SETTINGS_DIR': '/opt/security'}, host), Path('/opt/security')
        )
        with self.assertRaises(common.InstallError):
            p.settings_path({'CAPTCHA_SETTINGS_DIR': 'relative'}, host)

    def test_rejects_public_or_symlink_settings(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for file in ('settings.key', 'settings.sqlite'):
                path = root / file
                path.touch(mode=0o600)
            self.assertEqual(p.private_settings(root), root)
            (root / 'settings.key').chmod(0o644)
            with self.assertRaises(common.InstallError):
                p.private_settings(root)
            (root / 'settings.key').chmod(0o600)
            (root / 'settings.sqlite').unlink()
            (root / 'settings.sqlite').symlink_to(root / 'settings.key')
            with self.assertRaises(common.InstallError):
                p.private_settings(root)

    def test_stage_preserves_optional_runtime_choice(self):
        # Verify real stage code with isolated fake archive/build commands.
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            previous = root / 'old'
            (previous / '.runtime/jre').mkdir(parents=True)
            (previous / '.runtime/jre/fixture').write_text('existing runtime')

            def fake_run(*args, cwd=None, **kwargs):
                if args[:2] == ('npm', 'ci'):
                    (cwd / 'form.js').touch()
                    (cwd / 'settings').mkdir()
                    (cwd / 'settings/native.js').touch()
                    (cwd / 'settings/isolated-test.js').touch()

            with patch.object(common, 'run', side_effect=fake_run) as run, patch.object(
                common.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
            ):
                stage = deploy.stage_release(root / 'new', 'HEAD', previous=previous)
                self.assertEqual((stage / '.runtime/jre/fixture').read_text(), 'existing runtime')
                self.assertTrue((stage / '.runtime/tianai-enabled').is_file())
                self.assertFalse(
                    any(call.args[:3] == ('npm', 'run', 'setup') for call in run.call_args_list)
                )
            with patch.object(common, 'run', side_effect=fake_run) as run, patch.object(
                common.subprocess, 'run', return_value=SimpleNamespace(returncode=1)
            ):
                deploy.stage_release(root / 'new', 'HEAD', previous=previous)
                self.assertTrue(
                    any(call.args[:3] == ('npm', 'run', 'setup') for call in run.call_args_list)
                )

    def test_missing_updater_permissions_do_not_fail_extension_install(self):
        import io
        from contextlib import redirect_stderr

        with patch.object(
            sys, 'argv', ['install.py', 'source', 'upgrade', '--stopped', '--online-update']
        ), patch.object(source_install, 'source') as install, patch.object(
            m.preflight, 'source', return_value=(Path('/srv/h'), Path('/srv/d'), '0.7.9')
        ), patch.object(
            p, 'assess', return_value={'state': None, 'ctl': None, 'user': 'u', 'settings': None}
        ), patch.object(
            p, 'provision', side_effect=common.InstallError('Noninteractive authorization required')
        ):
            output = io.StringIO()
            with redirect_stderr(output):
                self.assertEqual(m.main(), 0)
            install.assert_called_once()
            self.assertIn('Extension installation succeeded', output.getvalue())

    def test_authorization_rule_is_exact_and_validates_inputs(self):
        rule = p.permission_rule('ubuntu', '/usr/bin/systemctl', 'electerm-web.service')
        self.assertIn(
            'ubuntu ALL=(root) NOPASSWD: /usr/bin/systemctl stop electerm-web.service, /usr/bin/systemctl start electerm-web.service',
            rule,
        )
        self.assertNotIn('*', rule)
        for user, bin, unit in [
            ('ubuntu', '/usr/bin/systemctl', '*.service'),
            ('ubuntu', '/usr/bin/systemctl', '--bad.service'),
            ('bad name', '/usr/bin/systemctl', 'host.service'),
        ]:
            with self.assertRaises(common.InstallError):
                p.permission_rule(user, bin, unit)

    def test_actual_authorization_ignores_cached_credentials_and_restores_service(self):
        import subprocess
        from types import SimpleNamespace

        ctl = SimpleNamespace(
            sudo='/usr/bin/sudo', binary='/usr/bin/systemctl', unit='electerm-web.service'
        )
        with patch.object(common, 'run') as run:
            p.verify_service_authorization(ctl)
            self.assertEqual(
                [c.args for c in run.call_args_list],
                [
                    (ctl.sudo, '-k', '-n', '--', ctl.binary, action, ctl.unit)
                    for action in ('start', 'stop', 'start')
                ],
            )
        with patch.object(
            common, 'run', side_effect=[None, None, subprocess.CalledProcessError(1, 'start'), None]
        ) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                p.verify_service_authorization(ctl)
            self.assertEqual(run.call_args.args, (ctl.sudo, '--', ctl.binary, 'start', ctl.unit))
