"""Choosing the deployment: the real command and menu on a host with several.

One list with the same numbers everywhere, chosen from once by somebody at a
terminal, never guessed for anybody else (scripts/manager/inventory.py).
"""

import json
import re
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from fake_host import Host, load, store  # noqa: E402

ONE_TARGET = (
    ('doctor',),
    ('logs',),
    ('limits',),
    ('update', 'v0.16.1', '--yes'),
    ('repair', '--yes'),
    ('restart', '--yes'),
    ('recover-captcha', '--yes'),
    ('uninstall', '--yes'),
    ('--enable-captcha', 'altcha', '--yes'),
    ('--disable-captcha', 'hcaptcha', '--yes'),
    ('--disable-captcha', 'hcaptcha', '--temporary', '30', '--yes'),
    ('--restore-captcha', '--yes'),
)
MENU_EN = [
    'Upgrade CAPTCHA Plus',
    'Component Management',
    'Service Maintenance and Diagnostics',
    'Backup and Recovery',
    'Uninstallation',
    'Language Settings',
    'Exit',
]


def titles(text):
    """The numbered titles of `status`, `version` or `config`."""
    return re.findall(r'^(?:== |  )(\d+)\. (.+?)(?: ==|: v.*|: not installed)?$', text, re.M)


class Several(unittest.TestCase):
    """Two Compose projects, one of them with two services, and a source host."""

    def setUp(self):
        self.host = Host(self)
        self.one, self.settings = self.host.compose('one', ['web'], origin='same.example.com')
        self.two, _ = self.host.compose('two', ['web', 'other'], origin='same.example.com')
        self.source, self.source_settings = self.host.source(
            'src/electerm-web', 'electerm-web.service', origin='source.example.com'
        )
        self.host.record('docker', self.one, 'web')
        self.host.record('source', self.source, unit='electerm-web.service')
        self.host.calls()

    def names(self):
        return [
            ('1', f'Docker Compose {self.one} · web'),
            ('2', f'Docker Compose {self.two} · other'),
            ('3', f'Docker Compose {self.two} · web'),
            ('4', f'Source {self.source} · electerm-web.service'),
        ]

    def test_the_plan_knows_the_versions_the_header_knows(self):
        # The image of this container names no version (latest), as many do.
        _, status = self.host.run('status', '--deployment', str(self.one), '--lang', 'zh')
        self.assertIn('Electerm Web：6.8.6', status)
        args = ['docker', 'upgrade', '--compose-file', str(self.one), '--service', 'web']
        self.host.env['CAPTCHA_PLUS_LANG'] = 'zh'
        code, plan = self.host.run(*args, program='scripts/install.py')
        self.assertEqual(code, 1)
        self.assertIn('Electerm Web 版本：6.8.6\n', plan)
        self.assertNotIn('Electerm Web 版本：未知', plan)

    def test_every_command_shows_the_same_list_with_the_same_numbers(self):
        for args in (('status',), ('version',), ('config',), ('--captcha-status',)):
            code, text = self.host.run(*args, '--lang', 'en')
            self.assertEqual((code, titles(text)), (0, self.names()), text)
        # In no order of time: another record first, or a new one, moves nothing.
        file = next((self.host.root / 'home').rglob('installations.json'))
        data = json.loads(file.read_text())
        data['installations'].reverse()
        file.write_text(json.dumps(data))
        self.host.record('docker', self.two, 'web')
        self.assertEqual(titles(self.host.run('status', '--lang', 'en')[1]), self.names())
        # One of them alone keeps its number.
        code, text = self.host.run('status', '--deployment', '3', '--lang', 'en')
        self.assertEqual((code, titles(text)), (0, [self.names()[2]]))
        # The same container port behind different ports of the host.
        ports = re.findall(r'Backend +127\.0\.0\.1:(\d+)', self.host.run('status', '--lang', 'en')[1])  # fmt: skip
        self.assertEqual(len(set(ports)), 4)
        self.assertNotIn('5577', ports)

    def test_without_a_terminal_nothing_is_guessed(self):
        before = store(self.settings['web'])
        for args in ONE_TARGET:
            code, text = self.host.run(*args, '--lang', 'en')
            self.assertEqual(code, 1, text)
            self.assertIn('Several deployments: name one with --deployment', text, args)
        code, text = self.host.run('restart', '--yes', '--lang', 'zh')
        self.assertIn('有多个部署，请用 --deployment 指定其一', text)
        for wanted in ('0', '5', '/nowhere/compose.yaml'):
            for args in (('restart', '--yes'), ('--disable-captcha', 'hcaptcha', '--yes'), ('status',)):  # fmt: skip
                code, text = self.host.run(*args, '--deployment', wanted, '--lang', 'en')
                self.assertEqual(code, 1, text)
                self.assertIn('No such deployment: ' + wanted, text)
        # A path with two services is not one deployment.
        for args in (('restart', '--yes'), ('status',), ('--captcha-status',)):
            code, text = self.host.run(*args, '--deployment', str(self.two), '--lang', 'en')
            self.assertEqual(code, 1)
            self.assertIn('This path has several deployments; use a number instead (2, 3)', text)
        self.assertEqual(self.host.calls(), [])
        self.assertEqual(store(self.settings['web']), before)

    def test_a_path_under_another_name_is_the_same_deployment(self):
        link = self.host.root / 'link'
        link.symlink_to(self.one.parent)
        code, text = self.host.run('restart', '--deployment', str(link / 'compose.yaml'), '--yes')
        self.assertEqual((code, self.host.calls()), (0, ['start one-web-1']), text)
        code, text = self.host.run('restart', '--deployment', str(self.source), '--yes')
        self.assertEqual((code, self.host.calls()), (0, ['start electerm-web.service']), text)

    def test_somebody_at_a_terminal_chooses_once_by_number(self):
        code, text = self.host.terminal('restart', '--lang', 'en', answers=['7', '4', 'y'])
        self.assertEqual((code, self.host.calls()), (0, ['start electerm-web.service']), text)
        self.assertEqual(text.count('== Choose a deployment =='), 2, 'again after 7')
        self.assertIn('Not a valid choice', text)
        # Only what can be meant is offered, under the numbers of `status`.
        offered = re.findall(r'^(\d)\. ', text.split('Not a valid choice')[0], re.M)
        self.assertEqual(offered, ['1', '3', '4', '0'])
        # The same one from the question to the plan, and one confirmation.
        self.assertIn(f'Current deployment: Source {self.source} · electerm-web.service', text)
        self.assertEqual(text.count('Type y to continue'), 1)
        for line in ('Domains: source.example.com', 'Deployment: Source code', 'Backend: 127.0.0.1:', 'Affected service: electerm-web.service'):  # fmt: skip
            self.assertIn('  - ' + line, text)
        for answers in (['0'], ['1', 'n'], ['1']):
            code, text = self.host.terminal('restart', '--lang', 'zh', answers=answers)
            self.assertEqual((code, self.host.calls()), (1, []), text)
        self.assertIn('当前部署：Docker Compose', text)

    def test_one_choice_for_the_whole_menu(self):
        code, text = self.host.terminal(
            '--lang', 'en', answers=['3', '2', '0', '3', '4', '0', '0', '4', '0', '5', '0', '0']
        )
        self.assertEqual((code, self.host.left), (0, []), text)
        self.assertEqual(text.count('== Choose a deployment =='), 1)
        chooser, menu = text.split('== Electerm Web CAPTCHA Plus ==', 1)
        port = load(self.host.world)['compose'][str(self.two)]['services']['web']['ports'][0][1]
        for label, value in (('Domains', 'same.example.com'), ('Deployment', 'Docker Compose'), ('Backend', f'127.0.0.1:{port}'), ('Service', 'Running'), ('Extension', 'Loaded')):  # fmt: skip
            self.assertRegex(chooser, rf'(?m)^(?:3\. |   ){label} +{re.escape(value)}')
            self.assertRegex(menu, rf'(?m)^{label} +{re.escape(value)}')
        # Every submenu says which deployment it is about.
        line = (
            f'Current deployment: same.example.com · Docker Compose · 127.0.0.1:{port} · two-web-1'
        )
        for title in ('Component Management', 'Service Maintenance and Diagnostics', 'View Logs', 'Backup and Recovery', 'Uninstallation'):  # fmt: skip
            self.assertIn(f'== {title} ==\n{line}\n', menu)
        # The menu itself is the known one; the parameters are not advertised.
        entries = re.findall(r'^\d\. (.+)$', menu.split('Select: ')[0], re.M)
        self.assertEqual([MENU_EN[0], *entries[1:]], MENU_EN)
        for word in ('--captcha', '--enable', '--disable', '--temporary', '--restore'):
            self.assertNotIn(word, text)

    def test_a_chosen_deployment_that_changes_or_vanishes_is_never_replaced(self):
        def recreate(left):
            if left == 1:
                with self.host.changed() as world:
                    world['compose'][str(self.one)]['services']['web']['id'] = 'ffffffff'

        code, text = self.host.terminal('restart', '--lang', 'en', answers=['1', 'y'], before=recreate)  # fmt: skip
        self.assertEqual(self.host.calls(), [], text)
        self.assertNotEqual(code, 0)
        self.assertIn('This deployment changed after the plan was shown', text)

        def remove(left):
            if left == 1:
                shutil.rmtree(self.one.parent)

        code, text = self.host.terminal('--lang', 'zh', answers=['1', '6', '0'], before=remove)
        self.assertIn('当前部署已不存在：' + str(self.one), text)
        self.assertEqual(text.count('== 选择部署 =='), 1)
        self.assertNotIn(str(self.two), text.split('当前部署已不存在')[1])
        # The record that is left is told and takes no number.
        code, text = self.host.run('status', '--lang', 'en')
        self.assertIn('A recorded deployment no longer exists: Docker Compose: ' + str(self.one), text)  # fmt: skip
        self.assertEqual([n for n, _ in titles(text)], ['1', '2', '3'])


