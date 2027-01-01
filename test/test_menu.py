"""The management menu, driven like a terminal; install.py runs are recorded, not executed."""

import contextlib
import io
import itertools
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'test'))
sys.path.insert(0, str(ROOT / 'scripts'))

import menu_state
import tui
from manager import backups, common, components, health, logs, release, status

TRANSCRIPTS = os.environ.get('CAPTCHA_PLUS_TRANSCRIPTS')
CJK = re.compile(r'[\u3400-\u9fff]')


class Terminal:
    def __init__(self, answers):
        self.answers = list(answers)
        self.out = io.StringIO()

    def readline(self):
        if not self.answers:
            return ''
        answer = self.answers.pop(0)
        self.out.write(answer + '\n')
        return answer + '\n'

    def write(self, text):
        self.out.write(text)

    def flush(self):
        pass


class FakeTarget:
    path = Path('/www/server/panel/data/compose/example-project/docker-compose.yaml')
    standalone = False

    def __init__(self, installed=None, kind='docker', retained=None):
        self.version = installed
        self.retained = retained
        self.kind = kind
        self.unit = 'electerm-web.service' if kind == 'source' else None
        self.service = None if kind == 'source' else 'electerm-web'

    def installed(self):
        return self.version or self.retained

    def registered(self):
        return self.version is not None

    def base(self, action):
        if self.kind == 'source':
            return ['source', action, '--host', '/srv/electerm-web', '--systemd', self.unit]
        return ['docker', action, '--compose-file', str(self.path), '--service', self.service]

    def settings_summary(self):
        return None

    @property
    def destination(self):
        return Path('/nonexistent/extension')


