"""Tianai where the panel resets the directory of a deployment, and elsewhere:
one state in every view, and no request that cannot succeed is carried out.

An administrator of a BaoTa server was shown "installed, damaged" with a repair
that never helped, because a preference of an earlier release was kept while
Tianai itself had been skipped on purpose.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'test'))
sys.path.insert(0, str(ROOT / 'scripts'))

from fake_host import Host, store  # noqa: E402
from manager import (  # noqa: E402
    common,
    components,
    consent,
    deploy,
    environment,
    health,
    preflight,
    report,
    status,
    tianai_runtime,
)

FACT = '当前部署目录不支持内置天爱，已跳过，无需修复。'
WHY = '宝塔会定期重设此目录的文件权限，可能导致内置 Java 无法运行。其他验证码不受此限制。'
STATE = '当前部署目录不支持，已跳过，无需修复'
# What must not be said about something that is not a fault.
FALSE = ('已损坏', '已安装 /', '安装或修复', '空闲休眠', '文件缺失')


def runtime(folder, damaged=False):
    """A private runtime with its manifest, as install-runtime.js leaves it."""
    java = folder / '.runtime' / 'jre' / 'bin' / 'java'
    java.parent.mkdir(parents=True)
    java.write_text('java')
    java.chmod(0o755)
    digest = hashlib.sha256(b'java').hexdigest()
    (folder / '.runtime' / 'jre.manifest.json').write_text(
        json.dumps(
            {'version': 1, 'files': {'bin/java': {'size': 4, 'sha256': digest, 'exec': True}}}
        )
    )
    marker(folder)
    if damaged:
        java.write_text('jav!')


def service(folder):
    """The service file and its checksum, which every release brings along."""
    if (folder / 'runtime').is_symlink():
        # A deployment of fake_host: the folder of this repository, whose own
        # service file is not the one to write to.
        (folder / 'runtime').unlink()
        shutil.copytree(
            ROOT / 'runtime',
            folder / 'runtime',
            ignore=shutil.ignore_patterns('tianai-service.jar', 'SHA256SUMS'),
        )
    (folder / 'runtime').mkdir(parents=True, exist_ok=True)
    (folder / 'runtime' / 'tianai-service.jar').write_text('jar')
    (folder / 'runtime' / 'SHA256SUMS').write_text(
        hashlib.sha256(b'jar').hexdigest() + '  tianai-service.jar\n'
    )


def marker(folder):
    service(folder)
    (folder / '.runtime').mkdir(parents=True, exist_ok=True)
    (folder / '.runtime' / 'tianai-enabled').touch()


class Places(unittest.TestCase):
    """The state from the place and the files, without any program."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.panel, self.outside = self.root / 'www' / 'dk_project', self.root / 'srv'
        self.panel.mkdir(parents=True)
        self.outside.mkdir()
        p = patch.object(environment, 'baota', lambda *a: (True, 'builtin', [str(self.panel)]))
        p.start()
        self.addCleanup(p.stop)

    def deployment(self, parent, make=None):
        folder = Path(tempfile.mkdtemp(dir=parent)) / 'extension'
        folder.mkdir()
        service(folder)
        if make:
            make(folder)
        return folder

    def state(self, folder):
        target = SimpleNamespace(destination=folder, kind='source')
        with patch.object(components, 'runtime_running', return_value=False):
            return status.tianai(target), components.local_state(folder, deep=True)

    def test_the_place_decides_before_the_files_do(self):
        whole, broken = runtime, lambda f: runtime(f, damaged=True)
        for make in (None, marker, whole, broken):
            self.assertEqual(
                self.state(self.deployment(self.panel, make)), ('unsupported', 'unsupported')
            )
        for make, expected in (
            (None, ('not-installed', 'absent')),
            (whole, ('sleeping', 'installed')),
            (broken, ('sleeping', 'damaged')),
            # Chosen, supported, and its setup never finished: a real fault.
            (marker, ('damaged', 'damaged')),
        ):
            self.assertEqual(self.state(self.deployment(self.outside, make)), expected)

    def test_links_count_by_where_they_lead(self):
        inside, beside = (self.deployment(p, marker) for p in (self.panel, self.outside))
        into, out = self.outside / 'into', self.panel / 'out'
        into.symlink_to(inside.parent)
        out.symlink_to(beside.parent)
        self.assertEqual(self.state(into / 'extension')[0], 'unsupported')
        self.assertEqual(self.state(out / 'extension')[0], 'damaged')

    def test_a_place_that_cannot_be_seen_is_neither(self):
        folder = self.deployment(self.outside, marker)
        for refuse in (
            patch.object(Path, 'resolve', side_effect=PermissionError),
            patch.object(Path, 'exists', side_effect=PermissionError),
        ):
            with refuse:
                record = components.place(folder)
                self.assertEqual(record['state'], 'unknown')
            self.assertEqual(components.local_state(folder, record=record), 'undetermined')
        text = components.unsupported_text(record)[0]
        self.assertIn('无法确认', text[0])
        self.assertNotIn('宝塔', ''.join(components.unsupported_text(record)[1]))

    def test_nothing_is_blocked_for_a_panel_an_architecture_or_a_name(self):
        for folder in (self.root / 'www' / 'wwwroot2', self.root / 'www' / 'dk_project2'):
            folder.mkdir()
            self.assertEqual(components.place(folder)['state'], 'supported')
        with patch.object(status.platform, 'machine', return_value='aarch64'):
            self.assertEqual(components.place(self.outside)['state'], 'supported')

    def test_a_new_deployment_is_judged_by_the_directory_it_will_be_in(self):
        self.assertEqual(
            components.place(self.panel / 'new' / 'x')['state'], 'protected_environment'
        )
        self.assertEqual(components.place(self.outside / 'new' / 'x')['state'], 'supported')

    def plan(self, folder, wanted):
        plan = consent.Plan('x')
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': 'zh'}):
            preflight.describe_tianai(plan, folder, wanted)
            return plan.render()

    def test_the_plan_names_the_place_only_where_it_matters(self):
        kept = self.deployment(self.panel, marker)
        self.assertIn('检测结果:\n  - ' + FACT, self.plan(kept, False))
        asked = self.plan(kept, True)
        self.assertIn('注意:\n  - 安装或修复内置天爱：无法执行。' + FACT, asked)
        self.assertIn('本计划只执行其余操作。', asked)
        self.assertIn('未选择，不安装', self.plan(self.deployment(self.panel), False))
        self.assertIn('安装:\n  - 天爱 Java 运行时', self.plan(self.deployment(self.outside), True))

    def test_the_component_choice_leaves_out_what_cannot_be_had(self):
        class Tty:
            def __init__(self, *answers):
                self.answers, self.text = list(answers), ''

            def readline(self):
                return self.answers.pop(0) + '\n'

            def write(self, text):
                self.text += text

            def flush(self):
                pass

        import tui

        def choose(place, *answers):
            tty = Tty(*answers)
            return components.choose(tui.UI(tty, 'zh', False), 'v1', place), tty.text

        everything = ('tianai', 'online_update', 'nginx')
        self.assertEqual(choose(self.outside, '')[0], everything)
        chosen, text = choose(self.panel / 'new', '')
        self.assertEqual(chosen, everything[1:])
        self.assertIn('1. 天爱验证码运行时（当前部署目录不支持）', text)
        self.assertIn('4. 安装全部可用组件（推荐）', text)
        # Named itself it is refused with the reason, and asked again.
        chosen, text = choose(self.panel / 'new', '12', '2')
        self.assertEqual(chosen, ('online_update',))
        self.assertIn(FACT, text)
        self.assertIs(choose(self.panel / 'new', '0')[0], components.BACK)
        self.assertEqual(choose(self.panel / 'new', '5')[0], ())