class Empty(unittest.TestCase):
    """A name that is empty, with the working directory inside a deployment: the
    current directory is no choice unless somebody writes "."."""

    READ = (('status',), ('--captcha-status',), ('version',), ('doctor',), ('logs',), ('limits',))
    CHANGES = (
        ('restart', '--yes'),
        ('recover-captcha', '--yes'),
        ('--enable-captcha', 'altcha', '--yes'),
        ('--disable-captcha', 'hcaptcha', '--yes'),
        ('--disable-captcha', 'hcaptcha', '--temporary', '30', '--yes'),
        ('--restore-captcha', '--yes'),
        ('uninstall', '--yes'),
        ('uninstall',),
    )
    WAYS = (['--deployment', ''], ['--deployment='], ['--deployment', '  '], ['--deployment=\t'])

    def setUp(self):
        self.host = Host(self)
        self.a, self.store_a = self.host.source('a/electerm-web', 'a.service')
        self.host.record('source', self.a, unit='a.service')
        self.host.calls()

    def second(self):
        self.b, self.store_b = self.host.source('b dir/electerm-web', 'b.service')
        self.host.record('source', self.b, unit='b.service')
        self.host.calls()

    def test_an_empty_name_is_refused_before_anything_is_looked_at(self):
        before = store(self.store_a)
        for several in (False, True):
            if several:
                self.second()
            for i, args in enumerate((*self.READ, *self.CHANGES, ())):
                way = self.WAYS[(i + several) % len(self.WAYS)]
                code, text = self.host.run(*args, *way, '--lang', 'en', cwd=self.a)
                self.assertEqual(code, 1, (args, way, text))
                self.assertIn('--deployment is empty', text)
                self.assertNotIn(str(self.a), text)
            _, text = self.host.run('restart', '--yes', '--deployment=', '--lang', 'zh', cwd=self.a)
            self.assertIn('--deployment 的值为空', text)
        code, text = self.host.terminal('uninstall', '--deployment', '', '--lang', 'en', cwd=self.b)
        self.assertEqual(code, 1, text)
        self.assertNotIn('Execution plan', text)
        self.assertEqual(self.host.calls(), [])
        self.assertEqual(store(self.store_a), before)

    def test_left_out_and_the_current_directory_on_purpose_still_work(self):
        code, text = self.host.run('restart', '--yes', '--lang', 'en')
        self.assertEqual((code, self.host.calls()), (0, ['start a.service']), text)
        self.second()
        for wanted, cwd, unit in (
            ('.', self.b, 'b.service'),
            ('.', self.a, 'a.service'),
            ('../electerm-web', self.b, 'b.service'),
            (str(self.b), self.a, 'b.service'),
            ('2', self.a, 'b.service'),
        ):
            code, text = self.host.run('restart', '--yes', '--deployment', wanted, cwd=cwd)
            self.assertEqual((code, self.host.calls()), (0, ['start ' + unit]), text)
        code, text = self.host.run('restart', '--yes', '--deployment', '.', '--lang', 'en')
        self.assertEqual(code, 1)
        self.assertIn('No such deployment: .', text)
        # The same one for both uninstallations, up to the refused confirmation.
        for args in (('uninstall',), ('--restore-captcha',)):
            code, text = self.host.terminal(
                *args, '--deployment', '.', '--lang', 'en', cwd=self.b, answers=['n']
            )
            self.assertIn(str(self.b), text)
            self.assertNotIn(str(self.a) + '\n', text)

    def test_an_empty_path_typed_by_hand_goes_back_to_the_list(self):
        self.second()
        code, text = self.host.terminal(
            '--lang', 'en', cwd=self.b, answers=['m', '', 'm', '   ', 'm', str(self.b), '0']
        )
        self.assertEqual(text.count('No path was entered; no deployment is chosen'), 2, text)
        self.assertEqual(text.count('Several deployments found; choose one:'), 3)
        # A path with a space in it, and "." from there.
        self.assertRegex(text, r'Path: ' + re.escape(str(self.b)))
        self.assertEqual(self.host.left, [])
        _, text = self.host.terminal('--lang', 'en', cwd=self.b, answers=['m', '.', '0'])
        self.assertRegex(text, r'Path: ' + re.escape(str(self.b)))

    def test_the_installer_takes_no_empty_value_for_an_option_left_out(self):
        self.second()
        for option in ('--host', '--systemd', '--domain', '--version', '--extension-dir'):
            for value in ('', ' '):
                code, text = self.host.run(
                    'source', 'uninstall', option, value, '--yes', program='scripts/install.py', cwd=self.b
                )  # fmt: skip
                self.assertEqual(code, 2, text)
                self.assertRegex(text, 'argument ' + option + ': .*(值为空|is empty)')
        for option in ('--compose-file', '--container', '--service', '--project-name'):
            code, text = self.host.run('docker', 'uninstall', option + '=', program='scripts/install.py')  # fmt: skip
            self.assertEqual(code, 2, text)
        # Nor does the command take an empty name of a provider or a release.
        for args, words in (
            (('recover-captcha', ''), 'Unknown CAPTCHA provider'),
            (('--disable-captcha', ''), 'Unknown CAPTCHA provider'),
            (('update', ''), 'Use an exact release tag'),
            (('logs', ''), 'Log source'),
            (('',), 'Unknown command'),
        ):
            code, text = self.host.run(*args, '--yes', '--deployment', '1', '--lang', 'en')
            self.assertEqual(code, 2, text)
            self.assertIn(words, text)
        self.assertEqual(self.host.calls(), [])


