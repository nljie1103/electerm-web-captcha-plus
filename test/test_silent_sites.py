"""Sites that give no usable answer, asked for real: a server on loopback refuses
the connection, breaks TLS, stays silent or answers 429 or 500 to 599, and the
check, the record, the menu, the permission's result and what the console is
told are read afterwards, for a source host and for a Docker deployment.

Made up are only the sites Nginx has and the root helper. A missing answer is
neither a failure nor a reason to repair; a site that answers without the
private proof is both, whatever its neighbours do.

The proof takes two visitors. A site can also be given as a pair, what the
first and what the second of them gets.
"""

import contextlib
import importlib.util
import io
import json
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import docker_agent  # noqa: E402
import tui  # noqa: E402
from manager import (
    backups,
    consent,
    docker_host,
    health,
    nginx_sites,
    overview,
    report,
    results,
    status,
)  # noqa: E402
from proxy_repair import diagnosis, nginx_route, root_helper, verification  # noqa: E402

TRUST = {
    'PLUS_LOGIN_IP_SOURCE': 'trusted-proxy',
    'PLUS_TRUSTED_PROXY_IPS': '127.0.0.1',
    'PLUS_TRUSTED_PROXY_TOKEN': 'a' * 64,
}
# How a site behaves: the reason that has to be named, in the menu and for the console.
SILENT = {
    'connect': ('在本机无法通过 HTTPS 连接到它', 'proof-connect-failed'),
    'tls': ('无法与它建立 TLS 连接', 'proof-tls-failed'),
    'timeout': ('它没有在规定时间内应答', 'proof-timeout'),
    '429': ('Nginx 返回 HTTP 429', 'http-429'),
    '500': ('Nginx 返回 HTTP 500', 'http-500'),
    '502': ('Nginx 返回 HTTP 502', 'http-502'),
    '503': ('Nginx 返回 HTTP 503', 'http-503'),
    '504': ('Nginx 返回 HTTP 504', 'http-504'),
    '599': ('Nginx 返回 HTTP 599', 'http-599'),
}
NO_REPAIR = '这不代表需要重新修复'
ALIKE = '真实访客 IP 验证未通过，未能确认两个来源可以被正确区分'
REPAIR = '下一步请到安全控制台 → 访问防护 → 立即修复。'


def clock(moment):
    return patch.object(verification.time, 'time', lambda: moment)


def load_agent():
    spec = importlib.util.spec_from_file_location('ua', ROOT / 'scripts' / 'update-agent.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Sites:
    """One port for every way to behave, opened when first asked for."""

    def __init__(self):
        self.folder = Path(tempfile.mkdtemp())
        self.ports, self.closing = {}, []
        subprocess.run(
            ['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
             '-days', '2', '-subj', '/CN=fixture',
             '-addext', 'subjectAltName=' + ','.join(f'DNS:{name}.example' for name in ('a', 'b', 'c', 'old')),
             '-keyout', self.folder / 'key', '-out', self.folder / 'certificate'],
            check=True, capture_output=True,
        )  # fmt: skip

    def close(self):
        for end in self.closing:
            end()
        shutil.rmtree(self.folder)

    def target(self, kind, visitor=0):
        kind = kind[visitor] if isinstance(kind, tuple) else kind
        if kind not in self.ports:
            self.ports[kind] = self.open(kind)
        return {'address': '127.0.0.1', 'port': self.ports[kind], 'proxy_protocol': False}

    def open(self, kind):
        if kind == 'connect':
            with socket.socket() as unused:
                unused.bind(('127.0.0.1', 0))
                return unused.getsockname()[1]
        if kind in ('tls', 'timeout'):
            return self.raw(kind)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                # As the console answers through a repaired site: 204 for the
                # one visitor the proof names, and nobody else.
                proved = 204 if self.client_address[0] == '127.0.0.2' else 404
                self.send_response(proved if kind == 'proof' else int(kind))
                self.send_header('Content-Length', '0')
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.folder / 'certificate', self.folder / 'key')
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.closing.append(lambda: (server.shutdown(), server.server_close()))
        return server.server_address[1]

    def raw(self, kind):
        server, held = socket.create_server(('127.0.0.1', 0)), []

        def accept():
            with contextlib.suppress(OSError):
                while True:
                    connection, _ = server.accept()
                    held.append(connection)
                    if kind == 'tls':
                        connection.recv(9)
                        connection.sendall(b'this is not TLS\r\n')
                        connection.close()

        threading.Thread(target=accept, daemon=True).start()
        self.closing.append(lambda: (server.close(), [c.close() for c in held]))
        return server.getsockname()[1]


