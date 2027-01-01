"""Nginx as an ordinary user sees it, and the sites the repair does not handle."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import proxy_config  # noqa: E402
from manager import common, messages, nginx_sites  # noqa: E402
from proxy_repair import near_misses, nginx_route  # noqa: E402

NAMES = ('zh', 'en')


def dump(*sites):
    files = {'/etc/nginx/nginx.conf': 'http { include /etc/nginx/sites-enabled/*; }\n'}
    for index, text in enumerate(sites):
        files[f'/etc/nginx/sites-enabled/site{index}'] = text
    return files


def site(names, location='/', listen='443 ssl', target='http://127.0.0.1:5577'):
    return (
        f'server {{\n  listen {listen};\n  server_name {names};\n'
        f'  location {location} {{\n    proxy_pass {target};\n    proxy_set_header Host $host;\n  }}\n}}\n'
    )


def at_5577(host, port):
    return (host, port) in (('127.0.0.1', 5577), ('localhost', 5577))


# What an administrator can meet, and the reason he must be given.
CASES = {
    'http-only': site('a.example', listen='80'),
    'regex-name': site(r'~^(?<sub>.+)\.a\.example$'),
    'subpath': site('a.example', location='/electerm/'),
    'regex-location': site('a.example', location=r'~ ^/'),
    'target-path': site('a.example', target='http://127.0.0.1:5577/web'),
}


class Misses(unittest.TestCase):
    def detect(self, files, env=None, domain=None):
        with patch.object(
            nginx_route, 'running_nginx', return_value=(Path('/usr/sbin/nginx'), [])
        ), patch.object(nginx_route, 'loaded_files', return_value=files), patch.object(
            proxy_config, 'root_owned'
        ), patch.object(Path, 'lstat', return_value=SimpleNamespace(st_uid=0)):
            return nginx_route.detect_sites(env or {}, 5577, domain)

    def test_each_unsupported_kind_has_its_own_reason_and_way_out(self):
        seen = set()
        for kind, text in CASES.items():
            files = dump(text)
            with self.subTest(kind=kind):
                (miss,) = near_misses.find(files, 5577)
                self.assertEqual(miss['kind'], kind)
                self.assertRegex(miss['place'], r'^/etc/nginx/sites-enabled/site0:\d+$')
                for lang, foreign in (('en', '站点'), ('zh', 'this site')):
                    with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': lang}):
                        with self.assertRaises(common.InstallError) as raised:
                            self.detect(files)
                        shown = messages.explain(raised.exception)
                    self.assertEqual(raised.exception.code, 'nginx-route-missing')
                    for part in (*near_misses.KINDS[kind][0], *near_misses.KINDS[kind][1]):
                        self.assertEqual(part in shown, not (part.isascii() ^ (lang == 'en')))
                    self.assertNotIn(foreign, shown)
                    self.assertNotIn('no HTTPS Nginx site', shown)
                    seen.add(shown)
        self.assertEqual(len(seen), len(CASES) * 2, 'no two cases share a text')
        # Nothing at all in front of it is something else.
        with self.assertRaisesRegex(common.InstallError, 'no HTTPS Nginx site proxies'):
            self.detect(dump(site('a.example', target='http://127.0.0.1:6000')))

    def test_a_name_that_was_asked_for_gets_the_reason_of_its_site(self):
        for kind in ('http-only', 'subpath', 'regex-location', 'target-path'):
            for env, domain in (({}, 'a.example'), ({'PUBLIC_ORIGIN': 'https://a.example'}, None)):
                with self.subTest(kind=kind, domain=domain), patch.dict(
                    'os.environ', {'CAPTCHA_PLUS_LANG': 'en'}
                ), self.assertRaises(common.InstallError) as raised:
                    self.detect(
                        dump(CASES[kind], site('b.example', target='http://127.0.0.1:1')),
                        env,
                        domain,
                    )
                self.assertIn(near_misses.KINDS[kind][0][1], str(raised.exception))

    def test_beside_a_good_site_they_are_named_and_left_alone(self):
        with patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'en'}):
            found = self.detect(
                dump(site('good.example'), site('good.example', listen='80'), CASES['subpath'])
            )
        self.assertEqual([s['domain'] for s in found['sites']], ['good.example'])
        ((name, reason),) = found['skipped']
        self.assertEqual(name, 'a.example')
        self.assertIn('only a subpath', reason)

    def test_upstreams_and_nested_locations_count(self):
        upstream = 'upstream app { server 127.0.0.1:5577; keepalive 8; }\n'
        files = dump(upstream + site('a.example', listen='80', target='http://app'))
        self.assertEqual([m['kind'] for m in near_misses.find(files, 5577)], ['http-only'])
        nested = (
            site('a.example')
            .replace('location / {', 'location /x/ {')
            .replace(
                'proxy_pass http://127.0.0.1:5577;', 'if ($a) { proxy_pass http://127.0.0.1:5577; }'
            )
        )
        self.assertEqual([m['kind'] for m in near_misses.find(dump(nested), 5577)], ['subpath'])


class View(unittest.TestCase):
    """What an ordinary user is told, with nothing asked and nothing changed."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def executable(self, path, body='echo "nginx version: nginx/1.26.3" >&2'):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)
        return str(path)

    def presence(self, places, path='', masters=(), unit=False):
        with patch.object(nginx_sites, 'PLACES', places), patch.object(
            nginx_sites, 'masters', lambda: list(masters)
        ), patch.object(nginx_sites, 'unit_known', lambda: unit), patch.dict(
            'os.environ', {'PATH': path}
        ):
            return nginx_sites.presence()

    def test_found_without_sbin_in_the_path_in_system_and_panel_places(self):
        for place in ('usr/sbin/nginx', 'www/server/nginx/sbin/nginx'):
            binary = self.executable(place)
            found = self.presence((binary,), path='/nonexistent', masters=[7])
            self.assertEqual(
                found, {'state': 'running', 'binary': binary, 'version': 'nginx/1.26.3'}
            )
            self.assertEqual(self.presence((binary,))['state'], 'stopped')
        self.assertIn('/usr/sbin/nginx', nginx_sites.PLACES)
        self.assertIn('/www/server/nginx/sbin/nginx', nginx_sites.PLACES)

    def test_absent_inaccessible_and_running_without_a_binary_are_different(self):
        none = (str(self.root / 'nowhere/nginx'),)
        self.assertEqual(self.presence(none)['state'], 'absent')
        self.assertEqual(self.presence(none, unit=True)['state'], 'inaccessible')
        self.assertEqual(
            self.presence(none, masters=[7]), {'state': 'running', 'binary': None, 'version': None}
        )
        binary = Path(self.executable('closed/nginx'))
        with patch.object(nginx_sites.os, 'access', return_value=False):
            self.assertEqual(self.presence((str(binary),))['state'], 'inaccessible')
        real = Path.is_file

        def closed(path):
            if path == binary:
                raise PermissionError(13, 'closed')
            return real(path)

        with patch.object(Path, 'is_file', closed):
            self.assertEqual(self.presence((str(binary),))['state'], 'inaccessible')

    def test_the_configuration_is_read_without_ever_prompting_for_a_password(self):
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 1, '', 'sudo: a password is required')

        # Under nginx.service, and an Nginx somebody else started (a panel, a
        # container, by hand), whose links in /proc only root can read.
        master = {'title': proxy_config.MASTER_TITLE + b'nginx', 'root': True, 'ppid': 1}
        with patch.object(nginx_sites.os, 'geteuid', lambda: 1000), patch.object(
            nginx_sites.subprocess, 'run', run
        ), patch.object(nginx_sites, 'binary', lambda: (None, False)):
            with patch.object(nginx_route, 'nginx_master', lambda ask: (os.getpid(), 'unit')):
                self.assertIsNone(nginx_sites.sites(at_5577))
            under = len(calls)
            with patch.object(proxy_config, 'process', lambda pid, proc=None: master):
                self.assertIsNone(nginx_sites.sites(at_5577))
        asked = [args[:3] for args in calls if args[0] == 'sudo']
        self.assertTrue(under and any('ns/mnt' in args[-1] for args in calls[under:]))
        self.assertEqual({tuple(args) for args in asked}, {('sudo', '-n', '--')})

    def test_a_readable_configuration_needs_no_sudo(self):
        conf = self.root / 'etc/nginx'
        (conf / 'sites').mkdir(parents=True)
        (conf / 'nginx.conf').write_text('http { include sites/*; }\n')
        (conf / 'sites/a').write_text(site('a.example') + site('b.example'))
        (conf / 'sites/b').write_text(CASES['http-only'].replace('a.example', 'c.example'))
        # Whatever the umask of whoever runs this.
        for path in (self.root, *self.root.rglob('*')):
            path.chmod(0o755 if path.is_dir() else 0o644)
        binary = self.executable(
            'usr/sbin/nginx',
            f'echo "configure arguments: --prefix={self.root} --conf-path={conf}/nginx.conf" >&2',
        )
        title = proxy_config.MASTER_TITLE + binary.encode()

        def refused():
            raise common.InstallError('no sudo')

        with patch.object(nginx_sites, '_dump', refused), patch.object(
            nginx_sites, 'binary', lambda: (binary, False)
        ), patch.object(nginx_sites, 'masters', lambda: [7]), patch.object(
            proxy_config, 'process', lambda pid, proc=None: {'title': title, 'root': True}
        ), patch.object(proxy_config, 'trusted_path'), patch.object(
            proxy_config, 'trusted_directory'
        ), patch.object(proxy_config, 'TRUSTED_UID', os.getuid()):
            found = nginx_sites.sites(at_5577)
            self.assertEqual(found['names'], ['a.example', 'b.example'])
            self.assertEqual([m['names'] for m in found['others']], [['c.example']])
            # A file of the tree this user may not read: unknown, not less.
            real = proxy_config.read_trusted

            def denied(name):
                if name.endswith('/b'):
                    raise proxy_config.ConfigError('Nginx file unavailable')
                return real(name)

            with patch.object(proxy_config, 'read_trusted', denied):
                self.assertIsNone(nginx_sites.sites(at_5577))

    def test_the_deployments_own_files_name_its_domains(self):
        host, settings = self.root / 'web', self.root / 'data/captcha-plus'
        host.mkdir()
        settings.mkdir(parents=True, mode=0o700)
        target = SimpleNamespace(kind='source', path=host, settings_dir=lambda: settings)
        self.assertEqual(nginx_sites.recorded(target), [])
        (host / '.env').write_text('PORT=5577\n')
        self.assertEqual(nginx_sites.recorded(target), [])
        plan = settings / 'proxy-repair.json'
        names = ['a.example', 'b.example']
        plan.write_text(
            json.dumps({'domain': names[0], 'domains': names, 'port': 5577, 'token': 'a' * 64})
        )
        plan.chmod(0o600)
        self.assertEqual(nginx_sites.recorded(target), names)
        (host / '.env').write_text('PUBLIC_ORIGIN=https://c.example\n')
        self.assertEqual(nginx_sites.recorded(target), ['c.example', *names])
        plan.chmod(0o644)
        self.assertEqual(nginx_sites.recorded(target), ['c.example'])


if __name__ == '__main__':
    unittest.main()
