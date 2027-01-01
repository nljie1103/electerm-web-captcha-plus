"""Validate generated boot service and private data detection without system changes."""

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import install as m
import provision_updater as p
from manager import common, deploy, report, source_install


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
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace

        from manager import environment

        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            previous = root / 'old'
            (previous / '.runtime/jre/bin').mkdir(parents=True)
            (previous / '.runtime/jre/fixture').write_text('existing runtime')
            (previous / '.runtime/jre/bin/java').write_text('java')
            (previous / '.runtime/jre/bin/java').chmod(0o755)
            (previous / '.runtime/jre.manifest.json').write_text(
                '{"version": 1, "files": {"bin/java": {"size": 4, "sha256": "%s", "exec": true}}}'
                % ('0' * 64)
            )

            def fake_run(*args, cwd=None, **kwargs):
                if args[0] == 'sh' and args[2].startswith('npm ci'):
                    (cwd / 'form.js').touch()
                    (cwd / 'client').mkdir()
                    (cwd / 'client/form-ABCDEFGH.js').touch()
                    (cwd / 'settings').mkdir()
                    (cwd / 'settings/native.js').touch()
                    (cwd / 'settings/isolated-test.js').touch()

            def stage(returncode, place=None):
                tianai = []

                def optional(*args, **kwargs):
                    tianai.append(args[2])
                    return returncode == 0

                out = io.StringIO()
                assessed = place or environment.assess(root)
                with patch.object(common, 'run', side_effect=fake_run) as run, patch.object(
                    common, 'succeeds', side_effect=optional
                ), patch.object(
                    deploy.subprocess, 'run', return_value=SimpleNamespace(returncode=0)
                ), patch.object(environment, 'assess', return_value=assessed), redirect_stdout(out):
                    result = deploy.stage_release(root / 'new', 'HEAD', previous=previous)
                return result, tianai, run, out.getvalue()

            result, tianai, run, _ = stage(0)
            self.assertEqual((result / '.runtime/jre/fixture').read_text(), 'existing runtime')
            self.assertTrue((result / '.runtime/tianai-enabled').is_file())
            # The existing runtime is checked first; setup runs only when it fails.
            self.assertEqual(len(tianai), 1)
            self.assertIn('check-runtime.js', tianai[0])
            self.assertIn('|| npm run setup', tianai[0])
            self.assertIn('check-tianai.js', tianai[0])
            shutil.rmtree(result)
            # A failed Tianai setup or self-test never fails the installation.
            result, tianai, run, out = stage(1)
            self.assertIn(('failed', deploy.TIANAI, deploy.TIANAI_FAILED), report._entries)
            self.assertTrue(
                any('npm prune' in c.args[2] for c in run.call_args_list if c.args[0] == 'sh')
            )
            shutil.rmtree(result)
            # In a BaoTa-managed tree Tianai is skipped, with the reason.
            protected = {
                'state': 'protected_environment',
                'canonical': str(root),
                'baota': {'present': True, 'source': 'builtin', 'root': str(root)},
            }
            result, tianai, run, out = stage(0, protected)
            self.assertEqual(tianai, [])
            outcome, name, reason = report._entries[-1]
            self.assertEqual((outcome, name), ('skipped', deploy.TIANAI))
            self.assertIn('not supported in this deployment directory; it is skipped', reason)
            self.assertTrue((result / '.runtime/tianai-enabled').is_file())

    def test_missing_updater_permissions_do_not_fail_extension_install(self):
        import io
        from contextlib import redirect_stdout

        args = ['install.py', 'source', 'upgrade', '--systemd', 'h.service', '--online-update']
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        with patch.object(sys, 'argv', args), patch.object(
            m.command, 'STATE', Path(state.name)
        ), patch.object(source_install, 'source') as install, patch.object(
            m.preflight, 'source', return_value=(Path('/srv/h'), Path('/srv/d'), '0.7.9')
        ), patch.object(
            p, 'assess', return_value={'state': None, 'ctl': None, 'user': 'u', 'settings': None}
        ), patch.object(
            p, 'provision', side_effect=common.InstallError('Noninteractive authorization required')
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(m.main(), 0)
            install.assert_called_once()
            text = output.getvalue()
            # The extension is installed; the permission is not, and says why.
            self.assertIn('[Partial Success]', text)
            self.assertRegex(text, r'\[完成 / Done\] CAPTCHA Plus 核心扩展')
            self.assertRegex(
                text, r'\[失败 / Failed\] .*Online update.*Noninteractive authorization required'
            )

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