class Deployment:
    """What is in front of one deployment, and what each view says of it.
    trusted: this host trusts the sites' certificate; if not, every request is
    made a second time without that, as with a CDN's origin certificate."""

    def __init__(self, sites, folder, kind='source', trusted=True):
        self.sites, self.folder, self.kind, self.trusted = sites, folder, kind, trusted
        self.trust = TRUST
        self.names = {}
        self.target = SimpleNamespace(kind=kind, answers=lambda: 'loaded', home=folder)
        self.asked, self.agent = [], load_agent()

    def now(self, **names):
        """a='502': the site of a.example behaves that way from here on;
        a=('proof', '502'): only for the second visitor of the proof."""
        self.names = {f'{name}.example': kind for name, kind in names.items()}
        return self

    @contextlib.contextmanager
    def world(self):
        helper = self.folder / 'helper-dir' / 'helper'
        helper.parent.mkdir(exist_ok=True)
        found = [
            {'domain': d, 'configs': [Path('/etc/nginx/x.conf')], 'real_ip': None, 'ignored': [], 'target': self.sites.target(kind)}
            for d, kind in self.names.items()
        ]  # fmt: skip
        real = nginx_route.request
        changed = AssertionError('something was changed')

        def request(domain, target, *args, source='127.0.0.2', **more):
            # A name without a site gets the default server, which knows no proof.
            second = source != '127.0.0.2'
            kind = self.names.get(domain, '404')
            where = self.sites.target(kind, int(second))
            self.asked.append((domain, 2 if second else 1))
            # One that stays silent never answers: no use in waiting long for
            # it. The others get more time than they need, on a busy machine too.
            silent = (kind[second] if isinstance(kind, tuple) else kind) == 'timeout'
            return real(
                domain, where, *args, **{**more, 'source': source, 'seconds': 0.3 if silent else 10}
            )

        with contextlib.ExitStack() as stack:
            for obj, name, value in (
                (diagnosis, 'nginx_identity', lambda: ('Nginx', Path('/usr/sbin/nginx'), [], 'unit', 1)),
                (nginx_route, 'loaded_files', lambda *a: {'/etc/nginx/nginx.conf': ''}),
                (nginx_route, 'detect_sites', lambda *a, **k: {'sites': found, 'skipped': [], 'refusals': {}}),
                (nginx_route, 'survey_domains', lambda domains, helper, admin=False: {
                    d: {'target': self.sites.target(self.names[d]), 'refused': None, 'before': None} for d in domains
                }),
                (nginx_route, 'request', request),
                (diagnosis, 'helper_of', lambda target: helper),
                (diagnosis, 'record_dir', lambda target: self.folder),
                (diagnosis, 'trust_of', lambda target: self.trust),
                (diagnosis, 'live', lambda target: ({}, 5577)),
                (root_helper, 'helper_condition', lambda helper: 'current'),
                (backups, 'proxy_trust', lambda target: self.trust),
                (overview, 'names_in_front', lambda target, read=None: sorted(self.names)),
                (docker_host, 'agent_dir', lambda home: self.folder),
                (docker_host, 'trust_file', lambda home: self.folder / 'trust'),
                (docker_host, 'read_host_file', lambda path: 'trust'),
                (docker_host, 'parse_trust', lambda text: self.trust),
            ):  # fmt: skip
                stack.enter_context(patch.object(obj, name, value))
            stack.enter_context(patch.object(root_helper, 'helper_call', side_effect=changed))
            known = {'CURL_CA_BUNDLE': str(self.sites.folder / 'certificate')}
            stack.enter_context(
                patch.dict(
                    'os.environ', {'CAPTCHA_PLUS_LANG': 'zh', **(known if self.trusted else {})}
                )
            )
            yield

    def check(self, wait=0):
        """Detect and Verify: {domain: (level, text)}. wait: how long a missing
        answer is asked for again."""
        with self.world(), patch.object(nginx_route, 'RELOAD_SECONDS', wait):
            rows, _ = diagnosis.run(self.target, ('info', '-'))
        found = {}
        for _, level, text in rows:
            for domain in self.names:
                if (
                    text.startswith(domain + ': ')
                    and 'real-IP' not in text
                    and '真实 IP' not in text
                ):
                    found[domain] = (level, text)
        return found

    def shown(self):
        """(state code, the menu's line, its warnings, the grant's result)."""
        with self.world():
            state = status.real_ip(self.target)
            for module in (report, consent):
                module.reset()
            results.after_grant(self.target)
            granted = report.render()
        ui = tui.UI(io.StringIO(), 'zh', False)
        values = {'version': 'x', 'extension': 'loaded', **state}
        return state['real_ip'], status.real_ip_text(ui, state), status.warnings(ui, values), granted  # fmt: skip

    def doctor(self):
        """[(level, text)] of the health check about the real client address."""
        with self.world(), patch.object(nginx_sites, 'presence', lambda: {'state': 'absent', 'binary': None}):  # fmt: skip
            check = health.Check.__new__(health.Check)
            check.ui, check.target = tui.UI(io.StringIO(), 'zh', False), self.target
            check.rows, check.info, check.env, check.summary = [], None, self.trust, {'whitelist': ['192.0.2.1']}  # fmt: skip
            check.state = {'backend': {'bindings': []}, **status.real_ip(self.target)}
            check.network()
        rows = [row[-2:] for row in check.rows]
        return rows[next(i for i, (_, text) in enumerate(rows) if '真实访客 IP：' in text) :]

    def told(self, fresh=True):
        """What the host's service tells the console, by its own code. fresh:
        by one that has just started, not by the one that looked before."""
        agent = self.agent if self.kind == 'source' else docker_agent.update_agent
        if fresh:
            agent._proof_cache.clear()
        with self.world():
            if self.kind == 'source':
                return agent.proof_details(self.folder, self.trust, lambda: sorted(self.names))['proof']  # fmt: skip
            return docker_agent.proof_details(self.folder, lambda: sorted(self.names))['proof']

    def repaired(self, *domains, hour=1):
        """A repair from the console, hours ago, that proved these domains."""
        with clock(verification.time.time() - 3600 * hour):
            result = {'verified': list(domains), 'refused': [], 'targets': {}}
            return verification.save(self.folder, self.trust, result, 'console')


