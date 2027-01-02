"""Online update and the console's Nginx repair: two permissions, never one."""

import contextlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import docker_agent  # noqa: E402
import host_actions  # noqa: E402
import provision_updater as p  # noqa: E402
from job_errors import JobError  # noqa: E402
from manager import access, common, consent, docker_host, preflight, report, results  # noqa: E402
from proxy_repair import docker_job, root_helper, sudo_rule, terminal_setup, web_job  # noqa: E402

worker = docker_agent.update_agent
UNIT = 'electerm-web.service'
REAL_OPEN = os.open
COMBINATIONS = list(itertools.product((False, True), repeat=2))


class SourceHost(unittest.TestCase):
    """The units and sudo rules of a source host in a private directory; `sudo
    install`, `rm` and systemctl act on it, so the real unit text is tested."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.host = self.root / 'electerm-web'
        self.settings = self.host / 'data/captcha-plus'
        (self.settings / 'online-update').mkdir(parents=True)
        self.units = self.root / 'units'
        self.units.mkdir()
        self.rules = self.root / 'rules'
        self.rules.mkdir()
        self.enabled = set()
        self.commands = []
        self.version = '0.14.2'
        self.helper = self.root / 'helper-root' / '0123456789abcdef' / 'helper'
        report.reset()
        consent.reset()
        self.addCleanup(report.reset)
        self.addCleanup(consent.reset)
        real_stat = Path.stat
        out = io.StringIO()
        self.output = out
        stack = contextlib.ExitStack()
        for obj, name, value in (
            (p, 'UNIT_ROOT', self.units),
            (p.os, 'getuid', lambda: 1000),
            (p.pwd, 'getpwuid', lambda uid: SimpleNamespace(pw_name='deployer')),
            (p.host_env, 'detect_host', lambda host: self.host),
            (p.common, 'run', self.execute),
            (p.subprocess, 'run', self.ask),
            (p, 'wait_heartbeat', lambda *a: None),
            (p.deploy, 'managed', lambda path: True),
            (p.deploy, 'version', lambda path: self.version),
            (p.shutil, 'which', lambda name: '/usr/bin/' + name),
            (p, 'source_plan', self.source_plan),
            (root_helper, 'helper_for', lambda host, unit: self.helper),
            (root_helper, 'policy_for', lambda helper: self.rules / 'repair'),
            (sudo_rule, 'existing_rule', lambda helper, user: (self.rules / 'repair').exists()),
            (web_job.common, 'run', self.execute),
            # The files of this fixture belong to root, as the installed ones do.
            (Path, 'stat', lambda path, **k: Rooted(real_stat(path, **k))),
        ):
            stack.enter_context(patch.object(obj, name, value))
        stack.enter_context(contextlib.redirect_stdout(out))
        self.addCleanup(stack.close)
        self.args = SimpleNamespace(
            mode='source', host=str(self.host), systemd=UNIT, extension_dir=None, yes=True,
            stopped=False, action='x', domain=None,
        )  # fmt: skip

    def source_plan(self, args):
        (self.rules / 'restart').touch()
        command = ['--settings-dir', str(self.settings), '--host', str(self.host)]
        return p.unit_name('source', self.host, UNIT), self.root / 'installed', command

    def execute(self, *args, **kwargs):
        args = [str(a) for a in args]
        self.commands.append(' '.join(args))
        words = [a for a in args if a != 'sudo']
        if words[0] == 'install':
            Path(words[-1]).write_text(Path(words[-2]).read_text())
        elif words[0] == 'rm':
            Path(words[-1]).unlink(missing_ok=True)
        elif words[:2] == ['systemctl', 'enable']:
            self.enabled.add(words[-1])
        elif words[:2] == ['systemctl', 'disable']:
            self.enabled.discard(words[-1])
        return ''

    def ask(self, args, **kwargs):
        ok = args[1] in ('is-enabled', 'is-active') and args[-1] in self.enabled
        return subprocess.CompletedProcess(args, 0 if ok else 1, '', '')

    def state(self):
        return p.source_worker(self.host, UNIT)

    def grant(self, update, repair):
        if repair:
            self.helper.parent.mkdir(parents=True, exist_ok=True)
            (self.rules / 'repair').touch()
        if update or repair:
            p.provision(self.args, update=update, repair=repair)

    def allowed(self):
        now = self.state()
        return (
            bool(now and now['update']),
            bool(now and now['repair'] and (self.rules / 'repair').exists()),
        )


class Rooted:
    """A stat result that says root."""

    def __init__(self, real):
        self._real = real

    st_uid = 0

    def __getattr__(self, name):
        return getattr(self._real, name)


class SeenByTheService(SourceHost):
    """A permission is complete only after the service was started with it. Until
    the service has looked again, the menu and the console say "not authorized":
    they believe only the service itself. The installer must not be done before."""

    def setUp(self):
        super().setUp()
        self.queue = self.settings / 'online-update'
        seconds = patch.object(p, 'REPAIR_SEEN_SECONDS', 0.6)
        seconds.start()
        self.addCleanup(seconds.stop)

    def reports(self, domain, updated=None):
        now = {'state': 'idle', 'updatedAt': updated or int(time.time() * 1000) + 1}
        whole = self.queue / '.status'
        whole.write_text(json.dumps({**now, 'repairDomain': domain}))
        whole.replace(self.queue / 'status.json')

    def after(self, seconds, *args):
        timer = threading.Timer(seconds, self.reports, args)
        timer.start()
        self.addCleanup(timer.join)

    def test_only_a_report_from_now_on_that_names_the_site_counts(self):
        # What it said before, even this: it may have been another permission.
        self.reports('login.example.com', int(time.time() * 1000) - 2000)
        self.after(0.1, None)
        self.after(0.3, 'login.example.com')
        began = time.monotonic()
        self.assertTrue(p.repair_seen(self.settings))
        self.assertGreaterEqual(time.monotonic() - began, 0.3)

    def test_a_service_that_does_not_confirm_it_is_not_taken_for_one_that_does(self):
        self.assertFalse(p.repair_seen(self.settings), 'no report at all')
        self.reports('login.example.com', int(time.time() * 1000) - 2000)
        self.assertFalse(p.repair_seen(self.settings), 'only an old one')
        self.after(0.1, None)
        self.assertFalse(p.repair_seen(self.settings), 'a refusal')
        # Busy with a job: it looks at the permission when that is done.
        (self.queue / 'active.json').write_text('{}')
        began = time.monotonic()
        self.assertFalse(p.repair_seen(self.settings))
        self.assertLess(time.monotonic() - began, 0.3)

    def authorize(self, seen):
        """authorize-repair with a plan that is accepted; (order of steps, result)."""
        order = []

        def step(name, value):
            return lambda *a, **k: order.append(name) or value

        found = {'kind': 'authorize', 'domain': 'login.example.com', 'reason': ''}
        target = SimpleNamespace(
            path=self.host, unit=UNIT, kind='source', settings_dir=lambda: self.settings
        )
        report.reset()
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (host_actions, 'standalone_target', lambda args: target),
                (host_actions, 'installed', lambda target: '0.16.1'),
                (host_actions, 'describe_target', lambda *a: None),
                (host_actions, 'record_permissions', lambda *a: None),
                (terminal_setup, 'assess', lambda *a, **k: dict(found)),
                (terminal_setup, 'describe', lambda *a: None),
                (terminal_setup, 'configure', step('permission', True)),
                (p, 'assess', lambda *a, **k: {'state': 'present'}),
                (p, 'provision', step('service', self.settings)),
                (p, 'repair_seen', step('seen', seen)),
                (results, 'after_grant', step('result', None)),
            ):
                stack.enter_context(patch.object(obj, name, value))
            self.assertTrue(host_actions.run_authorize_repair(self.args))
        return order, report.render()

    def test_the_installer_ends_after_that_and_says_when_it_did_not_happen(self):
        order, text = self.authorize(True)
        self.assertEqual(order, ['service', 'permission', 'seen', 'result'])
        self.assertIn('网页修复已授权，本次未修改 Nginx 配置', text)
        self.assertNotIn('尚未确认', text)
        _, text = self.authorize(False)
        self.assertIn('网页修复已授权，本次未修改 Nginx 配置', text)
        self.assertIn('宿主任务服务尚未确认这项授权', text)

    def test_an_installation_that_grants_it_does_the_same(self):
        order = []
        permissions = access.SourceAccess(self.args, self.host)
        permissions.args.online_update, permissions.args.web_repair = False, True
        permissions.updater, permissions.now = (
            {'state': 'present'},
            {'update': False, 'repair': False},
        )
        permissions.repair, permissions.repair_reason = {'domain': 'login.example.com'}, None
        report.reset()
        with patch.object(
            p, 'provision', lambda *a, **k: order.append('service') or self.settings
        ), patch.object(
            terminal_setup, 'configure', lambda *a, **k: order.append('permission') or True
        ), patch.object(p, 'repair_seen', lambda settings: order.append('seen') or False):
            permissions.apply()
        self.assertEqual(order, ['service', 'permission', 'seen'])
        self.assertIn('宿主任务服务尚未确认这项授权', report.render())


class SourceCapabilities(SourceHost):
    def test_all_four_combinations(self):
        for update, repair in COMBINATIONS:
            with self.subTest(update=update, repair=repair):
                self.grant(update, repair)
                self.assertEqual(self.allowed(), (update, repair))
                if update or repair:
                    words = p.unit_arguments((self.units / self.state()['name']).read_text())
                    # What the service may not do is written in its root-owned unit.
                    self.assertEqual('--no-update' in words, not update)
                    self.assertEqual('--no-repair' in words, not repair)
                else:
                    self.assertIsNone(self.state())
                for path in [*self.units.iterdir(), *self.rules.iterdir()]:
                    path.unlink()
                self.enabled.clear()

    def test_disabling_update_keeps_the_repair_and_its_service(self):
        self.grant(True, True)
        with patch.object(host_actions, 'located', self.located):
            host_actions.run_disable_update(self.args)
        self.assertEqual(self.allowed(), (False, True))
        self.assertTrue(self.enabled)
        self.assertFalse([c for c in self.commands if 'zz-captcha-plus-' in c and ' rm ' in c])
        text = report.render()
        self.assertIn('Online update authorization revoked', text)
        self.assertIn('Host task service (still needed by the console Nginx repair)', text)
        self.assertNotIn('Host task service removed', text)

    def test_disabling_update_alone_removes_the_service_nothing_needs(self):
        self.grant(True, False)
        queue = self.settings / 'online-update'
        (queue / 'status.json').write_text('{}')
        with patch.object(host_actions, 'located', self.located):
            host_actions.run_disable_update(self.args)
        self.assertEqual(self.allowed(), (False, False))
        self.assertIsNone(self.state())
        self.assertIn('Host task service removed', report.render())
        # The console neither offers nor keeps a job for a service that is gone.
        self.assertEqual(list(queue.iterdir()), [])
        (queue / 'request.json').write_text('{}')
        p.forget_queue(['agent', '--settings-dir', str(self.settings)])
        self.assertEqual(list(queue.iterdir()), [])

    def test_revoking_the_console_repair_keeps_everything_else(self):
        for update in (True, False):
            with self.subTest(update=update):
                self.commands.clear()
                report.reset()
                self.grant(update, True)
                with patch.object(host_actions, 'located', self.located):
                    host_actions.run_revoke_console(self.args)
                self.assertEqual(self.allowed(), (update, False))
                self.assertEqual(self.state() is not None, update)
                # Neither Nginx, the helper, the plan nor .env is touched.
                touched = '\n'.join(self.commands)
                for word in ('nginx', 'helper-root', '.env', 'proxy-repair.json'):
                    self.assertNotIn(word, touched)
                self.assertTrue(self.helper.parent.is_dir())
                self.assertIn('Console repair permission revoked', report.render())

    def located(self, args):
        return SimpleNamespace(
            kind='source', path=self.host, unit=UNIT, service=None, standalone=False,
            installed=lambda: self.version, settings_dir=lambda: self.settings,
            destination=self.root / 'installed', home=None,
        )  # fmt: skip

    def test_a_unit_left_disabled_by_an_earlier_release_allows_nothing(self):
        self.grant(True, False)
        self.enabled.clear()
        self.assertEqual(self.allowed(), (False, False))
        # An upgrade does not bring it back.
        self.commands.clear()
        self.assertEqual(p.adapt_worker(self.args, 'v0.14.2'), 'absent')
        self.assertEqual(self.commands, [])

    def test_a_unit_from_before_the_capabilities_keeps_its_meaning(self):
        self.grant(True, True)
        path = self.units / self.state()['name']
        path.write_text(p.with_capabilities(path.read_text(), True, True))
        self.assertEqual(self.allowed(), (True, True))
        self.assertEqual(p.authorized(self.host, UNIT), {'update': True, 'repair': True})
        (self.rules / 'repair').unlink()
        self.assertEqual(self.allowed(), (True, False))
        # Its text allows the repair, its missing sudo rule does not.
        self.assertTrue(self.state()['repair'])
        self.assertEqual(p.authorized(self.host, UNIT), {'update': True, 'repair': False})
        self.enabled.clear()
        self.assertEqual(p.authorized(self.host, UNIT), {'update': False, 'repair': False})

    def test_the_plan_calls_a_new_permission_new(self):
        # The service of a console repair exists; its online update is a new one.
        for held, section in ((False, 'grant'), (True, 'reuse')):
            plan = consent.Plan('t')
            p.describe_worker(plan, 'w.service', 'deployer', True, True, True, held)
            self.assertIn('online update: it can only install', ''.join(plan.lines[section]))

    def test_a_busy_service_is_not_changed(self):
        self.grant(True, True)
        (self.settings / 'online-update/active.json').write_text('running')
        before = (self.units / self.state()['name']).read_text()
        with self.assertRaisesRegex(common.InstallError, 'try again when it has finished'):
            p.set_capabilities(self.args, False, True)
        self.assertEqual((self.units / self.state()['name']).read_text(), before)

    def test_a_failed_change_puts_the_earlier_permissions_back(self):
        self.grant(True, False)
        with patch.object(p, 'wait_heartbeat', side_effect=common.InstallError('no heartbeat')):
            with self.assertRaises(common.InstallError):
                p.provision(self.args, update=True, repair=True)
        self.assertEqual(self.allowed(), (True, False))

    def test_a_foreign_unit_is_never_replaced(self):
        name = p.unit_name('source', self.host, UNIT)
        (self.units / name).write_text('[Service]\nExecStart=/bin/true\n')
        with self.assertRaisesRegex(common.InstallError, 'custom updater unit preserved'):
            p.provision(self.args, update=True)
        # Our own unit for other arguments is not ours to change either.
        (self.units / name).write_text(
            p.render_unit('someone', self.root / 'installed', ['--host', '/other'])
        )
        with self.assertRaisesRegex(common.InstallError, 'configuration differs'):
            p.provision(self.args, update=True)

    def test_rollback_never_widens_a_permission(self):
        # A release before v0.14.2 has no options: updates alone still work ...
        self.grant(True, False)
        self.version = '0.14.1'
        self.assertEqual(p.adapt_worker(self.args, 'v0.14.1'), 'refreshed')
        words = p.unit_arguments((self.units / self.state()['name']).read_text())
        self.assertFalse(set(p.FLAGS.values()) & set(words))
        self.assertEqual(self.allowed(), (True, False))
        # ... a service that may only repair is switched off, not promoted.
        self.version = '0.14.2'
        self.grant(False, True)
        self.assertEqual(p.adapt_worker(self.args, 'v0.14.1'), 'suspended')
        self.assertEqual(self.allowed(), (False, False))


class ClosedSudoers(unittest.TestCase):
    """RHEL and some Ubuntu images let only root look into /etc/sudoers.d: the
    administrator's sudo looks there; nothing is taken for absent or ours unseen."""

    RULES = Path('/etc/sudoers.d')

    def setUp(self):
        self.files = {}
        self.asked = []
        real = Path.lstat

        def closed(path):
            if path.parent == self.RULES:
                raise PermissionError(13, 'Permission denied')
            return real(path)

        for obj, name, value in (
            (Path, 'lstat', closed),
            (common, 'run', self.sudo),
        ):
            p_ = patch.object(obj, name, value)
            p_.start()
            self.addCleanup(p_.stop)

    def sudo(self, *args, **kwargs):
        args = [str(a) for a in args]
        self.asked.append(args)
        if args[:2] == ['sudo', 'find']:
            listed, _ = self.files.get(args[args.index('-name') + 1], ('', ''))
            return listed
        if args[:2] == ['sudo', 'cat']:
            return self.files[Path(args[2]).name][1]
        return ''

    def test_what_root_sees(self):
        path = self.RULES / 'zz-captcha-plus-0123'
        self.assertIsNone(common.root_entry(path))
        self.files[path.name] = ('f 0 440\n', '')
        self.assertEqual(common.root_entry(path), ('f', 0, 0o440, True))
        self.assertEqual({a[0] for a in self.asked}, {'sudo'})

    def test_a_refused_sudo_is_not_an_absent_rule(self):
        error = subprocess.CalledProcessError(1, 'sudo')
        with patch.object(common, 'run', side_effect=error):
            with self.assertRaises(subprocess.CalledProcessError):
                common.root_entry(self.RULES / 'zz-captcha-plus-0123')

    def test_a_plan_without_a_terminal_is_still_shown(self):
        # sudo cannot ask for the password: nothing is assumed about the rule
        # beyond the plan, and carrying one out looks at it again.
        ctl = SimpleNamespace(unit=UNIT, binary='/usr/bin/systemctl', no_password=lambda a: False)
        facts = (Path('/h'), None, {}, 'deployer', ctl, None)
        plan = consent.Plan('t')
        args = SimpleNamespace(mode='source', systemd=UNIT, action='install')
        with patch.object(p, 'service_facts', return_value=facts), patch.object(
            p, 'source_worker', return_value=None
        ), patch.object(p, 'validate_service_for_grant'), patch.object(
            common, 'run', side_effect=subprocess.CalledProcessError(1, 'sudo')
        ):
            found = p.assess(args, plan)
        self.assertEqual(found['state'], 'missing')
        self.assertIn('updater-grant', plan.items)
        name = p.rule_path('deployer', UNIT).name
        self.files[name] = ('f 0 440', 'something else')
        permissions = access.SourceAccess(args, Path('/h'))
        permissions.updater = found
        self.addCleanup(consent.reset)
        with contextlib.redirect_stdout(io.StringIO()):
            consent.accept(plan, assume_yes=True)
        with patch.object(p, 'install_rule') as install:
            with self.assertRaisesRegex(common.InstallError, 'differs'):
                permissions.before()
        install.assert_not_called()

    def test_the_repair_rule(self):
        helper = Path('/usr/local/lib/captcha-plus-proxy/0123456789abcdef/helper')
        name = root_helper.policy_for(helper).name
        ours = sudo_rule.rule('deployer', helper)
        self.assertFalse(sudo_rule.existing_rule(helper, 'deployer'))
        self.files[name] = ('f 0 440', ours)
        with patch('proxy_config.root_owned') as owned:
            self.assertTrue(sudo_rule.existing_rule(helper, 'deployer'))
            owned.assert_called_once_with(self.RULES)
            for listed, text in (
                ('l 0 777', ours),
                ('f 1000 440', ours),
                ('f 0 460', ours),
                ('f 0 440', ours + 'deployer ALL=(ALL) NOPASSWD: ALL\n'),
            ):
                self.files[name] = (listed, text)
                with self.assertRaisesRegex(common.InstallError, 'custom repair policy preserved'):
                    sudo_rule.existing_rule(helper, 'deployer')

    def test_the_restart_rule(self):
        ctl = SimpleNamespace(unit=UNIT, binary='/usr/bin/systemctl', no_password=lambda a: False)
        name = p.rule_path('deployer', UNIT).name
        self.assertEqual(p.grant_state(ctl, 'deployer'), 'missing')
        self.files[name] = ('f 0 440', p.permission_rule('deployer', ctl.binary, UNIT))
        self.assertEqual(p.grant_state(ctl, 'deployer'), 'unverified')
        self.files[name] = ('f 0 440', 'something else')
        with self.assertRaisesRegex(common.InstallError, 'differs'):
            p.grant_state(ctl, 'deployer')
        self.files[name] = ('l 0 777', p.permission_rule('deployer', ctl.binary, UNIT))
        with self.assertRaisesRegex(common.InstallError, 'reviewed manually'):
            p.grant_state(ctl, 'deployer')