class Health(Places):
    def rows(self, folder, types=('turnstile',), external=False, state=None):
        checker = health.Check.__new__(health.Check)
        checker.target = SimpleNamespace(destination=folder)
        checker.rows, checker.live = [], {}
        checker.ui = SimpleNamespace(lang='zh', t=lambda zh, en: zh, paint=lambda color, text: text)
        checker.state = {
            'tianai': state or self.state(folder)[0],
            'update': 'unauthorized',
            'host_service': 'absent',
            'helper': 'not-installed',
            'repair': 'unauthorized',
        }
        checker.summary = {
            'present': True,
            'paired': True,
            'providers': {},
            'captcha': {'types': list(types)},
            'tianai': {'external': external},
        }
        with patch.object(components, 'runtime_running', return_value=False):
            checker.components()
        checker.provider('tianai', health.PROVIDERS['tianai'], 'tianai' in types, None)
        return [row for row in checker.rows if '天爱' in row[2]]

    def test_information_and_no_repair(self):
        for make in (marker, runtime, lambda f: runtime(f, damaged=True)):
            folder = self.deployment(self.panel, make)
            found = self.rows(folder)
            self.assertEqual({level for _, level, _ in found}, {'info'}, found)
            text = '\n'.join(row[2] for row in found)
            self.assertIn(FACT + WHY, text)
            for word in FALSE:
                self.assertNotIn(word, text)
            self.assertEqual('未使用的运行时文件' in text, make is not marker)

    def test_a_real_fault_elsewhere_stays_one(self):
        folder = self.deployment(self.outside, lambda f: runtime(f, damaged=True))
        found = self.rows(folder)
        self.assertIn('error', {level for _, level, _ in found})
        self.assertIn('请执行“安装或修复”', '\n'.join(row[2] for row in found))

    def test_a_sign_in_that_needs_it_is_the_real_risk(self):
        folder = self.deployment(self.panel, marker)
        found = {row[2].split('：')[0]: row for row in self.rows(folder, ('tianai',))}
        self.assertEqual(found['天爱运行时'][1], 'info')
        self.assertEqual(found['天爱验证码'][1], 'error')
        self.assertIn('登录可能无法完成；请改用其他验证码', found['天爱验证码'][2])
        # A Tianai service of its own has nothing to do with this directory.
        found = {
            row[2].split('：')[0]: row for row in self.rows(folder, ('tianai',), external=True)
        }
        self.assertNotIn('无法运行', found['天爱验证码'][2])
        self.assertIn('外部服务', found['天爱验证码'][2])