class SharedPort(unittest.TestCase):
    """Two source deployments with the same port on 127.0.0.1 and 127.0.0.2."""

    def test_every_view_shows_each_with_its_own_address(self):
        host = Host(self)
        a, _ = host.source('a/electerm-web', 'a.service', origin='a.example.com')
        port = host.servers['a.service'].server_address[1]
        b, _ = host.source('b/electerm-web', 'b.service', origin='b.example.com', address='127.0.0.2', port=port)  # fmt: skip
        for path, unit in ((b, 'b.service'), (a, 'a.service')):
            host.record('source', path, unit=unit)
        own = {'a': f'127.0.0.1:{port}', 'b': f'127.0.0.2:{port}'}

        def parts(text, *starts):
            """The text of each deployment, by the path in it."""
            return {n: next(x for x in re.split('|'.join(starts), text) if f'/{n}/electerm-web' in x) for n in own}  # fmt: skip

        def check(name, text):
            self.assertIn(own[name], text)
            self.assertIn(name + '.example.com', text)
            other = 'b' if name == 'a' else 'a'
            self.assertNotIn(own[other], text)
            self.assertNotIn(other + '.example.com', text)

        for name, text in parts(host.run('status', '--lang', 'en')[1], r'\n== ').items():
            check(name, text)
        for number, name in (('1', 'a'), ('2', 'b')):
            _, text = host.terminal('--lang', 'en', answers=[number, '3', '0', '5', '1', 'n', '', '0', '0'])  # fmt: skip
            listed, _, menu = text.partition('Terminal Management Center')
            for other, part in parts(listed, r'\n\d\. Domains').items():
                check(other, 'Domains' + part)
            header, _, rest = menu.partition('Component Management')
            check(name, header)
            self.assertRegex(rest, r'Current deployment: ' + name + r'\.example\.com · Source code · ' + re.escape(own[name]))  # fmt: skip
            plan = rest.split('Execution plan')[1]
            check(name, plan)
            self.assertIn('Affected service: ' + name + '.service', plan)
        # b's listener goes away; systemd still calls it running.
        host.servers['b.service'].shutdown()
        host.servers['b.service'].server_close()
        shown = parts(host.run('status', '--lang', 'en')[1], r'\n== ')
        check('a', shown['a'])
        check('b', shown['b'])
        self.assertIn('(configured; nothing listens there now)', shown['b'])
        self.assertRegex(shown['b'], r'Extension +Unknown, the service does not answer')
        self.assertRegex(shown['a'], r'Extension +Loaded')