class SourceWorker(unittest.TestCase):
    """update-agent.py refuses what its unit does not allow, whoever asks."""

    def request(self, payload, allow_update=True, repair_domain=None):
        with tempfile.TemporaryDirectory() as work:
            settings = Path(work)
            queue = settings / 'online-update'
            queue.mkdir(mode=0o700)
            (queue / 'request.json').write_text(
                json.dumps({'id': '0' * 8 + '-0000-0000-0000-' + '0' * 12, **payload})
            )
            (queue / 'request.json').chmod(0o600)
            ran = []
            with contextlib.redirect_stdout(io.StringIO()) as out:
                worker.process_request(
                    queue,
                    settings,
                    settings,
                    ['source', 'upgrade', '--host', '/h', '--systemd', UNIT],
                    perform=lambda *a: ran.append('update'),
                    repair=lambda *a: ran.append('repair'),
                    repair_domain=repair_domain,
                    allow_update=allow_update,
                )
            status = json.loads((queue / 'status.json').read_text())
            return ran, status, out.getvalue()

    def test_each_permission_admits_only_its_own_job(self):
        update, repair = {'tag': 'v0.14.3'}, {'action': 'repair-ip'}
        for allow_update, allow_repair in COMBINATIONS:
            domain = 'login.example.com' if allow_repair else None
            ran, status, log = self.request(update, allow_update, domain)
            self.assertEqual(ran, ['update'] if allow_update else [])
            if not allow_update:
                self.assertEqual(status['errorCode'], 'update-not-authorized')
            self.assertEqual(
                status['capabilities'],
                {'update': allow_update, 'repair': 'usable' if allow_repair else 'none'},
            )
            self.assertIn('[job] update start v0.14.3', log)
            ran, status, log = self.request(repair, allow_update, domain)
            self.assertEqual(ran, ['repair'] if allow_repair else [])
            if not allow_repair:
                self.assertEqual(status['errorCode'], 'repair-not-authorized')
            self.assertIn('[job] repair-ip start', log)


