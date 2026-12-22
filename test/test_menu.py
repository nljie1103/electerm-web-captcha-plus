"""The interactive menu, driven like a terminal; install.py runs are recorded, not executed."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import tui

TRANSCRIPTS = os.environ.get('CAPTCHA_PLUS_TRANSCRIPTS')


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
    kind = 'docker'
    path = Path('/www/server/panel/data/compose/example-project/docker-compose.yaml')
    unit = None
    service = 'electerm-web'

    def __init__(self, installed=None, components=None):
        self._installed = installed
        self._components = components or dict.fromkeys(tui.COMPONENTS, False)

    def installed(self):
        return self._installed

    def state(self):
        return 'running'

    def components(self):
        return dict(self._components)

    def base(self, action):
        return ['docker', action, '--compose-file', str(self.path), '--service', self.service]

    def compose_cmd(self):
        return ['docker', 'compose', '-f', str(self.path)]

    def deployment(self):
        return type('Deployment', (), {'registration': lambda self: 'extension'})()

    @property
    def destination(self):
        return Path('/nonexistent/extension')


class MenuFlows(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        for name, value in (('CONFIG', 'config'), ('STATE', 'state')):
            p = patch.object(tui, name, Path(self.home.name) / value)
            p.start()
            self.addCleanup(p.stop)

    def drive(self, answers, target, lang='en', color=False, name=None):
        term = Terminal(answers)
        ui = tui.UI(term, lang, color)
        menu = tui.Menu(ui, type('Options', (), {'verbose': False, 'debug': False})())
        runs = []
        with patch.object(tui.Menu, 'detect', lambda self: setattr(self, 'target', target) or True):
            with patch.object(
                tui.Menu, 'run', lambda self, args, title, *_: runs.append(args) or True
            ):
                with patch.object(tui.os, 'geteuid', return_value=0):
                    with contextlib.suppress(EOFError):
                        menu.main()
        text = term.out.getvalue()
        if TRANSCRIPTS and name:
            Path(TRANSCRIPTS).mkdir(parents=True, exist_ok=True)
            (Path(TRANSCRIPTS) / (name + '.txt')).write_text(text)
        return runs, text

    def test_fresh_install_selects_every_component(self):
        runs, text = self.drive(['1', '', '', '0'], FakeTarget(), name='fresh-install-en')
        self.assertIn('--tianai', runs[0])
        self.assertIn('--online-update', runs[0])
        self.assertEqual(runs[1][:2], ['docker', 'authorize-repair'])
        self.assertIn('Extension: not installed', text)
        self.assertNotIn('\033[', text)

    def test_toggles_and_existing_selection(self):
        installed = FakeTarget('0.9.0', {'tianai': True, 'online_update': False, 'nginx': True})
        runs, text = self.drive(
            ['1', '2', '1', '', '', '0'], installed, lang='zh', name='upgrade-toggle-zh'
        )
        # Tianai turned off, online update turned on; repair already present: one run only.
        self.assertEqual(len(runs), 1)
        self.assertNotIn('--tianai', runs[0])
        self.assertIn('--online-update', runs[0])
        self.assertEqual(runs[0][1], 'upgrade')
        self.assertIn('取消勾选不会移除', text)
        self.assertNotIn('Unchecking', text)

    def test_component_and_proxy_menus(self):
        target = FakeTarget('0.9.0')
        answers = [
            '2',
            '2',
            '2',
            '',
            '3',
            '1',
            '',
            '0',
            '3',
            '2',
            '',
            '3',
            '',
            '4',
            '',
            '5',
            '',
            '0',
            '0',
        ]
        runs, text = self.drive(answers, target, name='components-proxy-en')
        actions = [r[1] for r in runs]
        self.assertEqual(
            actions,
            [
                'disable-update',
                'authorize-repair',
                'authorize-repair',
                'repair-ip',
                'revoke-repair',
            ],
        )
        self.assertIn('Defense in depth', text)

    def test_uninstall_needs_the_typed_word(self):
        target = FakeTarget('0.9.0')
        runs, _ = self.drive(
            ['5', 'uninstall', '5', 'UNINSTALL', '', '0'], target, name='uninstall-en'
        )
        self.assertEqual([r[1] for r in runs], ['uninstall'])

    def test_colors_only_when_enabled(self):
        _, text = self.drive(['0'], FakeTarget(), color=True)
        self.assertIn('\033[1;36m', text)

    def test_language_is_saved(self):
        term = Terminal(['2'])
        ui = tui.UI(term, 'zh', False)
        self.assertEqual(tui.choose_language(ui), 'en')
        self.assertEqual(tui.choose_language(tui.UI(Terminal([]), 'zh', False)), 'en')


if __name__ == '__main__':
    unittest.main()