def snapshot(folder):
    """Every file with its content, mode, owner and time."""
    out = {}
    for base, folders, files in os.walk(folder):
        for name in (*folders, *files):
            path = Path(base) / name
            info = path.lstat()
            # The operation log says that there was a request; its folder and
            # the lock of the menu are not the deployment's.
            if 'state/electerm-captcha-plus' in str(path):
                continue
            content = path.read_bytes() if path.is_file() and info.st_size < 200000 else None
            out[str(path)] = (info.st_mode, info.st_uid, info.st_size, content)
    return out


class RealPrograms(unittest.TestCase):
    """The menu, the command and install.sh as they are, on a host with a panel."""

    def setUp(self):
        self.host = Host(self)
        self.host.panel(self.host.root / 'one', self.host.root / 'src')
        self.path, settings = self.host.compose('one', ['web'], origin='one.example.com')
        self.settings = settings['web']
        self.docker = self.path.parent / '.captcha-plus-web' / 'extension'
        self.source_path, self.source_settings = self.host.source(
            'src/electerm-web', 'electerm-web.service'
        )
        self.source = self.source_path.parent / 'electerm-web-captcha-plus-installed'
        for folder in (self.docker, self.source):
            marker(folder)
        self.host.record('docker', self.path, 'web')
        self.host.record('source', self.source_path, unit='electerm-web.service')
        self.host.calls()

    def host_file(self, path):
        """What the synthetic host itself keeps, not a deployment's."""
        name = Path(path).relative_to(self.host.root).parts[0]
        return name in ('calls', 'programs', 'world.json', 'site', 'loaded')

    def base(self, number, action):
        if number == 1:
            return ['docker', action, '--compose-file', str(self.path), '--service', 'web', '--project-name', 'one']  # fmt: skip
        return ['source', action, '--host', str(self.source_path), '--systemd', 'electerm-web.service']  # fmt: skip

    def install(self, number, action, *more, lang='zh'):
        self.host.env['CAPTCHA_PLUS_LANG'] = lang
        result = self.host.root / 'result.json'
        self.host.env['CAPTCHA_PLUS_RESULT'] = str(result)
        result.unlink(missing_ok=True)
        code, text = self.host.run(*self.base(number, action), *more, program='scripts/install.py')
        found = json.loads(result.read_text())['status'] if result.exists() else None
        result.unlink(missing_ok=True)
        return code, found, text

    def test_the_menu_says_the_same_everywhere_and_offers_no_repair(self):
        # Component Management, Tianai, back, Service Maintenance, health check.
        code, text = self.host.terminal(
            '--deployment', '1', '--lang', 'zh', answers=['2', '1', '1', '0', '0', '3', '1', '', '0', '0']
        )  # fmt: skip
        self.assertEqual(code, 0, text)
        self.assertGreaterEqual(text.count(STATE), 2, text)
        screen = text.split('== 天爱验证码运行时 ==', 1)[1].split('\n== ', 1)[0]
        self.assertIn(FACT + '\n' + WHY, screen)
        self.assertNotIn('1. ', screen.split('─' * 40, 1)[1])
        self.assertIn('0. 返回', screen)
        for word in FALSE:
            self.assertNotIn(word, screen)
        # Typing the old number all the same starts nothing.
        self.assertIn('无效的输入', screen)
        self.assertNotIn('执行计划', text)
        self.assertIn(FACT + WHY, text.split('== 天爱验证码运行时 ==')[-1])
        self.assertEqual(self.host.calls(), [])

    def test_a_request_for_the_runtime_alone_changes_nothing_however_often(self):
        for number in (1, 2):
            before = snapshot(self.host.root)
            self.host.commands()
            for _ in range(3):
                for action, more in (
                    # What the menu runs now, and what a menu of an earlier
                    # release or a script still runs.
                    ('install-tianai', ('--yes',)),
                    ('upgrade', ('--tianai', '--yes')),
                    ('install', ('--tianai', '--yes')),
                ):
                    code, found, text = self.install(number, action, *more)
                    self.assertEqual((code, found), (1, 'refused'), text)
                    self.assertIn('[未执行] 当前部署无法执行所请求的操作，未做任何更改', text)
                    self.assertIn(FACT + WHY, text)
                    # The log of a run that did nothing is not kept, nor named.
                    for word in ('成功', '失败', '备份', '计划', '回滚', '操作日志'):
                        self.assertNotIn(word, text)
            self.assertEqual(self.host.calls(), [])
            # Nothing was run that starts, stops, builds, fetches or writes.
            looked = {'config', 'ps', 'inspect', 'is-active', 'show', 'list-units', 'list-unit-files', 'ls', 'exec', 'version', 'info', 'cat'}  # fmt: skip
            for command in self.host.commands():
                self.assertTrue(looked & set(command), command)
                self.assertFalse({'up', 'run', 'restart', 'stop', 'start', 'pull', 'build', 'rm', 'create', 'daemon-reload', 'enable'} & set(command), command)  # fmt: skip
            after = snapshot(self.host.root)
            changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
            self.assertEqual({k for k in changed if not self.host_file(k)}, set())
            code, found, text = self.install(number, 'upgrade', '--tianai', '--yes', lang='en')
            self.assertEqual((code, found), (1, 'refused'))
            self.assertIn('[Not Performed] The requested operation is not possible', text)
            self.assertIn('leave out --tianai', text)

    def test_a_runtime_that_cannot_be_had_says_why(self):
        # Where it is supported, and the archive cannot be fetched.
        self.host.panel()
        npm = self.host.root / 'bin' / 'npm'
        npm.write_text('#!/bin/sh\necho "Java download failed: 503"\nexit 1\n')
        npm.chmod(0o755)
        for name in tianai_runtime.NEEDED:
            if not (self.source / name).exists():
                (self.source / name).symlink_to(ROOT / name)
        before = snapshot(self.source)
        code, found, text = self.install(2, 'install-tianai', '--yes')
        self.assertEqual((code, found), (1, 'failed'), text)
        self.assertIn('原有文件未改动', text)
        self.assertIn('Java download failed: 503', text)
        self.assertEqual(self.host.calls(), [])
        self.assertEqual(snapshot(self.source), before)

    def test_a_damaged_service_file_is_refused_and_the_way_out_is_named(self):
        self.host.panel()
        for number, folder in ((1, self.docker), (2, self.source)):
            runtime(folder)
            break_service(folder, 'file cut off')
            before = snapshot(self.host.root)
            for _ in range(2):
                code, found, text = self.install(number, 'install-tianai', '--yes')
                self.assertEqual((code, found), (1, 'refused'), text)
                self.assertIn('[未执行] 当前部署无法执行所请求的操作，未做任何更改', text)
                self.assertIn('天爱服务文件不完整或被修改。', text)
                self.assertIn('请在宿主机运行 electerm-captcha repair', text)
                for word in ('Traceback', '执行计划', '成功', '备份', '回滚'):
                    self.assertNotIn(word, text)
            self.assertEqual(self.host.calls(), [])
            after = snapshot(self.host.root)
            changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
            self.assertEqual({k for k in changed if not self.host_file(k)}, set())
            for command in ('status', 'doctor'):
                _, text = self.host.run(command, '--deployment', str(number), '--lang', 'zh')
                # The made-up docker of this host does not know its version.
                self.assertNotIn('Traceback', text.split('\n环境\n')[0])
                self.assertIn('服务文件', text)
            # The menu names it and does not offer what cannot help.
            _, text = self.host.terminal(
                '--deployment', str(number), '--lang', 'zh', answers=['2', '1', '1', '0', '0', '0']
            )
            screen = text.split('== 天爱验证码运行时 ==', 1)[1].split('\n== ', 1)[0]
            self.assertIn('完整性：服务文件损坏或缺失，需重新安装当前版本的扩展', screen)
            self.assertIn('electerm-captcha repair', screen)
            self.assertNotIn('1. ', screen.split('─' * 40, 1)[1])
            self.assertNotIn('执行计划', text)

    def test_what_else_was_asked_for_needs_its_own_consent(self):
        # Another component, or another release, is more than the runtime: the
        # plan says what is not possible, and nothing happens without a yes.
        for more in (('--online-update',), ('--version', 'v0.16.0')):
            code, found, text = self.install(1, 'upgrade', '--tianai', *more)
            self.assertEqual((code, found), (1, 'cancelled'), text)
            self.assertIn('安装或修复内置天爱：无法执行。' + FACT, text)
            self.assertIn('本计划只执行其余操作。', text)
        self.assertEqual(self.host.calls(), [])

    def test_status_and_doctor_agree_with_the_menu(self):
        for number in (1, 2):
            for command in ('status', 'doctor'):
                _, text = self.host.run(command, '--deployment', str(number), '--lang', 'zh')
                self.assertTrue(STATE in text or FACT + WHY in text, text)
                self.assertNotIn('已损坏', text)
                self.assertNotIn('安装或修复', text)

    def test_a_sign_in_that_needs_it_is_warned_about_and_left_alone(self):
        store(self.settings, {'CAPTCHA_TYPE': 'tianai'})
        before = store(self.settings)
        _, text = self.host.terminal(
            '--deployment', '1', '--lang', 'zh', answers=['2', '1', '0', '0', '0']
        )
        self.assertIn('注意：当前登录要求内置天爱，登录可能无法完成。', text)
        self.assertIn('electerm-captcha recover-captcha', text)
        self.assertEqual(store(self.settings), before)