class DockerCapabilities(unittest.TestCase):
    """capabilities.json of the root host agent, with the real reader and writer."""

    def setUp(self):
        # The files of this fixture belong to root, as the installed ones do.
        real_fstat, real_lstat = os.fstat, Path.lstat
        for obj, name, value in (
            (docker_host.os, 'fstat', lambda fd: Rooted(real_fstat(fd))),
            (Path, 'lstat', lambda path: Rooted(real_lstat(path))),
        ):
            p_ = patch.object(obj, name, value)
            p_.start()
            self.addCleanup(p_.stop)
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        self.dep = SimpleNamespace(home=self.home)

    def grant(self, **changes):
        return {
            **docker_host.new_grant(
                'login.example.com', 5577, '192.0.2.1', 'net', '/usr/local/lib/x/helper'
            ),
            **changes,
        }

    def test_revoking_one_leaves_the_other(self):
        for update, repair in COMBINATIONS:
            caps = {
                'update': {'tianai': False} if update else None,
                'repair': self.grant() if repair else None,
            }
            docker_host.save_capabilities(self.home, caps)
            self.assertEqual(docker_job.revoke_console(self.dep), 'usable' if repair else 'none')
            after = docker_host.capabilities(self.home)
            self.assertEqual(after, {'update': caps['update'], 'repair': None})
            docker_host.save_capabilities(self.home, caps)
            import docker_cli

            with patch.object(p, 'provision_docker_agent', lambda dep: None):
                docker_cli.disable_update(self.dep)
            self.assertEqual(
                docker_host.capabilities(self.home), {'update': None, 'repair': caps['repair']}
            )

    def test_an_upgrade_neither_renews_nor_resets_a_grant(self):
        now = int(time.time())
        import docker_cli

        for changes, state in (
            ({'expiresAt': now - 1, 'issuedAt': now - 90000}, 'expired'),
            ({'consumedAt': now - 5}, 'consumed'),
        ):
            caps = {'update': None, 'repair': self.grant(**changes)}
            docker_host.save_capabilities(self.home, caps)
            before = docker_host.capabilities_file(self.home).read_bytes()
            args = SimpleNamespace(
                mode='docker', online_update=False, web_repair=False, no_web_repair=False,
                version='v0.14.2', domain=None, tianai=False,
            )  # fmt: skip
            permissions = access.DockerAccess(args, self.dep)
            report.reset()
            with patch.object(docker_cli, 'refresh_agent', lambda dep: None):
                permissions.apply()
            self.assertEqual(docker_host.capabilities_file(self.home).read_bytes(), before)
            self.assertEqual(
                docker_host.grant_state(docker_host.capabilities(self.home)['repair']), state
            )
        report.reset()


