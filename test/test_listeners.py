"""Whose listener it is: deployments that share a port on different addresses.

Real sockets of real processes on this machine's loopback addresses. The
Nginx configuration is text as `nginx -T` prints it; systemd and Docker only
name the process.
"""

import contextlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from manager import docker_install, listeners, nginx_sites, overview, systemd  # noqa: E402
from manager.target import Target  # noqa: E402
from test_deployment_overview import En, Fake, container  # noqa: E402
from test_nginx_sites import dump, site  # noqa: E402

LISTEN = """
import socket, sys
found = socket.socket(socket.AF_INET6 if ':' in sys.argv[1] else socket.AF_INET)
if ':' in sys.argv[1]:
    found.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, int(sys.argv[3]))
found.bind((sys.argv[1], int(sys.argv[2])))
found.listen()
print(found.getsockname()[1], flush=True)
sys.stdin.read()
"""


def ipv6():
    return Path('/proc/net/if_inet6').exists() and Path('/proc/net/if_inet6').read_text().strip()


class Shared(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.port = 0
        self.pids = {}
        self.files = dump()

    def listen(self, name, address, only6=False):
        """A process, started in the deployment's directory, that has the port."""
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        child = subprocess.Popen(
            [sys.executable, '-c', LISTEN, address, str(self.port), str(int(only6))],
            cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        )  # fmt: skip
        self.addCleanup(self.end, child)
        self.port = int(child.stdout.readline())
        self.pids[name] = {child.pid}
        return child

    def end(self, child):
        if child.poll() is None:
            child.communicate()

    def target(self, name, host, unit=True):
        folder = self.root / name
        folder.mkdir(exist_ok=True)
        (folder / '.env').write_text(f'PORT={self.port}\n' + (f'HOST={host}\n' if host else ''))
        return SimpleNamespace(kind='source', path=folder, unit=name + '.service' if unit else None)

    @contextlib.contextmanager
    def host(self, readable=True):
        """systemd names the processes; readable: this user may look at them."""

        def of_unit(unit, command):
            return self.pids.get(unit[: -len('.service')], set())

        def source_listen(path, unit):
            env = dict(x.split('=', 1) for x in (path / '.env').read_text().splitlines())
            return env.get('HOST', ''), int(env['PORT']), ''

        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(listeners, 'of_unit', of_unit))
            stack.enter_context(patch.object(systemd, 'source_listen', source_listen))
            stack.enter_context(patch.object(nginx_sites, 'configuration', lambda: self.files))
            stack.enter_context(patch.object(nginx_sites, 'recorded', lambda target: []))
            if not readable:
                stack.enter_context(patch.object(listeners, 'held', lambda pids: (set(), False)))
            yield

    def seen(self, target, running=True):
        found = overview.backend(target, None, running)
        facts = overview.domain_facts(target, found)
        return found, facts, overview.backend_text(En(), found), overview.domains_text(En(), facts)

    def test_two_addresses_on_one_port_are_two_deployments(self):
        self.listen('a', '127.0.0.1')
        closing = self.listen('b', '127.0.0.2')
        at = f'http://127.0.0.%d:{self.port}'
        self.files = dump(site('a.example', target=at % 1), site('b.example', target=at % 2 + '/'))
        for unit in (True, False):
            a, b = self.target('a', '127.0.0.1', unit), self.target('b', '127.0.0.2', unit)
            for first, second in ((a, b), (b, a)):
                with self.host():
                    shown = {t.path.name: self.seen(t) for t in (first, second)}
                for name, address in (('a', '127.0.0.1'), ('b', '127.0.0.2')):
                    found, facts, text, domains = shown[name]
                    self.assertEqual((found['state'], found['evidence']), ('open', 'process'))
                    self.assertEqual(text, f'{address}:{self.port}')
                    self.assertEqual(
                        (facts['domains'], domains), ([name + '.example'], name + '.example')
                    )
        # b's listener is gone and systemd still calls it running: a's is no
        # stand-in for it, and a's site is not in front of it.
        self.end(closing)
        a, b = self.target('a', '127.0.0.1'), self.target('b', '127.0.0.2')
        for readable in (True, False):
            with self.host(readable):
                found, facts, text, _ = self.seen(b)
                self.assertEqual((found['state'], found['taken']), ('silent', False))
                self.assertEqual(text, f'127.0.0.2:{self.port} (configured; nothing listens there now)')  # fmt: skip
                self.assertEqual(facts['domains'], ['b.example'])
                self.assertEqual(self.seen(a)[1]['domains'], ['a.example'])
                found, _, text, _ = self.seen(b, running=False)
                self.assertEqual((found['state'], found['taken']), ('configured', False))
                self.assertIn('(configured; the service is not running)', text)

    def test_processes_nobody_may_look_at_are_told_by_their_address(self):
        self.listen('a', '127.0.0.1')
        self.listen('b', '127.0.0.2')
        with self.host(readable=False):
            found, _, text, _ = self.seen(self.target('b', '127.0.0.2'))
        self.assertEqual((found['state'], found['evidence']), ('open', 'address'))
        self.assertEqual(found['bindings'], [('127.0.0.2', self.port)])
        self.assertIn('recognized by its configured address', text)

    def test_the_same_address_belongs_to_whoever_has_it(self):
        self.listen('a', '127.0.0.1')
        self.files = dump(site('a.example', target=f'http://localhost:{self.port}'))
        a, copy = self.target('a', '127.0.0.1'), self.target('copy', '127.0.0.1')
        by_hand = self.target('by-hand', '127.0.0.1', unit=False)
        self.pids['copy'] = {1}
        with self.host():
            self.assertEqual(self.seen(a)[1]['domains'], ['a.example'])
            for target, running, words in (
                (copy, False, 'the service is not running, and another program listens there'),
                (by_hand, True, 'configured, but another program listens there'),
            ):
                found, facts, text, domains = self.seen(target, running)
                self.assertTrue(found['taken'])
                self.assertIn(words, text)
                self.assertIsNone(facts['domains'])
                self.assertIn('another program listens on its address', domains)
            # A unit whose process holds something else, or that has none.
            for pids in (set(), self.listen('copy', '127.0.0.3') and self.pids['copy']):
                self.pids['copy'] = pids
                found, facts, _, _ = self.seen(copy)
                if pids:
                    # What it really listens on beats what .env says.
                    self.assertEqual(found['bindings'], [('127.0.0.3', self.port)])
                    self.assertEqual(facts['domains'], [])
                else:
                    self.assertEqual((found['state'], found['taken']), ('silent', True))

    def test_every_interface_and_names(self):
        self.listen('a', '0.0.0.0')
        self.files = dump(
            site('a.example', target=f'http://127.0.0.1:{self.port}'),
            site('two.example', target=f'http://127.0.0.2:{self.port}'),
            site('far.example', target=f'http://192.0.2.44:{self.port}'),
            site('port.example', target=f'http://127.0.0.1:{self.port + 1}'),
        )
        for host in ('0.0.0.0', ''):
            with self.host():
                found, facts, text, _ = self.seen(self.target('a', host))
            self.assertEqual(text, f'0.0.0.0:{self.port} (every interface)')
            # Everything of this host that arrives there, and no other machine's.
            self.assertEqual(facts['domains'], ['a.example', 'two.example'])
        # A second one configured for an address the first one has already.
        with self.host():
            found, facts, _, _ = self.seen(self.target('b', '127.0.0.2'))
        self.assertEqual((found['state'], found['taken'], facts['domains']), ('silent', True, None))
        with self.host():
            found, _, _, _ = self.seen(self.target('b', 'some-name.invalid'))
        self.assertEqual(found['state'], 'silent')
        with self.host(readable=False), patch.object(listeners, 'judged', lambda found, *a: [(s, None) for s in found]):  # fmt: skip
            found, facts, _, domains = self.seen(self.target('b', 'some-name.invalid'))
        self.assertEqual((found['state'], facts['nginx']), ('unclear', 'unclear'))
        self.assertIn('which listener is its own is not known', domains)

    @unittest.skipUnless(ipv6(), 'no IPv6 here')
    def test_ipv6_and_localhost(self):
        self.listen('a', '127.0.0.1')
        self.listen('b', '::1', only6=True)
        self.files = dump(
            site('four.example', target=f'http://127.0.0.1:{self.port}'),
            site('six.example', target=f'http://[::1]:{self.port}'),
            site('both.example', target=f'http://localhost:{self.port}'),
        )
        with self.host():
            for name, text, domains in (
                ('a', f'127.0.0.1:{self.port}', ['both.example', 'four.example']),
                ('b', f'[::1]:{self.port}', ['both.example', 'six.example']),
            ):
                _, facts, shown, _ = self.seen(self.target(name, 'localhost'))
                self.assertEqual((shown, facts['domains']), (text, domains))
        with self.host(readable=False):
            # Two candidates and no way to tell: neither is claimed.
            found, facts, text, _ = self.seen(self.target('a', 'localhost'))
            self.assertEqual((found['state'], facts['domains']), ('unclear', None))
            self.assertIn(f'localhost:{self.port} (configured; more than one listener', text)
            self.assertEqual(systemd.probe_address('localhost', self.port), '127.0.0.1')

    @unittest.skipUnless(ipv6(), 'no IPv6 here')
    def test_the_ipv6_wildcard_takes_ipv4_as_well_unless_docker_opened_it(self):
        self.listen('a', '::')
        self.files = dump(site('a.example', target=f'http://127.0.0.1:{self.port}'))
        with self.host():
            for host in ('', '::'):
                _, facts, text, _ = self.seen(self.target('a', host))
                self.assertEqual(text, f'[::]:{self.port} (every interface)')
                self.assertEqual(facts['domains'], ['a.example'])
        ports = [{'HostIp': '::', 'HostPort': str(self.port)}]
        found = overview.backend(Fake(info=container(ports=ports)), container(ports=ports))
        self.assertFalse(overview.reaches(found, '127.0.0.1', self.port))
        self.assertTrue(overview.reaches(found, '::1', self.port))
        self.assertEqual(systemd.probe_address('::', self.port), '::1')
        self.assertEqual(systemd.probe_address('localhost', self.port), '127.0.0.1')

    def test_what_the_kernel_does_not_tell_is_unknown(self):
        self.port = 6000
        self.files = dump(site('a.example', target='http://127.0.0.1:6000'))
        with self.host(), patch.object(listeners, 'sockets', lambda port: None):
            found, facts, text, _ = self.seen(self.target('a', '127.0.0.1'))
        self.assertEqual((found['state'], facts['domains']), ('unobserved', ['a.example']))
        self.assertIn('the listeners of this host cannot be read', text)

    def test_containers(self):
        self.listen('a', '127.0.0.1')
        self.listen('b', '127.0.0.2')
        self.files = dump(
            site('a.example', target=f'http://127.0.0.1:{self.port}'),
            site('b.example', target=f'http://127.0.0.2:{self.port}'),
        )

        def shared(name, host, running=True):
            """On the host's own network."""
            env = [f'PORT={self.port}', f'HOST={host}']
            state = {'Status': 'running' if running else 'exited', 'Pid': min(self.pids[name])}
            return container(HostConfig={'NetworkMode': 'host'}, Config={'Env': env}, State=state)

        def own(info):
            return self.pids['a'] if info['State']['Pid'] in self.pids['a'] else self.pids['b']

        for evidence, of_container in (('process', own), ('address', lambda info: None)):
            with self.host(), patch.object(listeners, 'of_container', of_container):
                for name, host in (('b', '127.0.0.2'), ('a', '127.0.0.1')):
                    info = shared(name, host)
                    found = overview.backend(Fake(info=info), info)
                    self.assertEqual((found['state'], found['evidence']), ('open', evidence))
                    self.assertEqual(found['bindings'], [(host, self.port)])
                    facts = overview.domain_facts(Fake(info=info), found)
                    self.assertEqual(facts['domains'], [name + '.example'])
        # The same port inside both containers, published on two addresses.
        for name, address in (('a', '127.0.0.1'), ('b', '127.0.0.2')):
            info = container(ports=[{'HostIp': address, 'HostPort': str(self.port)}])
            found = overview.backend(Fake(info=info), info)
            with self.host():
                facts = overview.domain_facts(Fake(info=info), found)
            self.assertEqual((found['port'], facts['domains']), (5577, [name + '.example']))
        # Stopped, and somebody else has the address since.
        info = container(ports=[{'HostIp': '127.0.0.1', 'HostPort': str(self.port)}], state='exited')  # fmt: skip
        found = overview.backend(Fake(info=info), info, running=False)
        self.assertEqual((found['state'], found['taken']), ('configured', True))

    def test_a_process_number_of_another_machine_is_not_believed(self):
        info = {'Id': 'f' * 64, 'State': {'Pid': 1}}
        self.assertIsNone(listeners.of_container(info))
        self.assertIsNone(listeners.of_container({'Id': 'f' * 64, 'State': {'Pid': 0}}))

    def test_upstreams_count_when_all_of_them_are_this_service(self):
        self.listen('a', '127.0.0.1')
        self.listen('b', '127.0.0.2')
        text = (
            f'upstream one {{ server 127.0.0.2:{self.port}; keepalive 8; }}\n'
            f'upstream mixed {{ server 127.0.0.1:{self.port}; server 127.0.0.2:{self.port}; }}\n'
        )
        self.files = dump(
            text + site('one.example', target='http://one'),
            site('mixed.example', target='http://mixed'),
        )
        with self.host():
            for name, host, domains in (
                ('a', '127.0.0.1', []),
                ('b', '127.0.0.2', ['one.example']),
            ):
                _, facts, _, shown = self.seen(self.target(name, host))
                self.assertEqual(facts['domains'], domains)
                self.assertEqual([m['kind'] for m in facts['other_sites']], ['shared-upstream'])
                self.assertIn('mixed.example (several backends)', shown)