class Asked(unittest.TestCase):
    trusted = True

    @classmethod
    def setUpClass(cls):
        cls.sites = Sites()
        cls.addClassCleanup(cls.sites.close)

    def deployment(self, kind='source'):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(report.reset)
        return Deployment(self.sites, Path(folder.name), kind, self.trusted)


class NothingVerifiedBefore(Asked):
    trusted = False

    def test_no_answer_from_any_site_is_not_a_failure(self):
        for kind in ('source', 'docker'):
            for behaviour, (reason, why) in SILENT.items():
                with self.subTest(kind=kind, behaviour=behaviour):
                    host = self.deployment(kind).now(a=behaviour, b=behaviour)
                    for level, text in host.check().values():
                        self.assertEqual(level, 'warn')
                        self.assertIn(reason, text)
                        self.assertIn(NO_REPAIR, text)
                    code, line, warned, granted = host.shown()
                    self.assertEqual(code, 'unconfirmed')
                    self.assertEqual(line, f'当前无法确认（a.example, b.example：{reason}）')
                    self.assertNotIn('失败', line + granted)
                    self.assertNotIn('立即修复', ''.join(warned) + granted)
                    self.assertIn(NO_REPAIR, granted)
                    self.assertIn('检测与验证', granted)
                    proof = host.told()
                    self.assertEqual(proof['state'], 'in-force')
                    self.assertEqual(proof['domains'], [['a.example', 'unknown', why], ['b.example', 'unknown', why]])  # fmt: skip
                    self.assertIsNone(proof['full'])

    def test_a_site_that_answers_without_the_proof_stays_a_failure(self):
        host = self.deployment().now(a='404', b='404')
        self.assertEqual({level for level, _ in host.check().values()}, {'error'})
        code, line, warned, granted = host.shown()
        self.assertEqual(code, 'failed')
        self.assertIn('a.example, b.example：能够应答，但没有有效的私有证明，需要修复', line)
        self.assertIn('在终端立即修复', warned[0])
        self.assertIn(REPAIR, granted)
        self.assertNotIn(NO_REPAIR, granted)
        # Beside a silent one, a good one, and both.
        for neighbours in ({'a': '504'}, {'a': 'proof'}, {'a': 'proof', 'c': '502'}):
            host = self.deployment().now(**neighbours, b='404')
            host.check()
            code, line, warned, granted = host.shown()
            self.assertIn('b.example：能够应答，但没有有效的私有证明，需要修复', line)
            self.assertIn(REPAIR, granted)
            self.assertEqual(NO_REPAIR in granted, neighbours != {'a': 'proof'})
            for name in neighbours:
                self.assertEqual(line.count(f'{name}.example'), 1, line)
            self.assertEqual(host.told()['refused'], [['b.example', 'proxy-proof-failed']])

    def test_no_trust_and_another_trust(self):
        host = self.deployment().now(a='proof')
        host.trust = {}
        host.check()
        code, _, _, granted = host.shown()
        self.assertEqual((code, REPAIR in granted), ('not-configured', True))
        self.assertEqual(host.told()['state'], 'off')
        host.trust = TRUST
        host.repaired('a.example')
        host.trust = {**TRUST, 'PLUS_TRUSTED_PROXY_TOKEN': 'b' * 64}
        code, line, _, granted = host.shown()
        self.assertEqual((code, REPAIR in granted), ('configured', False))
        self.assertIn('a.example：尚未检查', line)
        self.assertEqual(host.told()['state'], 'changed')