class Driven(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        for name, value in (('CONFIG', 'config'), ('STATE', 'state')):
            p = patch.object(tui, name, Path(self.home.name) / value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)

    def drive(
        self, answers, target, state=None, lang='en', color=False, name=None, euid=0, result=True
    ):
        """Run the menu to its end; returns (install.sh argument lists, transcript)."""
        term = Terminal(answers)
        ui = tui.UI(term, lang, color)
        os.environ['CAPTCHA_PLUS_LANG'] = lang
        menu = tui.Menu(ui, type('Options', (), {'verbose': False, 'debug': False})())
        self.runs = []
        if state is None:
            state = (
                menu_state.installed(version=target.version)
                if target.version
                else menu_state.fresh(retained=target.retained)
            )

        def run(menu, args, title, tag=None):
            self.runs.append((args, tag))
            return result

        with contextlib.ExitStack() as stack:
            for obj, attr, value in (
                (tui.Menu, 'detect', lambda self: setattr(self, 'target', target) or True),
                (tui.Menu, 'run', run),
                (tui.status, 'collect', lambda target: dict(state)),
                (tui.status, 'permissions', lambda target: dict(state)),
                (tui.inventory, 'exists', lambda path: True),
                (tui.os, 'geteuid', lambda: euid),
                # The deployment is made up; its service file is judged in
                # test_tianai_location.py.
                (components, 'service_fault', lambda destination: None),
            ):
                stack.enter_context(patch.object(obj, attr, value))
            with contextlib.suppress(EOFError):
                menu.main()
        self.left = term.answers
        text = term.out.getvalue()
        if TRANSCRIPTS and name:
            Path(TRANSCRIPTS).mkdir(parents=True, exist_ok=True)
            (Path(TRANSCRIPTS) / (name + '.txt')).write_text(text)
        return [args for args, _ in self.runs], text


def numbered(text, title):
    """The 'N. label' entries of the first screen called title."""
    screen = text.split('== ' + title + ' ==', 1)[1].split('\n== ', 1)[0]
    return re.findall(r'^(\d)\. (.+)$', screen, re.M)


class Structure(Driven):
    MAIN_EN = [
        ('2', 'Component Management'),
        ('3', 'Service Maintenance and Diagnostics'),
        ('4', 'Backup and Recovery'),
        ('5', 'Uninstallation'),
        ('6', 'Language Settings'),
        ('0', 'Exit'),
    ]
    MAIN_ZH = [
        ('2', '组件管理'),
        ('3', '服务维护与诊断'),
        ('4', '备份与恢复'),
        ('5', '卸载'),
        ('6', '语言设置'),
        ('0', '退出'),
    ]

    def test_exactly_six_categories_with_a_dynamic_first_entry(self):
        for target, en, zh in (
            (FakeTarget('0.14.2'), 'Upgrade CAPTCHA Plus', '升级 CAPTCHA Plus'),
            (FakeTarget(), 'Install CAPTCHA Plus', '安装 CAPTCHA Plus'),
            # The files a standard uninstall keeps are not an installation.
            (FakeTarget(retained='0.14.1'), 'Install CAPTCHA Plus', '安装 CAPTCHA Plus'),
        ):
            _, text = self.drive(['0'], target)
            self.assertEqual(
                numbered(text, 'Electerm Web CAPTCHA Plus'), [('1', en), *self.MAIN_EN]
            )
            _, text = self.drive(['0'], target, lang='zh')
            self.assertEqual(
                numbered(text, 'Electerm Web CAPTCHA Plus'), [('1', zh), *self.MAIN_ZH]
            )

    def test_submenus_are_the_specified_ones(self):
        expected = {
            ('2',): (
                'Component Management',
                '组件管理',
                [
                    ('Tianai CAPTCHA Runtime', '天爱验证码运行时'),
                    ('Online Update', '在线更新'),
                    ('Nginx Reverse Proxy Management', 'Nginx 反向代理管理'),
                ],
            ),
            ('2', '1'): (
                'Tianai CAPTCHA Runtime',
                '天爱验证码运行时',
                [('Install or Repair', '安装或修复'), ('Uninstall Runtime', '卸载运行时')],
            ),
            ('2', '2'): (
                'Online Update',
                '在线更新',
                [
                    ('Enable or Repair Authorization', '启用或修复授权'),
                    ('Disable and Revoke Authorization', '停用并撤销授权'),
                ],
            ),
            ('2', '3'): (
                'Nginx Reverse Proxy Management',
                'Nginx 反向代理管理',
                [
                    ('Detect and Verify', '检测与验证'),
                    (
                        'Authorize Repair in the Web Console (permission only)',
                        '授权在网页中修复（仅授权）',
                    ),
                    ('Repair Now from the Terminal', '在终端立即修复'),
                    ('Revoke Web Repair Authorization', '撤销网页修复授权'),
                    ('Restore Original Proxy Configuration', '恢复原始代理配置'),
                ],
            ),
            ('3',): (
                'Service Maintenance and Diagnostics',
                '服务维护与诊断',
                [
                    ('Comprehensive Health and Security Check', '全面健康与安全检查'),
                    ('Restart Service', '重启服务'),
                    ('View Rate Limits and Resource Protection', '查看限流与资源保护'),
                    ('View Logs', '查看日志'),
                ],
            ),
            ('3', '4'): (
                'View Logs',
                '查看日志',
                [
                    ('Installer Operation Logs', '安装器操作日志'),
                    ('Electerm Web Service Logs', 'Electerm Web 服务日志'),
                    ('Host Agent Logs', '宿主代理日志'),
                    ('Online Update Logs', '在线更新日志'),
                    ('Nginx Repair Logs', 'Nginx 修复日志'),
                    ('Tianai Runtime Logs', '天爱运行时日志'),
                ],
            ),
            ('4',): (
                'Backup and Recovery',
                '备份与恢复',
                [
                    ('Create Backup', '创建备份'),
                    ('View and Restore Local Backups', '查看与恢复本地备份'),
                    ('Roll Back to a Specified Official Release', '回滚到指定正式版本'),
                    ('Backup Retention Settings', '备份保留设置'),
                    ('Clean Historical Backups', '清理历史备份'),
                ],
            ),
            ('5',): (
                'Uninstallation',
                '卸载',
                [
                    (
                        'Standard Uninstallation (Preserve Extension Data)',
                        '标准卸载（保留扩展数据）',
                    ),
                    (
                        'Complete Uninstallation (Remove Extension Data)',
                        '完全卸载（删除扩展数据）',
                    ),
                ],
            ),
        }
        with patch.object(backups, 'retention', lambda t: 2), patch.object(
            backups, 'restoring', lambda t: None
        ):
            for path, (en, zh, entries) in expected.items():
                back = ['0'] * (len(path) + 1)
                for i, (lang, title) in enumerate((('en', en), ('zh', zh))):
                    runs, text = self.drive([*path, *back], FakeTarget('0.14.2'), lang=lang)
                    self.assertEqual(
                        numbered(text, title),
                        [(str(n), e[i]) for n, e in enumerate(entries, 1)]
                        + [('0', ('Back', '返回')[i])],
                        path,
                    )
                    # Which deployment it is about is its first line.
                    head = text.split('== ' + title + ' ==', 1)[1].split('\n')[1]
                    line = (
                        'Current deployment: a.example and 1 more · Docker Compose · 127.0.0.1:15577 · electerm-web',
                        '当前部署：a.example 等 2 个域名 · Docker Compose · 127.0.0.1:15577 · electerm-web',
                    )[i]
                    self.assertEqual(head, line, path)
                    # 0 goes back one level everywhere, and nothing was run.
                    self.assertEqual((runs, self.left), ([], []))

    def test_removed_entries_are_gone(self):
        with patch.object(backups, 'retention', lambda t: 2), patch.object(
            backups, 'restoring', lambda t: None
        ):
            _, text = self.drive(
                [
                    '2',
                    '1',
                    '0',
                    '2',
                    '0',
                    '3',
                    '0',
                    '0',
                    '3',
                    '4',
                    '0',
                    '0',
                    '4',
                    '0',
                    '5',
                    '0',
                    '6',
                ]
                + ['0', '0'],
                FakeTarget('0.14.2'),
            )
        for gone in (
            'Reinstall',
            'Install a specified',
            'Switch deployment',
            'Reverse proxy repair',
            'Defense in depth',
            'Re-verify',
            'Update the repair helper',
            'Advanced diagnostics',
        ):
            self.assertNotIn(gone.lower(), text.lower())
        self.assertEqual(self.left, [])
        entries = [label for _, label in re.findall(r'^(\d)\. (.+)$', text, re.M)]
        self.assertEqual(entries.count('Repair Now from the Terminal'), 1)

    def test_only_the_chosen_language_is_shown(self):
        answers = ['2', '1', '0', '2', '0', '3', '0', '0', '3', '4', '0', '0', '5', '0', 'x', '0']
        _, text = self.drive(answers, FakeTarget('0.14.2'))
        self.assertFalse(CJK.search(text), text)
        _, text = self.drive(answers, FakeTarget('0.14.2'), lang='zh')
        for word in ('Select', 'Back', 'Exit', 'Installed', 'Authorized', 'Unknown', 'Status'):
            self.assertNotIn(word, text)

    def test_main_menu_needs_no_network_and_changes_nothing(self):
        with patch.object(release, 'tags', side_effect=AssertionError('network')), patch.object(
            release, 'latest_tag', side_effect=AssertionError('network')
        ):
            runs, text = self.drive(['0'], FakeTarget('0.14.2'), name='main-en')
        self.assertEqual(runs, [])
        self.assertIn('Domains       a.example, b.example', text)
        self.assertIn('Tianai Runtime: Installed / Sleeping', text)

    def test_language_is_changed_and_kept(self):
        _, text = self.drive(['6', '1', '0'], FakeTarget('0.14.2'))
        self.assertIn('终端管理中心', text)
        self.assertEqual(tui.load_config()['lang'], 'zh')
        self.assertEqual(os.environ['CAPTCHA_PLUS_LANG'], 'zh')

    def test_first_language_question_is_saved(self):
        term = Terminal(['2'])
        ui = tui.UI(term, 'zh', False)
        self.assertEqual(tui.choose_language(ui), 'en')
        self.assertEqual(tui.choose_language(tui.UI(Terminal([]), 'zh', False)), 'en')

    def test_colors_only_when_enabled(self):
        _, text = self.drive(['0'], FakeTarget('0.14.2'), color=True)
        self.assertIn('\033[1;36m', text)
        _, text = self.drive(['0'], FakeTarget('0.14.2'))
        self.assertNotIn('\033[', text)

    def test_unprotected_service_is_a_warning(self):
        state = menu_state.installed(extension='not-loaded')
        _, text = self.drive(['0'], FakeTarget('0.14.2'), state)
        self.assertIn('WITHOUT CAPTCHA Plus', text)
        self.assertIn('Not loaded: password-only sign-in', text)


class Input(Driven):
    def test_enter_alone_is_no_wrong_choice(self):
        # Enter once more than "Press Enter to go back" needs: the menu that
        # comes next asks again and neither complains nor draws itself anew.
        runs, text = self.drive(
            ['2', '2', '1', '', '', '  ', '0', '0', '', '0'], FakeTarget('0.14.2')
        )
        self.assertEqual([r[1] for r in runs], ['authorize-update'])
        self.assertNotIn('Not a valid choice', text)
        self.assertEqual(text.count('== Online Update =='), 2)
        self.assertEqual(self.left, [])

    def test_a_wrong_choice_is_still_one(self):
        for wrong in ('7', 'x', '12'):
            runs, text = self.drive(['2', wrong, '', '0', '0'], FakeTarget('0.14.2'))
            self.assertEqual((runs, text.count('Not a valid choice')), ([], 1))
            self.assertEqual(text.count('== Component Management =='), 2)

    def test_a_label_is_complete_and_in_one_language(self):
        _, text = self.drive(['6', '0', '2', '0', '0'], FakeTarget('0.14.2'), lang='zh')
        # Seen as "语言置" in a copied terminal text: the menu itself writes it whole.
        self.assertIn('\n6. 语言设置\n', text)
        self.assertIn('== 语言设置 ==', text)
        self.assertNotIn('Tianai', text)


class Repair(Driven):
    """A permission, a repair and what holds now are three different things."""

    def nginx(self, lang='zh', **state):
        _, text = self.drive(['2', '3', '0', '0', '0'], FakeTarget('0.14.2'), menu_state.installed(**state), lang=lang)  # fmt: skip
        return text.split('== ' + ('Nginx 反向代理管理' if lang == 'zh' else 'Nginx Reverse Proxy Management') + ' ==')[1]  # fmt: skip

    def test_the_menu_says_which_entry_only_gives_a_permission(self):
        text = self.nginx()
        self.assertIn('\n2. 授权在网页中修复（仅授权）\n3. 在终端立即修复\n', text)
        text = self.nginx('en')
        self.assertIn('\n2. Authorize Repair in the Web Console (permission only)\n3. Repair Now from the Terminal\n', text)  # fmt: skip

    def test_three_facts_on_three_lines(self):
        done = {'at': 1767000000, 'by': 'console', 'result': 'completed'}
        when = status.when(1767000000)
        # Granted and never repaired.
        text = self.nginx(repair='valid', real_ip='not-configured')
        for line in ('网页修复授权：有效', '上次修复：没有记录', '真实访客 IP：未配置'):
            self.assertIn('\n' + line + '\n', text)
        # A used or expired permission takes nothing back.
        for state, word in (('consumed', '已使用'), ('expired', '已过期'), ('unauthorized', '未授权')):  # fmt: skip
            text = self.nginx(
                repair=state, last_repair=done, verified_at=1767000000,
                real_ip_domains=[('a.example', 'holds', None), ('b.example', 'holds', None)],
            )  # fmt: skip
            self.assertIn('\n网页修复授权：' + word, text)
            self.assertIn(f'\n上次修复：{when} 在网页中已完成\n', text)
            self.assertIn('\n真实访客 IP：已验证（当前有效', text)
        # A repair that failed, and what an earlier one achieved.
        text = self.nginx(
            last_repair={**done, 'by': 'terminal', 'result': 'failed', 'code': 'nginx-test-failed'},
            verified_at=1767000000, real_ip='unconfirmed',
            verified_names=['a.example', 'b.example'],
            real_ip_domains=[('a.example', 'holds', None), ('b.example', 'unknown', 'http-502')],
        )  # fmt: skip
        self.assertRegex(text, r'上次修复：\S+ \S+ 在终端失败，已回滚（.+）\n')
        self.assertIn(f'真实访客 IP：1 个已验证，1 个无法确认（b.example：Nginx 返回 HTTP 502；a.example：当前有效；上次完整验证：{when}）', text)  # fmt: skip

    def test_domains_are_counted_as_domains(self):
        text = self.nginx(site_files=['/etc/nginx/conf.d/both.conf'])
        self.assertIn('\n登录域名：2 个（a.example、b.example）\nNginx 站点文件：1 个\n', text)
        self.assertNotIn('关联站点', text)
        self.assertIn('\nSign-in Domains: 2 (a.example, b.example)\n', self.nginx('en'))


class Selection(Driven):
    ALL = ('tianai', 'online_update', 'nginx')

    def test_every_documented_input(self):
        for text, chosen in {
            '1': ('tianai',),
            '2': ('online_update',),
            '3': ('nginx',),
            '12': ('tianai', 'online_update'),
            '13': ('tianai', 'nginx'),
            '23': ('online_update', 'nginx'),
            '123': self.ALL,
            '4': self.ALL,
            '5': (),
            '': self.ALL,
        }.items():
            self.assertEqual(components.parse_selection(text), chosen, text)
        self.assertIs(components.parse_selection('0'), components.BACK)

    def test_invalid_and_ambiguous_inputs_are_refused(self):
        for text in ('6', '14', '15', '45', '10', '01', '11', '21', '321', '1,3', '1 3', 'a', '-1'):
            self.assertIsNone(components.parse_selection(text), text)

    def install(self, answers, kind='docker', lang='en'):
        with patch.object(release, 'checkout_available', return_value=True):
            return self.drive(answers, FakeTarget(kind=kind), lang=lang)

    def test_one_selection_goes_straight_to_one_installer_run(self):
        for kind, (answer, flags) in itertools.product(
            ('docker', 'source'),
            {
                '13': ['--tianai', '--web-repair'],
                '': ['--tianai', '--online-update', '--web-repair'],
                '5': [],
                '2': ['--online-update'],
                '3': ['--web-repair'],
            }.items(),
        ):
            target = FakeTarget(kind=kind)
            # Selection, the pause after the run, exit: no further input.
            runs, text = self.install(['1', answer, '', '0'], kind)
            self.assertEqual(runs, [target.base('install') + flags], (kind, answer))
            self.assertEqual(self.left, [])
            self.assertEqual(self.runs[0][1], tui.own_version())

    def test_screen_text_in_both_languages(self):
        _, text = self.install(['1', '0', '0'])
        for line in (
            'Required Component:',
            '  CAPTCHA Plus Core Extension',
            '  1. Tianai CAPTCHA Runtime',
            '  2. Online Update and Host Authorization',
            '  3. Nginx Reverse Proxy Management and Repair Authorization',
            '  4. Install All Components (Recommended)',
            '  5. Install Core Extension Only',
            '  0. Back',
            'For example, enter 13 to install components 1 and 3.',
            'Select [4]: ',
        ):
            self.assertIn(line, text)
        self.assertIn('Target Version: v', text)
        self.assertNotIn('[x]', text)
        _, text = self.install(['1', '0', '0'], lang='zh')
        for line in (
            '  1. 天爱验证码运行时',
            '  2. 在线更新及宿主授权',
            '  3. Nginx 反向代理管理及修复授权',
            '  4. 安装全部组件（推荐）',
            '  5. 仅安装核心扩展',
            '  0. 返回',
            '支持多选，例如输入 13 安装组件 1 和 3。',
            '请选择 [4]：',
        ):
            self.assertIn(line, text)

    def test_back_and_invalid_input_change_nothing(self):
        runs, text = self.install(['1', '14', '31', '0', '0'])
        self.assertEqual(runs, [])
        self.assertEqual(text.count('Not a valid selection; nothing was changed'), 2)
        runs, _ = self.install(['1'])
        self.assertEqual(runs, [])

    def test_a_new_docker_deployment_uses_the_same_selection(self):
        term = Terminal(['/srv/new', '8090', 'https://login.example.com', '12', ''])
        ui = tui.UI(term, 'en', False)
        menu = tui.Menu(ui, None)
        runs = []
        with patch.object(
            tui.Menu, 'run', lambda self, args, title, tag=None: runs.append(args) or True
        ), patch.object(release, 'checkout_available', return_value=True):
            menu.create()
        self.assertEqual(
            runs,
            [
                ['docker', 'create', '--directory', '/srv/new', '--port', '8090']
                + ['--origin', 'https://login.example.com', '--tianai', '--online-update']
            ],
        )
        self.assertIn('== Select Installation Components ==', term.out.getvalue())


class Upgrade(Driven):
    def upgrade(self, target='0.14.2', latest='v0.14.3', state=None, own=None):
        with patch.object(release, 'checkout_available', return_value=own is not None), patch.object(
            tui, 'own_version', return_value=own or 'v0.14.2'
        ), patch.object(
            release, 'latest_tag', **({'return_value': latest} if latest else {'side_effect': common.InstallError('Could not list releases from GitHub (network required): x')})
        ):  # fmt: skip
            return self.drive(['1', '', '0'], FakeTarget(target), state)

    def test_no_component_question_and_no_option(self):
        runs, text = self.upgrade()
        self.assertEqual(runs, [FakeTarget('0.14.2').base('upgrade')])
        self.assertEqual(self.runs[0][1], 'v0.14.3')
        self.assertNotIn('Select Installation Components', text)
        self.assertEqual(self.left, [])

    def test_already_latest_runs_nothing(self):
        runs, text = self.upgrade(latest='v0.14.2')
        self.assertEqual(runs, [])
        self.assertIn('Already the latest release: v0.14.2', text)

    def test_a_lost_registration_is_repaired_with_the_same_release(self):
        state = menu_state.installed(extension='not-loaded')
        runs, _ = self.upgrade(latest='v0.14.2', state=state)
        self.assertEqual(len(runs), 1)
        self.assertEqual(self.runs[0][1], 'v0.14.2')

    def test_a_downloaded_installer_upgrades_without_the_network(self):
        runs, text = self.upgrade(target='0.14.1', latest=None, own='v0.14.2')
        self.assertEqual(len(runs), 1)
        self.assertEqual(self.runs[0][1], 'v0.14.2')
        self.assertIn('Could not list releases', text)
        # An installed copy cannot upgrade without it, and says why.
        runs, text = self.upgrade(latest=None)
        self.assertEqual(runs, [])
        self.assertIn('Could not list releases', text)


class Actions(Driven):
    def test_component_entries_run_exactly_their_own_action(self):
        target = FakeTarget('0.14.2')
        with patch.object(components, 'runtime_state', return_value='installed'):
            runs, _ = self.drive(
                ['2', '1', '1', '', '2', '', '0', '2', '1', '', '2', '', '0', '3']
                + [x for n in '12345' for x in (n, '')]
                + ['0', '0', '0'],
                target,
            )
        self.assertEqual(
            [' '.join([r[1], *r[len(target.base('x')) :]]) for r in runs],
            [
                'install-tianai',
                'remove-tianai',
                'authorize-update',
                'disable-update',
                'verify-proxy',
                'authorize-repair',
                'repair-ip',
                'revoke-web-repair',
                'revoke-repair',
            ],
        )
        # The runtime alone: no release is downloaded or installed for it.
        self.assertIsNone(self.runs[0][1])

    def test_docker_nginx_management_needs_root(self):
        runs, text = self.drive(['2', '3', '3', '', '0', '0', '0'], FakeTarget('0.14.2'), euid=1000)
        self.assertEqual(runs, [])
        self.assertIn('needs root', text)

    def test_mechanisms_are_described_as_they_are(self):
        answers = ['2', '2', '0', '3', '0', '0', '0']
        _, docker = self.drive(answers, FakeTarget('0.14.2'))
        self.assertIn('a single-use grant of the root host agent, valid for 24 hours', docker)
        self.assertNotIn('sudo', docker)
        _, source = self.drive(answers, FakeTarget('0.14.2', kind='source'))
        self.assertIn('through sudo, valid until revoked', source)
        self.assertNotIn('single-use', source)

    def test_nothing_to_manage_before_the_installation(self):
        runs, text = self.drive(['2', '', '0'], FakeTarget())
        self.assertEqual(runs, [])
        self.assertIn('choose 1 in the main menu first', text)

    def test_uninstall_modes(self):
        target = FakeTarget('0.14.2')
        # The confirmation word is asked by install.py, once.
        runs, text = self.drive(['5', '1', '', '0'], target)
        self.assertEqual(runs, [target.base('uninstall')])
        self.assertNotIn('Type', text)
        runs, _ = self.drive(['5', '2', '', '0'], target)
        self.assertEqual(runs, [[*target.base('uninstall'), '--purge']])
        # Kept data of an uninstalled deployment can still be removed.
        kept = FakeTarget(retained='0.14.2')
        runs, text = self.drive(['5', '1', '', '2', '', '0'], kept)
        self.assertEqual(runs, [[*kept.base('uninstall'), '--purge']])
        self.assertIn('can be removed with the complete uninstallation', text)

    def test_maintenance(self):
        target = FakeTarget('0.14.2')
        shown = []
        with patch.object(health, 'show', lambda ui, t: shown.append('health')), patch.object(
            tui, 'show_limits', lambda ui, t: shown.append('limits')
        ):
            runs, _ = self.drive(['3', '1', '', '2', '', '3', '', '0', '0'], target)
        self.assertEqual(shown, ['health', 'limits'])
        self.assertEqual(runs, [target.base('restart')])

    def test_log_modes(self):
        seen = []

        def show(ui, target, source, lines, follow):
            seen.append((source, lines, follow))

        answers = ['3', '4', '1', '1', '2', '3', '4', '120', '4', '0', '4', 'x', '5', '0']
        with patch.object(tui, 'show_log', show):
            _, text = self.drive([*answers, '5', '1', '0', '0', '0', '0'], FakeTarget('0.14.2'))
        self.assertEqual(
            seen,
            [
                ('installer', 50, False),
                ('installer', 200, False),
                ('installer', 500, False),
                ('installer', 120, False),
                ('installer', 50, True),
                ('repair', 50, False),
            ],
        )
        self.assertEqual(self.left, [])
        for mode in (
            '1. Last 50 Lines',
            '2. Last 200 Lines',
            '3. Last 500 Lines',
            '4. Custom Number of Lines',
            '5. Follow Logs (Ctrl+C to Return)',
        ):
            self.assertIn(mode, text)

    def test_missing_logs_are_named_in_the_chosen_language(self):
        for source, lang, words in (
            ('agent', 'en', 'no host agent or task service'),
            ('repair', 'zh', '还没有 Nginx 修复日志'),
            ('installer', 'zh', '还没有安装器操作日志'),
        ):
            term = Terminal([])
            with patch.object(logs, 'source', return_value=None):
                self.assertFalse(
                    tui.show_log(tui.UI(term, lang, False), FakeTarget('0.14.2'), source, 50, False)
                )
            self.assertIn(words, term.out.getvalue())


class Rollback(Driven):
    def rollback(self, answers, tags=('v0.14.3', 'v0.14.2', 'v0.14.1', 'v0.14.0', 'v0.13.0')):
        with patch.object(release, 'tags', return_value=list(tags)), patch.object(
            backups, 'retention', lambda t: 2
        ), patch.object(backups, 'restoring', lambda t: None):
            return self.drive(['4', '3', *answers], FakeTarget('0.14.2'))

    def test_only_signed_earlier_releases_that_verify_the_next_are_offered(self):
        runs, text = self.rollback(['v0.13.0', '9', '1', '', '0', '0'])
        self.assertEqual(runs, [[*FakeTarget('0.14.2').base('upgrade'), '--version', 'v0.14.1']])
        # Carried out by the installed release's installer.
        self.assertEqual(self.runs[0][1], 'v0.14.2')
        self.assertIn('1. v0.14.1\n2. v0.14.0\n0. Back', text)
        self.assertEqual(text.count('Only the listed releases can be chosen'), 2)
        self.assertNotIn('v0.9.0', text)
        self.assertNotIn('. v0.13.0', text)

    def test_nothing_earlier(self):
        runs, text = self.rollback(['', '0', '0'], ('v0.14.2',))
        self.assertEqual(runs, [])
        self.assertIn('no earlier release', text)


class Results(Driven):
    """run_installer judges by the installer's verified result, not its exit status."""

    def run_installer(self, script, target=None):
        root = Path(self.home.name) / 'release'
        root.mkdir(exist_ok=True)
        (root / 'install.sh').write_text(script)
        term = Terminal([])
        menu = tui.Menu(
            tui.UI(term, 'en', False), type('O', (), {'verbose': False, 'debug': False})()
        )
        menu.target = target
        ok = menu.run_installer(root, ['docker', 'upgrade'], 'Upgrade')
        log = sorted((tui.STATE / 'logs').glob('*.log'))[-1]
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list((tui.STATE / 'logs').glob('.*')), [])
        return ok, term.out.getvalue(), log.read_text()

    def result(self, status, code=0):
        data = json.dumps({'version': 1, 'status': status, 'entries': []})
        return f"echo working\nprintf '%s' '{data}' > \"$CAPTCHA_PLUS_RESULT\"\nexit {code}\n"

    def test_outcomes(self):
        self.assertTrue(self.run_installer(self.result('success'))[0])
        self.assertTrue(self.run_installer(self.result('partial'))[0])
        self.assertFalse(self.run_installer(self.result('cancelled', 1))[0])
        ok, text, _ = self.run_installer(self.result('failed', 1))
        self.assertFalse(ok)
        self.assertIn('See the operation log for details', text)
        # A failed result stands even when the exit status says otherwise.
        self.assertFalse(self.run_installer(self.result('failed', 0))[0])

    def test_an_earlier_installer_without_a_result_is_checked_on_the_deployment(self):
        class Seen(FakeTarget):
            answer = 'loaded'

            def answers(self):
                return self.answer

        target = Seen('0.14.1')
        self.assertTrue(self.run_installer('exit 0\n', target)[0])
        target.answer = 'not-loaded'
        ok, text, _ = self.run_installer('exit 0\n', target)
        self.assertFalse(ok)
        self.assertIn('could not be confirmed', text)
        target.answer = 'loaded'
        self.assertFalse(self.run_installer('exit 1\n', target)[0])

    def test_output_is_redacted_on_screen_and_in_the_log(self):
        ok, text, log = self.run_installer(
            'echo "SERVER_PASS=hunter2"\n' + self.result('success'), None
        )
        for shown in (text, log):
            self.assertNotIn('hunter2', shown)
            self.assertIn('SERVER_PASS=[redacted]', shown)

    def test_a_second_menu_cannot_run_an_operation_at_the_same_time(self):
        import fcntl

        tui.STATE.mkdir(parents=True)
        with open(tui.STATE / 'menu.lock', 'w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            menu = tui.Menu(tui.UI(Terminal([]), 'en', False), None)
            self.assertFalse(menu.run_installer(ROOT, ['docker', 'upgrade'], 'x'))


class StatusText(unittest.TestCase):
    def lines(self, lang='en', **changes):
        ui = tui.UI(Terminal([]), lang, False)
        return '\n'.join(status.lines(ui, menu_state.installed(**changes)))

    def test_every_state_is_told_apart(self):
        for changes, words in (
            ({'repair': 'expired'}, 'Nginx Web Repair Authorization: Expired'),
            ({'repair': 'consumed'}, 'Nginx Web Repair Authorization: Consumed'),
            ({'repair': 'unauthorized'}, 'Nginx Web Repair Authorization: Unauthorized'),
            ({'repair': 'unknown'}, 'Nginx Web Repair Authorization: Unknown'),
            ({'update': 'unauthorized'}, 'Online Update: Unauthorized'),
            ({'host_service': 'stopped'}, 'Online Update: Authorized, host service Stopped'),
            ({'real_ip': 'configured'}, 'Real Client IP: Configured, not verified'),
            ({'real_ip': 'not-configured'}, 'Real Client IP: Not configured'),
            ({'real_ip': 'failed'}, 'Real Client IP: Failed'),
            ({'tianai': 'not-installed'}, 'Tianai Runtime: Not installed'),
            ({'tianai': 'running'}, 'Tianai Runtime: Installed / Running'),
            ({'tianai': 'damaged'}, 'Tianai Runtime: Damaged'),
            ({'service': 'stopped', 'extension': 'stopped'}, 'Service       Stopped'),
            ({'extension': 'unreachable'}, 'Extension     Unknown'),
            ({'electerm': None}, 'Electerm Web: Unknown'),
            ({'domains': None}, 'Domains       unknown ('),
        ):
            self.assertIn(words, self.lines(**changes))

    def test_deployment_facts(self):
        text = self.lines('zh')
        for words in (
            '操作系统：',
            '部署方式    Docker Compose',
            '后端地址    127.0.0.1:15577',
            '容器：electerm-web',
            'Electerm Web：6.8.6',
        ):
            self.assertIn(words, text)


if __name__ == '__main__':
    unittest.main()