class Alone(Places):
    """The runtime installed or repaired where it is supported, and nothing else."""

    def target(self, make=None):
        folder = self.deployment(self.outside, make)
        for name in ('package.json', 'failure-log.js'):
            (folder / name).write_text('{}')
        for name in ('captcha', 'scripts'):
            (folder / name).mkdir()
        (folder / 'scripts' / 'core.js').write_text('core')
        host = folder.parent / 'host'
        host.mkdir()
        return SimpleNamespace(kind='source', destination=folder, path=host, home=None)

    def run_repair(self, target, setup):
        report.reset()
        consent.reset()
        plan = consent.Plan('x')
        facts = tianai_runtime.plan_repair(target, plan)
        if facts is None:
            return None
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(consent.accept(plan, assume_yes=True))
            with patch.object(deploy, 'in_stage', setup):
                tianai_runtime.repair(target, facts)
        return report._entries

    def test_installed_and_repaired_without_touching_the_extension(self):
        def setup(stage, command, image):
            self.assertEqual((command, image), (deploy.TIANAI_SETUP, None))
            self.assertNotEqual(stage, target.destination)
            shutil.rmtree(stage / 'runtime')
            runtime(stage)
            return True

        for make in (None, marker, lambda f: runtime(f, damaged=True)):
            target = self.target(make)
            core = {k: v for k, v in snapshot(target.destination).items() if '/.runtime' not in k}
            entries = self.run_repair(target, setup)
            self.assertEqual(entries, [('done', deploy.TIANAI, deploy.TIANAI_READY)])
            self.assertEqual(components.runtime_state(target.destination, deep=True), 'installed')
            self.assertTrue((target.destination / '.runtime' / 'tianai-enabled').is_file())
            after = {k: v for k, v in snapshot(target.destination).items() if '/.runtime' not in k}
            self.assertEqual(after, core)
            self.assertEqual(sorted(p.name for p in target.destination.parent.iterdir()), ['extension', 'host'])  # fmt: skip
        # Whole files are left alone, and nothing is asked.
        self.assertIsNone(self.run_repair(target, None))

    def test_a_runtime_that_does_not_pass_leaves_the_earlier_one(self):
        for outcome in (False, True):
            target = self.target(lambda f: runtime(f, damaged=True))
            before = snapshot(target.destination)

            # Refused by its self-test, or said to be fine and incomplete.
            def setup(stage, *args, passed=outcome):
                marker(stage)
                if not passed:
                    raise subprocess.CalledProcessError(1, 'sh')

            with self.assertRaises(common.InstallError):
                self.run_repair(target, setup)
            self.assertEqual(snapshot(target.destination), before)
            self.assertFalse(report.was_touched())
            self.assertEqual(sorted(p.name for p in target.destination.parent.iterdir()), ['extension', 'host'])  # fmt: skip

    def test_an_exchange_that_fails_puts_the_earlier_one_back(self):
        target = self.target(lambda f: runtime(f, damaged=True))
        before = snapshot(target.destination)
        stage = target.destination.parent / 'stage'
        marker(stage)
        with self.assertRaises(common.InstallError):
            tianai_runtime.exchange(target.destination, stage)
        self.assertEqual(snapshot(target.destination), before)

    def test_only_the_owner_repairs_a_source_deployment(self):
        target = self.target(marker)
        with patch.object(tianai_runtime.os, 'geteuid', return_value=os.geteuid() + 1), self.assertRaises(common.InstallError):  # fmt: skip
            tianai_runtime.plan_repair(target, consent.Plan('x'))

    def test_everything_its_programs_import_is_there(self):
        wanted, seen = [ROOT / 'scripts' / n for n in ('check-runtime.js', 'install-runtime.js', 'check-tianai.js')], set()  # fmt: skip
        while wanted:
            path = wanted.pop().resolve()
            if path in seen:
                continue
            seen.add(path)
            self.assertIn(path.relative_to(ROOT).parts[0], tianai_runtime.NEEDED)
            text = path.read_text()
            for name in re.findall(r"(?:from|import) '([^']+)'", text):
                if name.startswith('.'):
                    wanted.append(path.parent / name)
                else:
                    self.assertTrue(name.startswith('node:'), f'{path}: {name}')