class ANewDomain(Asked):
    def test_a_silent_newcomer_is_neither_dropped_nor_called_verified(self):
        for kind in ('source', 'docker'):
            with self.subTest(kind=kind):
                host = self.deployment(kind)
                first = host.repaired('a.example')
                host.now(a='proof', b='timeout').check()
                code, line, _, granted = host.shown()
                when = status.when(first['at'])
                self.assertEqual(code, 'unconfirmed')
                self.assertEqual(
                    line,
                    '1 个已验证，1 个无法确认（b.example：它没有在规定时间内应答；a.example：当前有效；'
                    f'上次完整验证：{when}，当时只包括 a.example）',
                )
                self.assertNotIn(REPAIR, granted)
                proof = host.told()
                self.assertEqual(proof['domains'], [['a.example', 'holds'], ['b.example', 'unknown', 'proof-timeout']])  # fmt: skip
                self.assertEqual(proof['full'], {'at': first['at'], 'domains': ['a.example']})
                self.assertGreater(proof['checked'], first['at'])
                # The repair stays what it was.
                self.assertEqual(verification.last_repair(verification.load(host.folder)), first['repair'])  # fmt: skip

    def test_both_known_before_is_the_same_with_an_older_date(self):
        host = self.deployment()
        first = host.repaired('a.example', 'b.example')
        host.now(a='proof', b='503').check()
        _, line, _, _ = host.shown()
        self.assertTrue(
            line.startswith('1 个已验证，1 个无法确认（b.example：Nginx 返回 HTTP 503'), line
        )
        self.assertTrue(line.endswith(f'上次完整验证：{status.when(first["at"])}）'), line)

    def test_it_counts_only_after_the_whole_proof(self):
        host = self.deployment()
        first = host.repaired('a.example')
        host.now(a='proof', b='502').check()
        record = (host.folder / verification.FILE).read_text()
        # Back without the proof: a repair is what it needs.
        code, line, _, granted = host.now(a='proof', b='404').shown()
        self.assertEqual(code, 'partial')
        self.assertIn('b.example：能够应答，但没有有效的私有证明，需要修复', line)
        self.assertIn(REPAIR, granted)
        # Back with it, for the one visitor it names and nobody else.
        code, line, _, _ = host.now(a='proof', b='proof').shown()
        self.assertEqual(code, 'verified')
        self.assertIn('当时只包括 a.example', line)
        self.assertEqual((host.folder / verification.FILE).read_text(), record, 'looking writes nothing')  # fmt: skip
        host.check()
        whole = host.told()['full']
        self.assertEqual(whole['domains'], ['a.example', 'b.example'])
        self.assertGreater(whole['at'], first['at'])

    def test_a_name_nobody_checked_yet_and_one_that_is_gone(self):
        host = self.deployment()
        host.repaired('a.example')
        code, line, warned, _ = host.now(a='proof', b='proof').shown()
        self.assertEqual(code, 'partial')
        self.assertIn('1 个已验证，1 个尚未检查（b.example：尚未检查', line)
        self.assertIn('检测与验证', warned[0])
        self.assertEqual(host.told()['domains'], [['a.example', 'holds'], ['b.example', 'unchecked']])  # fmt: skip
        code, line, warned, _ = host.now(b='proof').shown()
        self.assertIn('a.example：Nginx 中已没有指向本部署的站点', line)
        self.assertNotIn('修复', ''.join(warned))
        host.check()
        code, line, _, _ = host.shown()
        self.assertEqual((code, 'a.example' in line), ('verified', False))

    def test_two_new_names_in_place_of_the_old_one_are_not_a_restore(self):
        for kind in ('source', 'docker'):
            host = self.deployment(kind)
            first = host.repaired('old.example')
            host.now(a='timeout', b='503').check()
            code, line, _, granted = host.shown()
            self.assertEqual((code, REPAIR in granted), ('unconfirmed', False))
            self.assertIn('当时只包括 old.example', line)
            proof = host.told()
            self.assertEqual(proof['state'], 'in-force')
            self.assertEqual([d for d, *_ in proof['domains']], ['a.example', 'b.example'])
            self.assertEqual(proof['full'], {'at': first['at'], 'domains': ['old.example']})
            # What a restore leaves behind says so itself.
            host.trust = {}
            verification.restored(host.folder)
            self.assertEqual(host.told()['state'], 'restored')
            self.assertEqual(host.shown()[0], 'not-configured')
            self.assertNotIn('a' * 64, json.dumps(proof))