class FewOrNone(unittest.TestCase):
    def setUp(self):
        self.host = Host(self)

    def test_none(self):
        for args in (*ONE_TARGET, ('status',), ('--captcha-status',)):
            code, text = self.host.run(*args, '--lang', 'en')
            self.assertEqual(code, 1, args)
            self.assertIn('No deployment found.', text)
        # The menu still offers what it always did, and starts nothing.
        code, text = self.host.terminal('--lang', 'zh', answers=['m', '/nowhere', '0'])
        self.assertEqual(code, 0)
        self.assertIn('未检测到部署。', text)
        for entry in ('m. 手动输入路径', 'n. 全新 Docker 部署', '0. 退出'):
            self.assertIn(entry, text)
        self.assertIn('路径不存在：/nowhere', text)
        self.assertEqual(self.host.calls(), [])

    def test_the_only_one_needs_no_choice(self):
        path, _ = self.host.compose('one', ['web'])
        self.host.calls()
        code, text = self.host.run('restart', '--yes', '--lang', 'en')
        self.assertEqual((code, self.host.calls()), (0, ['start one-web-1']), text)
        self.assertNotIn('Choose a deployment', text)
        code, text = self.host.terminal('--lang', 'en', answers=['0'])
        self.assertEqual(code, 0)
        self.assertNotIn('Choose a deployment', text)

    def test_the_only_installation_is_what_a_management_command_means(self):
        self.host.compose('plain', ['web'], installed=False)
        self.host.compose('real', ['web'])
        self.host.calls()
        code, text = self.host.run('restart', '--yes', '--lang', 'en')
        self.assertEqual((code, self.host.calls()), (0, ['start real-web-1']), text)
        self.assertIn('Current deployment: Docker Compose', text)
        # Nor are the files that a standard uninstall keeps an installation;
        # one that is recorded is, whatever is left of it.
        path, _ = self.host.compose('removed', ['web'], installed=False)
        self.host.extension(path.parent / '.captcha-plus-web' / 'extension')
        self.host.calls()
        code, text = self.host.run('restart', '--yes', '--lang', 'en')
        self.assertEqual((code, self.host.calls()), (0, ['start real-web-1']), text)
        self.host.record('docker', path, service='web')
        code, text = self.host.run('restart', '--yes', '--lang', 'en')
        self.assertEqual((code, self.host.calls()), (1, []), text)
        self.assertIn('name one with --deployment', text)
        # Naming the other one is refused for what it is.
        code, text = self.host.run('--disable-captcha', 'hcaptcha', '--deployment', '1', '--yes', '--lang', 'en')  # fmt: skip
        self.assertEqual((code, self.host.calls()), (1, []))
        self.assertIn('CAPTCHA Plus is not installed in this deployment', text)

    def test_two_services_of_a_file_typed_by_hand(self):
        path, _ = self.host.compose('two', ['web', 'other'])
        self.host.compose('one', ['web'])
        code, text = self.host.terminal(
            '--lang', 'en', answers=['m', str(path), '0', 'm', str(path), '1', '0']
        )
        self.assertEqual((code, self.host.left), (0, []), text)
        self.assertIn('This path has several deployments; choose one:', text)
        self.assertRegex(text.split('== Electerm Web CAPTCHA Plus ==')[1], r'service other')


if __name__ == '__main__':
    unittest.main()