BROKEN_SERVICE = {
    'file cut off': ('jar', 'j', '天爱服务文件不完整或被修改'),
    'file empty': ('jar', '', '天爱服务文件不完整或被修改'),
    'file missing': ('jar', None, '天爱服务文件缺失'),
    'checksum empty': ('sums', '', '校验清单为空或格式错误'),
    'checksum only spaces': ('sums', ' \n', '校验清单为空或格式错误'),
    'checksum cut off': ('sums', hashlib.sha256(b'jar').hexdigest()[:20], '校验清单为空或格式错误'),
    'checksum of another kind': ('sums', 'not a checksum\n', '校验清单为空或格式错误'),
    'checksum of another file': ('sums', '0' * 64 + '  x\n', '天爱服务文件不完整或被修改'),
    'checksum missing': ('sums', None, '校验清单缺失'),
}
ENTRY = {'size': 4, 'sha256': hashlib.sha256(b'java').hexdigest(), 'exec': True}
BROKEN_RECORD = {
    'missing': None,
    'empty': '',
    'cut off': '{"version": 1, "files": {"bin/ja',
    'not text': b'\xff\xfe\x00',
    'null': 'null',
    'a list': '[]',
    'files null': '{"version": 1, "files": null}',
    'files a list': '{"version": 1, "files": []}',
    'no files': '{"version": 1, "files": {}}',
    'without Java': json.dumps({'version': 1, 'files': {'release': ENTRY}}),
    'an entry null': json.dumps({'version': 1, 'files': {'bin/java': ENTRY, 'release': None}}),
    'an entry without a size': json.dumps({'version': 1, 'files': {'bin/java': {**ENTRY, 'size': None}}}),
    'an entry without a checksum': json.dumps({'version': 1, 'files': {'bin/java': {**ENTRY, 'sha256': 7}}}),
    'a file elsewhere': json.dumps({'version': 1, 'files': {'bin/java': ENTRY, '../x': ENTRY}}),
    'another version': json.dumps({'version': 2, 'files': {'bin/java': ENTRY}}),
}  # fmt: skip