class OnlyAPermission(unittest.TestCase):
    """Authorizing the console repairs nothing and does not say that it did."""

    FOUND = {
        'domain': 'a.example', 'domains': ['a.example', 'b.example'], 'port': 5577, 'gateway': '192.0.2.1',
        'network': 'net', 'helper': '/usr/local/lib/x/helper', 'config': '/etc/nginx/a.conf', 'source': 'nginx',
        'existing': None, 'sites': [], 'ignored': [],
    }  # fmt: skip

    def authorize(self, real_ip, lang='zh'):
        import docker_cli
        from manager import results, status

        report.reset()
        consent.reset()
        self.addCleanup(report.reset)
        dep = SimpleNamespace(compose=Path('/srv/x/compose.yaml'), service='web', project='x', standalone=False)  # fmt: skip
        changed = AssertionError('Nginx or the service was changed')
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (docker_cli, 'require_root', lambda what: None),
                (docker_cli.docker_host, 'deployment', lambda args: (dep, {})),
                (docker_cli, 'registered', lambda dep: True),
                (docker_cli.docker_job, 'assess', lambda dep, domain: dict(self.FOUND)),
                (docker_cli.nginx_route, 'site_pairs', lambda found: [('a.example', '/etc/nginx/a.conf')]),
                (p, 'docker_agent_state', lambda dep: 'active'),
                (p, 'provision_docker_agent', lambda dep: None),
                (docker_cli, 'grant', lambda dep, found, hours: {'expiresAt': 1767000000 + hours * 3600}),
                (docker_cli.Target, 'of', classmethod(lambda cls, args: None)),
                (status, 'real_ip', lambda target: real_ip),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            for obj, name in ((docker_cli.docker_job, 'repair'), (docker_cli.docker_job, 'restart'), (common, 'run')):  # fmt: skip
                stack.enter_context(patch.object(obj, name, side_effect=changed))
            stack.enter_context(patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': lang}))
            stack.enter_context(contextlib.redirect_stdout(out))
            args = SimpleNamespace(domain=None, grant_hours=None, yes=True)
            self.assertTrue(docker_cli.run_authorize(args))
            return out.getvalue(), report.render(), results

    @staticmethod
    def found(state, *domains, at=None):
        return {
            'real_ip': state, 'real_ip_domains': [(*d, None)[:3] for d in domains], 'last_repair': None,
            'verified_at': at, 'verified_names': [d for d, *_ in domains] if at else [],
        }  # fmt: skip

    def test_plan_and_result_say_permission_scope_and_lifetime(self):
        plan, result, _ = self.authorize(self.found('not-configured'))
        self.assertIn('仅授权在网页中修复 Nginx（Docker）', plan)
        self.assertIn('Docker Compose /srv/x/compose.yaml，服务 web，项目 x', plan)
        self.assertIn('https://a.example, https://b.example：24 小时内有效、仅可使用一次', plan)
        self.assertIn('本次只授权，不修改也不重载 Nginx', plan)
        self.assertIn('[完成] 网页修复已授权，本次未修改 Nginx 配置: a.example, b.example · 仅一次，有效至 ', result)  # fmt: skip
        self.assertIn('[保留] 真实访客 IP: 未配置', result)
        self.assertTrue(
            result.rstrip().endswith('下一步请到安全控制台 → 访问防护 → 立即修复。'), result
        )
        for false in ('已修复', '修复完成', '修复成功'):
            self.assertNotIn(false, result)
        _, result, _ = self.authorize(self.found('not-configured'), lang='en')
        self.assertIn('is authorized; the Nginx configuration was not changed', result)
        self.assertIn('Next: open the security console → Access protection → Repair now.', result)

    def test_a_repair_is_suggested_only_where_one_is_needed(self):
        holds, silent = ('a.example', 'holds'), ('b.example', 'unknown', 'proof-timeout')
        without = ('b.example', 'left', 'proxy-proof-failed')
        for needed, reach, found in (
            (True, False, self.found('not-configured')),
            (True, False, self.found('failed', without)),
            (True, False, self.found('stale', holds, ('b.example', 'lost'), at=1767000000)),
            (True, False, self.found('partial', holds, without, at=1767000000)),
            # A real failure is not hidden by a site that gives no answer.
            (True, True, self.found('failed', without, ('c.example', 'unknown', 'http-502'))),
            (True, True, self.found('stale', ('a.example', 'lost'), silent)),
            (False, False, self.found('verified', holds, at=1767000000)),
            # The repair cannot help a site it does not handle.
            (False, False, self.found('partial', holds, ('b.example', 'left', 'nginx-route-unsupported'))),
            (False, True, self.found('unconfirmed', ('a.example', 'unknown', 'http-429'), silent)),
            (False, True, self.found('unconfirmed', holds, silent, at=1767000000)),
            (False, False, self.found('partial', holds, ('b.example', 'unchecked'))),
            (False, False, self.found('configured')),
            (False, False, self.found('unknown')),
        ):  # fmt: skip
            _, result, _ = self.authorize(found)
            self.assertEqual('下一步请到安全控制台' in result, needed, (found, result))
            self.assertEqual('这不代表需要重新修复' in result, reach, (found, result))
            self.assertIn('本次未修改 Nginx 配置', result)
            for domain, answer, _ in found['real_ip_domains']:
                if answer != 'holds':
                    self.assertIn(domain, result)
        _, result, _ = self.authorize(self.found('configured'))
        self.assertIn('当前的代理信任尚未验证，请使用“检测与验证”。', result)


class Plans(unittest.TestCase):
    """What a run asks for is what its plan grants."""

    def args(self, **changes):
        return SimpleNamespace(
            **{
                'mode': 'source', 'online_update': False, 'web_repair': False,
                'no_web_repair': False, 'systemd': UNIT, 'domain': None, 'version': 'v0.14.2',
                'host': '/h', 'tianai': False, 'action': 'install', 'grant_hours': None,
                **changes,
            }
        )  # fmt: skip

    def setUp(self):
        report.reset()
        consent.reset()
        self.addCleanup(report.reset)
        self.addCleanup(consent.reset)

    def plan_source(self, args, worker=None, repair_kind='authorize', helper=None):
        assessed = []

        def assess(args, plan, update=True, repair=False):
            assessed.append((update, repair))
            p.describe_worker(plan, 'w.service', 'deployer', False, update, repair)
            return {'state': 'present', 'ctl': None, 'user': 'deployer', 'settings': None}

        found = {
            'kind': repair_kind, 'domain': 'login.example.com', 'web': True, 'port': 5577,
            'unit': UNIT, 'helper': Path('/usr/local/lib/x'), 'config': '/etc/nginx/a',
            'layout': 'system', 'nginx': '/usr/sbin/nginx', 'reason': 'no compatible site',
            'explicit': False, 'stale': False, 'planfile': None,
        }  # fmt: skip
        plan = consent.Plan('t')
        with patch.object(p, 'source_worker', return_value=worker), patch.object(
            p, 'assess', assess
        ), patch.object(terminal_setup, 'assess', lambda *a, **k: dict(found)), patch.object(
            root_helper, 'helper_for', lambda host, unit: helper or Path('/nonexistent/x/helper')
        ), patch.object(access.SourceAccess, 'settings', lambda self: None):
            permissions = access.of(args, Path('/h'))
            permissions.plan(plan)
        return permissions, assessed, plan.render()

    def test_one_option_never_plans_the_other_permission(self):
        for update, repair in COMBINATIONS:
            _, assessed, text = self.plan_source(self.args(online_update=update, web_repair=repair))
            self.assertEqual(assessed, [(update, repair)] if update or repair else [])
            self.assertEqual('online update: it can only install' in text, update)
            self.assertEqual('without a password (console Repair now)' in text, repair)

    def test_no_compatible_site_grants_nothing_and_is_said(self):
        permissions, assessed, text = self.plan_source(
            self.args(web_repair=True), repair_kind='unavailable'
        )
        self.assertEqual(assessed, [])
        self.assertIn('no compatible site', text)
        permissions.apply()
        self.assertEqual(report.status(), 'partial')
        self.assertIn('no compatible site', report.render())
        # Online update chosen with it is not affected.
        _, assessed, _ = self.plan_source(
            self.args(online_update=True, web_repair=True), repair_kind='unavailable'
        )
        self.assertEqual(assessed, [(True, False)])

    def test_a_normal_upgrade_plans_no_permission(self):
        worker = {'name': 'w.service', 'enabled': True, 'update': False, 'repair': True}
        permissions, assessed, text = self.plan_source(self.args(action='upgrade'), worker)
        self.assertEqual(assessed, [])
        self.assertNotIn('New permissions', text)
        self.assertIn('same permissions, loads the new release', text)
        with patch.object(p, 'adapt_worker', return_value='refreshed') as adapt:
            permissions.apply()
        adapt.assert_called_once()

    def test_an_outdated_helper_is_part_of_the_upgrade_plan(self):
        with tempfile.TemporaryDirectory() as work:
            helper = Path(work) / '0123456789abcdef/helper'
            helper.parent.mkdir()
            for condition, planned in (
                ('outdated', True),
                ('incompatible', True),
                ('current', False),
                ('modified', False),
            ):
                with patch.object(root_helper, 'helper_condition', return_value=condition):
                    permissions, _, text = self.plan_source(
                        self.args(action='upgrade'), helper=helper
                    )
                self.assertEqual(bool(permissions.helper_facts), planned, condition)
                self.assertEqual('permissions unchanged' in text, planned)
                self.assertNotIn('New permissions', text)

    def test_updating_the_helper_creates_no_rule(self):
        with tempfile.TemporaryDirectory() as work:
            helper = Path(work) / '0123456789abcdef/helper'
            for rule in (False, True):
                facts = {'helper': str(helper), 'condition': 'outdated'}
                plan = consent.Plan('t')
                plan.need('helper-upgrade', facts, 'upgrade', 'x')
                with contextlib.redirect_stdout(io.StringIO()):
                    consent.accept(plan, assume_yes=True)
                with patch.object(root_helper, 'install_helper_files'), patch.object(
                    sudo_rule, 'existing_rule', return_value=rule
                ), patch.object(sudo_rule, 'install_rule') as install:
                    access.upgrade_helper(facts, 'deployer')
                self.assertEqual(install.called, rule)

    def test_an_older_target_is_known(self):
        self.assertTrue(preflight.predates_capabilities('v0.14.1'))
        self.assertFalse(preflight.predates_capabilities('v0.14.2'))
        self.assertTrue(preflight.downgrade(SimpleNamespace(version='v0.14.1'), '0.14.2'))


class AgentJobs(unittest.TestCase):
    def test_the_docker_agent_checks_each_capability(self):
        for caps, payload, code in (
            ({'update': None, 'repair': None}, {'tag': 'v0.14.3'}, 'update-not-authorized'),
            (
                {'update': {'tianai': False}, 'repair': None},
                {'action': 'repair-ip'},
                'repair-not-authorized',
            ),
        ):
            jobs = {'id': '0' * 8 + '-0000-0000-0000-' + '0' * 12, **payload}
            queue = SimpleNamespace(
                fd=None, uid=0, gid=0, unlink=lambda name: None, read=lambda name, jobs=jobs: jobs,
                lstat=lambda name: SimpleNamespace(st_nlink=1),
            )  # fmt: skip
            with patch.object(
                docker_agent, 'load_state', return_value={'seen': [], 'releases': {}, 'history': []}
            ), patch.object(docker_agent, 'save_state'), patch.object(
                docker_agent.os, 'open', lambda *a, **k: REAL_OPEN(os.devnull, os.O_WRONLY)
            ), patch.object(docker_agent.os, 'fchown'), contextlib.redirect_stdout(io.StringIO()):
                result = docker_agent.process(
                    queue, SimpleNamespace(home=Path('/x')), None, lambda *a: None, caps
                )
            self.assertEqual((result[0], result[5]), ('failed', code))
        self.assertRaises(ValueError, JobError, 'not-a-code')

    def test_a_terminal_repair_of_a_source_host_covers_every_domain_of_its_plan(self):
        # Passing on the first domain made the second look like "the host
        # changed": repair-ip stopped on every source host with two domains.
        applied, _ = self.terminal_repair(lambda *a, **k: {})
        self.assertEqual(applied, [['a.example', 'b.example']])

    def test_the_result_of_a_failed_terminal_repair_says_whether_it_was_undone(self):
        # The version and the page are as before in both cases: only the journal
        # says that something is left to undo.
        for code, left, words in (
            ('proof-http-error', False, 'Verified: the previous deployment is back'),
            ('rollback-incomplete', True, 'Failed: the previous state could not be confirmed'),
        ):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as settings:

                def repair(*args, code=code, left=left, settings=Path(settings), **options):
                    if left:
                        (settings / web_job.JOURNAL).write_text('{}')
                    raise JobError(code)

                _, text = self.terminal_repair(repair, Path(settings))
                self.assertIn('Rollback status: ' + words, text)

    def terminal_repair(self, repair, settings=Path('/s')):
        """(the sites of each authorization, the report) of repair-ip for two domains."""

        def assess(args, settings, domain=None, web=True):
            domains = [domain] if domain else ['a.example', 'b.example']
            return {
                'kind': 'authorize', 'domain': domains[0], 'domains': domains, 'config': '/c',
                'sites': [[d, f'/etc/nginx/{d}.conf'] for d in domains], 'nginx': '/n',
                'layout': 'system', 'port': 5577, 'unit': 'e.service', 'helper': Path('/x/helper'),
                'web': web, 'explicit': True, 'real_ip': None, 'source': 'Nginx',
            }  # fmt: skip

        applied = []
        target = SimpleNamespace(
            path=Path('/srv/e'),
            unit='e.service',
            installed=lambda: '1.0.0',
            registered=lambda: True,
        )
        args = SimpleNamespace(host='/srv/e', systemd='e.service', domain=None, yes=True, extension_dir=None)  # fmt: skip
        for module in (report, consent):
            module.reset()
            self.addCleanup(module.reset)
        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (host_actions, 'standalone_target', lambda args: target),
                (host_actions, 'describe_target', lambda plan, target: None),
                (host_actions.results, 'snapshot', lambda target: {'answers': 'loaded'}),
                (host_actions.results, 'settled', lambda target, wanted: wanted),
                (host_actions.results, 'service_text', lambda target: 'active'),
                (terminal_setup, 'private_settings_dir', lambda host: settings),
                (terminal_setup, 'assess', assess),
                (terminal_setup, 'apply', lambda found: applied.append(found['domains']) or True),
                (terminal_setup, 'record_result', lambda result: None),
                (terminal_setup.host_env, 'detect_host', Path),
                (terminal_setup.deploy, 'managed', lambda path: True),
                (terminal_setup.deploy, 'version', lambda path: '1.0.0'),
                (terminal_setup.os, 'geteuid', lambda: 1000),
                (web_job, 'repair_job', repair),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            with contextlib.suppress(JobError):
                self.assertTrue(host_actions.run_repair_ip(args))
            return applied, report.render()

    def test_a_docker_repair_names_the_domains_it_left_as_they_were(self):
        from proxy_repair import docker_job

        jobs = {'id': '0' * 8 + '-0000-0000-0000-' + '0' * 12, 'action': 'repair-ip'}
        queue = SimpleNamespace(
            fd=None, uid=0, gid=0, unlink=lambda name: None, read=lambda name: jobs,
            lstat=lambda name: SimpleNamespace(st_nlink=1),
        )  # fmt: skip
        caps = {'update': False, 'repair': {'domain': 'a.example'}}
        outcome = {'verified': ['b.example'], 'refused': [('a.example', 'nginx-route-unsupported')]}
        with patch.object(
            docker_agent, 'load_state', return_value={'seen': [], 'releases': {}, 'history': []}
        ), patch.object(docker_agent, 'save_state'), patch.object(
            docker_agent.os, 'open', lambda *a, **k: REAL_OPEN(os.devnull, os.O_WRONLY)
        ), patch.object(docker_agent.os, 'fchown'), patch.object(
            docker_host, 'grant_state', return_value='usable'
        ), patch.object(docker_host, 'save_capabilities'), patch.object(
            docker_job, 'repair', return_value=outcome
        ), contextlib.redirect_stdout(io.StringIO()):
            result = docker_agent.process(
                queue, SimpleNamespace(home=Path('/x')), None, lambda *a: None, caps
            )
        self.assertEqual((result[0], result[5], result[6]), ('succeeded', None, None))
        self.assertEqual(result[7], [['a.example', 'nginx-route-unsupported']])
        with patch.object(docker_agent, 'repair_details', return_value={}), patch.object(
            docker_host, 'grant_state', return_value='consumed'
        ):
            shown = docker_agent.status_payload(
                'succeeded',
                None,
                'health',
                None,
                'repair-ip',
                None,
                {},
                caps,
                None,
                None,
                result[7],
            )
        self.assertEqual(shown['notRepaired'], result[7])


if __name__ == '__main__':
    unittest.main()