class Kernel(unittest.TestCase):
    def test_sockets_are_read_as_the_kernel_lists_them(self):
        def row(address, port, state, inode, uid=1000):
            return f'   0: {address}:{port:04X} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000 {uid} 0 {inode} 1\n'

        with tempfile.TemporaryDirectory() as work:
            proc = Path(work)
            (proc / 'net').mkdir()
            head = '  sl  local_address rem_address   st\n'
            self.assertIsNone(listeners.sockets(5577, proc))
            (proc / 'net/tcp').write_text(
                head
                + row('0100007F', 5577, '0A', 7)
                + row('0100007F', 5577, '01', 8)
                + row('00000000', 80, '0A', 9)
            )
            # No IPv6 on this host.
            self.assertEqual(listeners.sockets(5577, proc), [('127.0.0.1', 7, 1000)])
            (proc / 'net/tcp6').write_text(
                head
                + row('0' * 24 + '01000000', 5577, '0A', 10)
                + row('0' * 16 + 'FFFF0000' + '0200007F', 5577, '0A', 11, 0)
            )
            self.assertEqual(
                listeners.sockets(5577, proc),
                [('127.0.0.1', 7, 1000), ('127.0.0.2', 11, 0), ('::1', 10, 1000)],
            )
            self.assertEqual(listeners.sockets(80, proc), [('0.0.0.0', 9, 1000)])

    def test_names_are_looked_up_in_the_hosts_file_only(self):
        with tempfile.NamedTemporaryFile('w') as file:
            file.write('127.0.0.1 localhost\n127.0.1.1 box.example box # this one\n::1 localhost\n')
            file.flush()
            with patch.object(listeners, 'HOSTS', Path(file.name)):
                self.assertEqual(listeners.accepted('Box'), ('127.0.1.1',))
                self.assertEqual(listeners.accepted('localhost'), ('127.0.0.1', '::1'))
                self.assertEqual(listeners.accepted('login.example.com'), ())
        self.assertEqual(listeners.accepted(''), ('::', '0.0.0.0'))
        self.assertEqual(listeners.accepted('::ffff:127.0.0.1'), ('127.0.0.1',))

    def test_a_container_is_probed_at_its_own_address(self):
        for host, own in (
            (None, 'http://127.0.0.1'),
            ('0.0.0.0', 'http://127.0.0.1'),
            ('127.0.0.2', 'http://127.0.0.2'),
            ('::', 'http://[::1]'),
            ('localhost', 'http://localhost'),
        ):
            env = {k: v for k, v in os.environ.items() if k != 'HOST'}
            env.update({'HOST': host} if host else {})
            script = docker_install.OWN + 'console.log(own)'
            done = subprocess.run(['node', '-e', script], env=env, capture_output=True, text=True)
            self.assertEqual(done.stdout.strip(), own, done.stderr)
            info = {
                'HostConfig': {'NetworkMode': 'host'},
                'Config': {'Env': ['PORT=1'] + ([f'HOST={host}'] if host else [])},
            }
            target = Target('docker', '/srv/a.yaml', service='web', project='a')
            shown = target.listener(info)[0]
            self.assertEqual(own, 'http://' + ({'::1': '[::1]'}.get(shown, shown) if host != 'localhost' else 'localhost'))  # fmt: skip

    def test_a_socket_of_another_user_is_not_the_services(self):
        found = [listeners.Socket('127.0.0.1', 5, 4242)]
        with patch.object(listeners, 'held', lambda pids: (set(), False)):
            self.assertEqual(listeners.judged(found, {1}), [(found[0], False)])
            self.assertEqual(listeners.judged(found, set()), [(found[0], False)])
            self.assertEqual(listeners.judged(found, None), [(found[0], None)])


if __name__ == '__main__':
    unittest.main()