def break_service(folder, name):
    which, content, _ = BROKEN_SERVICE[name]
    path = folder / 'runtime' / ('tianai-service.jar' if which == 'jar' else 'SHA256SUMS')
    if content is None:
        path.unlink()
    else:
        path.write_text(content)


def break_record(folder, name):
    path, content = folder / '.runtime' / 'jre.manifest.json', BROKEN_RECORD[name]
    path.unlink()
    if content is not None:
        path.write_bytes(content if isinstance(content, bytes) else content.encode())


class ExtensionPart(Alone):
    """The service file and its checksum belong to the extension: no Java
    runtime repairs them, and every view says so, however often it is asked."""

    def test_named_before_a_repair_that_cannot_help_is_offered(self):
        def setup(*args):
            raise AssertionError('Java was prepared')

        for kind in ('source', 'docker'):
            for name, (_, _, words) in BROKEN_SERVICE.items():
                target = self.target(runtime)
                target.kind = kind
                break_service(target.destination, name)
                before = snapshot(target.destination)
                for _ in range(2):
                    with self.subTest(kind=kind, name=name):
                        self.assertEqual(self.state(target.destination), ('extension-damaged',) * 2)
                        found = Health.rows(self, target.destination)
                        self.assertEqual([level for _, level, _ in found], ['error'])
                        self.assertIn(words, found[0][2])
                        self.assertIn('electerm-captcha repair', found[0][2])
                        self.assertNotIn('安装或修复', found[0][2])
                        # Where sign-in asks for it, its own line says it too.
                        needed = Health.rows(self, target.destination, ('tianai',))[-1]
                        self.assertEqual(needed[1], 'error')
                        self.assertIn('天爱验证码：已启用，服务文件损坏或缺失', needed[2])
                        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': 'zh'}), self.assertRaises(components.Impossible) as refused:  # fmt: skip
                            self.run_repair(target, setup)
                        self.assertIn(words, str(refused.exception))
                        self.assertIn('单独重装 Java 运行时无法修复', str(refused.exception))
                        self.assertFalse(report.was_touched())
                self.assertEqual(snapshot(target.destination), before)
                self.assertEqual(sorted(p.name for p in target.destination.parent.iterdir()), ['extension', 'host'])  # fmt: skip

    def test_the_same_where_java_was_never_installed_or_is_damaged_too(self):
        for make in (None, marker, lambda f: runtime(f, damaged=True)):
            target = self.target(make)
            break_service(target.destination, 'file cut off')
            with self.assertRaises(components.Impossible):
                self.run_repair(target, None)
        # Not chosen here: nothing is wrong with what is not used.
        target = self.target()
        break_service(target.destination, 'file missing')
        self.assertEqual(self.state(target.destination), ('not-installed', 'absent'))

    def test_a_directory_the_panel_resets_stays_skipped(self):
        for make in (marker, runtime):
            folder = self.deployment(self.panel, make)
            break_service(folder, 'checksum empty')
            self.assertEqual(self.state(folder), ('unsupported', 'unsupported'))
            self.assertEqual({level for _, level, _ in Health.rows(self, folder)}, {'info'})

    def test_the_release_that_replaces_it_keeps_the_java_that_is_whole(self):
        folder = self.deployment(self.outside, runtime)
        break_service(folder, 'file missing')
        stage = folder.parent / 'stage'
        stage.mkdir()
        self.assertIs(components.carry_over(folder, stage), True)
        service(stage)
        self.assertEqual(components.runtime_state(stage, deep=True), 'installed')

    def test_a_record_that_proves_nothing_is_a_damaged_runtime_and_repaired(self):
        def setup(stage, *args):
            shutil.rmtree(stage / 'runtime')
            shutil.rmtree(stage / '.runtime', ignore_errors=True)
            runtime(stage)

        for name in BROKEN_RECORD:
            with self.subTest(name=name):
                target = self.target(runtime)
                break_record(target.destination, name)
                self.assertEqual(self.state(target.destination), ('damaged', 'damaged'))
                found = Health.rows(self, target.destination)
                self.assertEqual(found[0][1], 'error')
                self.assertIn('完整性记录缺失或损坏', found[0][2])
                self.assertIn('请执行“安装或修复”', found[0][2])
                self.assertEqual(self.run_repair(target, setup), [('done', deploy.TIANAI, deploy.TIANAI_READY)])  # fmt: skip
                self.assertEqual(self.state(target.destination), ('sleeping', 'installed'))
                self.assertIsNone(self.run_repair(target, None))

    def test_a_program_error_is_not_called_damage(self):
        target = self.target(runtime)
        with patch.object(components, 'manifest_files', side_effect=RuntimeError('a bug')), self.assertRaises(RuntimeError):  # fmt: skip
            components.runtime_state(target.destination)