class TheSecondVisitor(Asked):
    """The visitor the proof names gets it, and the other one no usable answer.
    Half a proof is none, whatever an earlier check proved."""

    def host(self, kind, *names):
        """Everything was proved by a repair from the console and by a check since."""
        host = self.deployment(kind)
        host.repaired(*(f'{name}.example' for name in names))
        host.now(**{name: 'proof' for name in names})
        self.assertEqual({level for level, _ in host.check().values()}, {'ok'})
        self.assertEqual(host.shown()[0], 'verified')
        return host, verification.load(host.folder)

    def unknown(self, host, before, behaviour, others=(), checked=True):
        """Every view says of a.example that nothing is known, and why.
        checked: there was a check since the host's service last looked."""
        reason, why = SILENT[behaviour]
        path = host.folder / verification.FILE
        stored = path.read_bytes(), path.stat().st_mtime_ns
        when = f'上次完整验证：{status.when(before["full"]["at"])}'
        single = f'当前无法确认（a.example：{reason}；{when}）'
        mixed = f'1 个已验证，1 个无法确认（a.example：{reason}；b.example：当前有效；{when}）'
        code, line, warned, granted = host.shown()
        self.assertEqual((code, line), ('unconfirmed', mixed if others else single))
        self.assertEqual(len(warned), 1)
        self.assertIn('a.example 当前无法确认', warned[0])
        self.assertIn(line, granted)
        for text in (*warned, granted):
            self.assertIn(NO_REPAIR, text)
            self.assertNotIn('立即修复', text)
        rows = host.doctor()
        self.assertEqual(rows[0], ('warn', '真实访客 IP：' + line))
        self.assertIn(NO_REPAIR, rows[1][1])
        self.assertEqual({level for level, _ in rows}, {'warn'}, 'nothing here counts as good')
        # A service that has just started, and the one that saw the last success.
        for fresh in (False, True) if checked else (True,):
            proof = host.told(fresh)
            self.assertEqual(sorted(proof['domains']), [['a.example', 'unknown', why], *([d, 'holds'] for d in others)])  # fmt: skip
            self.assertEqual((proof['state'], proof['refused'], proof['full']), ('in-force', [], before['full']))  # fmt: skip
        now = path.read_bytes(), path.stat().st_mtime_ns
        self.assertEqual(now, stored, 'looking writes nothing')

    def test_a_proof_of_before_does_not_stand_in_for_the_missing_half(self):
        for kind in ('source', 'docker'):
            for behaviour, (reason, why) in SILENT.items():
                for others in ((), ('b.example',)):
                    if behaviour == 'timeout' and bool(others) == (kind == 'docker'):
                        continue  # each look takes its second
                    with self.subTest(kind=kind, second=behaviour, others=others):
                        host, before = self.host(kind, 'a', *('b' for _ in others))
                        host.told()
                        names = {'a': ('proof', behaviour), **({'b': 'proof'} if others else {})}
                        host.now(**names)
                        # Without a new check, as soon as anybody looks.
                        self.unknown(host, before, behaviour, others, checked=False)
                        # With one, and the same however often it is repeated.
                        for _ in range(2):
                            host.told()
                            level, text = host.check()['a.example']
                            self.assertEqual(level, 'warn')
                            self.assertIn(reason, text)
                            self.assertIn(NO_REPAIR, text)
                            self.unknown(host, before, behaviour, others)
                            record = verification.load(host.folder)
                            self.assertEqual(record['full'], before['full'])
                            self.assertEqual(record['repair'], before['repair'])
                            self.assertEqual(record['last']['open'], [['a.example', why]])
                        # The end of it is seen by looking, a new date takes a check.
                        host.now(**{name: 'proof' for name in names})
                        code, line, _, _ = host.shown()
                        self.assertEqual(code, 'verified')
                        self.assertIn(f'上次完整验证：{status.when(before["full"]["at"])}', line)
                        with clock(verification.time.time() + 60):
                            self.assertEqual(host.check()['a.example'][0], 'ok')
                        after = verification.load(host.folder)
                        self.assertGreater(after['full']['at'], before['full']['at'])
                        self.assertEqual(after['full']['domains'], before['full']['domains'])
                        self.assertEqual(after['repair'], before['repair'])
                        self.assertEqual(after['last']['open'], [])

    def test_a_first_visitor_that_comes_back_alone_proves_nothing(self):
        for kind in ('source', 'docker'):
            for first in SILENT:
                with self.subTest(kind=kind, first=first):
                    host, before = self.host(kind, 'a', 'b')
                    host.now(a=(first, '502'), b='proof').check()
                    self.unknown(host, before, first, ('b.example',))
                    host.now(a=('proof', '502'), b='proof')
                    self.unknown(host, before, '502', ('b.example',), checked=False)

    def test_a_service_that_goes_on_running_sees_the_check(self):
        for kind in ('source', 'docker'):
            host, before = self.host(kind, 'a')
            self.assertEqual(host.told()['domains'], [['a.example', 'holds']])
            asked = len(host.asked)
            host.now(a=('proof', '429'))
            # It does not ask again for some minutes and says when it did ...
            self.assertEqual(host.told(fresh=False)['domains'], [['a.example', 'holds']])
            self.assertEqual(len(host.asked), asked)
            # ... unless there was a check, even one in the same second.
            with clock(before['last']['at']):
                host.check()
            self.assertEqual(host.told(fresh=False)['domains'], [['a.example', 'unknown', 'http-429']])  # fmt: skip

    def test_a_check_that_asks_for_five_seconds_changes_nothing_about_it(self):
        self.assertEqual(nginx_route.RELOAD_SECONDS, 5)
        for kind, behaviour in (('source', '429'), ('docker', '502')):
            host, before = self.host(kind, 'a')
            host.now(a=('proof', behaviour))
            host.asked.clear()
            self.assertEqual(host.check(nginx_route.RELOAD_SECONDS)['a.example'][0], 'warn')
            self.assertEqual(host.asked[:2], [('a.example', 1), ('a.example', 2)])
            self.assertGreater(host.asked.count(('a.example', 2)), 5)
            # A look does not wait: both visitors, once.
            host.asked.clear()
            with host.world():
                status.real_ip(host.target)
            self.assertEqual(host.asked, [('a.example', 1), ('a.example', 2)])
            self.unknown(host, before, behaviour)

    def test_the_proof_for_everybody_is_a_failure_and_stays_one(self):
        for kind in ('source', 'docker'):
            host, before = self.host(kind, 'a', 'b')
            host.now(a=('proof', '204'), b='proof')
            level, text = host.check()['a.example']
            self.assertEqual(level, 'error')
            self.assertIn(ALIKE, text)
            code, line, warned, granted = host.shown()
            self.assertEqual(code, 'stale')
            for text in (line, warned[0], granted):
                self.assertIn(ALIKE, text)
                # Nobody saw a panel write anything, nor that the proof is missing.
                self.assertNotRegex(text, '面板|改动|没有带上|不再')
            self.assertTrue(line.startswith('1 个已验证，1 个已失效（a.example：'), line)
            self.assertIn('在终端立即修复', warned[0])
            self.assertIn(REPAIR, granted)
            self.assertNotIn(NO_REPAIR, granted)
            self.assertEqual(host.doctor()[0][0], 'error')
            self.assertEqual(sorted(host.told()['domains']), [['a.example', 'lost', 'proof-not-distinct'], ['b.example', 'holds']])  # fmt: skip
            self.assertEqual(verification.load(host.folder)['full'], before['full'])

    def test_records_of_earlier_releases_do_not_hide_it(self):
        """They keep a domain whose last check had no result with the proved ones."""
        for kind in ('source', 'docker'):
            for change in ('v0.16.1', 'v0.16.0', 'v0.15'):
                with self.subTest(kind=kind, record=change):
                    host, before = self.host(kind, 'a')
                    record = {k: v for k, v in before.items() if k != 'last'}
                    if change != 'v0.16.1':
                        del record['full'], record['unanswered']
                    if change == 'v0.15':
                        del record['repair']
                    verification.write(host.folder, record)
                    host.now(a=('proof', '503'))
                    self.unknown(host, before, '503')


if __name__ == '__main__':
    unittest.main()