class Results(unittest.TestCase):
    """One outcome, and nothing below it that says another."""

    def text(self, *entries, lang='zh', refused=None):
        report.reset()
        for entry in entries:
            report.record(*entry)
        if refused:
            report.refuse(refused)
        report.finish('安装成功', only='success')
        with patch.dict(os.environ, {'CAPTCHA_PLUS_LANG': lang}):
            return report.status(), report.render()

    def tearDown(self):
        report.reset()

    def test_success_is_said_only_of_a_success(self):
        core = ('done', 'CAPTCHA Plus 核心扩展 / core', '')
        state, text = self.text(core)
        self.assertEqual((state, '安装成功' in text), ('success', True))
        state, text = self.text(core, ('refused', deploy.TIANAI, FACT))
        self.assertEqual((state, '安装成功' in text), ('partial', False))
        self.assertIn('[无法执行] 天爱验证码运行时: ' + FACT, text)
        # Kept from before and skipped as before: nothing asked for is missing.
        state, text = self.text(core, ('skipped', deploy.TIANAI, FACT))
        self.assertEqual((state, '安装成功' in text), ('success', True))
        state, text = self.text(refused='x')
        self.assertEqual((state, '安装成功' in text), ('refused', False))


if __name__ == '__main__':
    unittest.main()
