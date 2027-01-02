"""Whether a repair is kept: both repair jobs, as a whole, against sites that
answer for real over HTTPS on loopback (test_silent_sites.Sites).

A repair counts only when the visitor the proof names gets it and another one is
refused. Anything else undoes it, and "rolled back" is said only of what is found
to be as it was. Made up are the service manager, Docker and the root helper,
which changes site files of its own in the test's folder.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'test')]

import job_errors  # noqa: E402
import tui  # noqa: E402
from manager import common, docker_host, docker_install, status, systemd  # noqa: E402
from proxy_repair import (  # noqa: E402
    docker_job,
    env_file,
    nginx_route,
    repair_plan,
    root_helper,
    verification,
    web_job,
)
from test_silent_sites import Sites  # noqa: E402

TOKEN = 'a' * 64
NAMES = ('a.example', 'b.example')
LINE = 'include proof;\n'
ORIGINAL = 'HOST=127.0.0.1\nSERVER_PASS=fixture\n'
GOOD = ('204', '404')


def parse(text):
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


class Host:
    """One deployment with two domains behind an Nginx that also serves another site."""

    def __init__(self, folder, sites):
        self.folder, self.sites = folder, sites
        self.answers = {name: GOOD for name in NAMES}
        self.calls, self.services, self.said = [], [], ''
        self.leaves, self.installed = None, 'current'
        self.files = {name: folder / (name + '.conf') for name in (*NAMES, 'unrelated.example')}
        for name, path in self.files.items():
            path.write_text(f'server_name {name};\n')
            path.chmod(0o640)
        self.settings = folder / 'settings'
        self.settings.mkdir(mode=0o700)
        # Everything was proved an hour ago.
        with patch.object(verification.time, 'time', lambda: 1_000_000):
            self.record = verification.save(
                self.settings, {}, {'verified': list(NAMES), 'refused': []}, 'console'
            )

    def request(self, domain, target, path, source='127.0.0.2', headers=(), seconds=10):
        if path != nginx_route.PROOF_PATH:
            return 200, True
        answer = self.answers[domain][int(source != '127.0.0.2')]
        # A list is used up, one answer a request, down to its last.
        kind = (answer.pop(0) if len(answer) > 1 else answer[0]) if isinstance(answer, list) else answer  # fmt: skip
        return REQUEST(domain, self.sites.target(kind), path, source, headers, 3)

    def helper(self, helper, action, admin=False):
        """What proxy-root.py does, on the files of the test."""
        self.calls.append(action)
        pending = self.folder / 'pending.json'
        if action == 'apply':
            pending.write_text(json.dumps({n: self.files[n].read_text() for n in NAMES}))
            for name in NAMES:
                self.files[name].write_text(self.files[name].read_text() + LINE)
        elif action == 'rollback' and self.leaves != 'pending':
            for name, text in json.loads(pending.read_text()).items():
                if self.leaves != name:
                    self.files[name].write_text(text)
            pending.unlink()
        elif action == 'commit':
            pending.unlink()
        elif action == 'inspect':
            found = [
                {
                    'domain': name,
                    'proof': 'active' if LINE in self.files[name].read_text() else 'missing',
                    'address': '127.0.0.1',
                    'port': 443,
                }
                for name in NAMES
            ]
            return json.dumps({'pending': pending.exists(), 'sites': found})
        return ''

    def state(self):
        """Everything a repair may touch, and the site it may not."""
        return {
            str(path): (path.read_text(), path.stat().st_mode & 0o777)
            for path in (*self.files.values(), self.trust)
            if path.exists()
        }

    def repair(self, wait=0):
        """'kept', or the code the repair failed with."""
        common_part = (
            (nginx_route, 'request', self.request),
            (nginx_route, 'RELOAD_SECONDS', wait),
            (root_helper, 'helper_call', self.helper),
            (root_helper, 'helper_state', lambda helper: self.installed),
        )
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stdout(output))
            stack.enter_context(patch.dict('os.environ', {'CAPTCHA_PLUS_LANG': 'zh'}))
            for obj, name, value in (*common_part, *self.replaced()):
                stack.enter_context(patch.object(obj, name, value))
            try:
                self.run()
                return 'kept'
            except job_errors.JobError as exc:
                return exc.code
            finally:
                self.said = output.getvalue()

    def healthy(self, *args):
        self.services.append('health')
        if self.leaves == 'service' and 'rollback' in self.calls:
            raise job_errors.JobError('health-check-failed')


class SourceHost(Host):
    def __init__(self, folder, sites):
        super().__init__(folder, sites)
        self.host = folder / 'electerm-web'
        self.host.mkdir()
        self.trust = self.host / '.env'
        self.trust.write_text(ORIGINAL)
        self.trust.chmod(0o600)
        plan = {'domain': NAMES[0], 'port': 5577, 'token': TOKEN}
        plan['domains'] = list(NAMES)
        (self.settings / 'proxy-repair.json').write_text(json.dumps(plan))
        self.plan = plan

    def replaced(self):
        control = Mock()
        control.command = self.services.append
        real = env_file.atomic_env

        def write(path, text):
            if path != self.trust or text != ORIGINAL or self.leaves != 'trust':
                real(path, text)

        return (
            (repair_plan, 'read_plan', lambda settings: self.plan),
            (repair_plan, 'live_env', lambda *a: (self.trust, ORIGINAL, parse(ORIGINAL), 5577)),
            (env_file, 'atomic_env', write),
            (systemd, 'SystemdControl', lambda unit: control),
            (systemd, 'check_source_http', self.healthy),
        )

    def run(self):
        command = ['source', 'upgrade', '--host', str(self.host), '--systemd', 'fixture.service']
        web_job.repair_job(self.settings, self.host, command, lambda phase: None)


class DockerHost(Host):
    def __init__(self, folder, sites):
        super().__init__(folder, sites)
        self.trust = folder / 'trust'

    def set_trust(self, dep, text):
        if text is not None:
            self.trust.write_text(text)
        elif self.leaves != 'trust':
            self.trust.unlink(missing_ok=True)

    def replaced(self):
        plan = {'domain': NAMES[0], 'port': 5577, 'token': TOKEN, 'identity': 'x'}
        plan['sites'] = [[name, str(self.files[name])] for name in NAMES]
        return (
            (docker_job, 'helper_plan', lambda helper: plan),
            (docker_job, 'live_facts', lambda dep: ({}, 5577, 'net', '192.0.2.1')),
            (docker_job, 'base_trust_free', lambda dep: None),
            (docker_job, 'journal_path', lambda home: home / 'journal'),
            (docker_job, 'set_trust', self.set_trust),
            (docker_job, 'restart', lambda dep: self.services.append('restart')),
            (common, 'operation_lock', lambda *a: contextlib.nullcontext()),
            (docker_host, 'trust_env', lambda address, token: f'token {token}'),
            (docker_host, 'trust_file', lambda home: self.trust),
            (docker_host, 'read_host_file', lambda path: path.read_text() if path.exists() else None),
            (docker_host, 'agent_dir', lambda home: self.settings),
            (docker_host, 'ensure_agent_dir', lambda home: None),
            (docker_host, 'atomic_private', lambda path, text: path.write_text(text)),
            (docker_install, 'check_http', self.healthy),
        )  # fmt: skip

    def run(self):
        target = {
            'domain': NAMES[0],
            'port': 5577,
            'gateway': '192.0.2.1',
            'network': 'net',
            'helper': str(self.folder / 'x' / 'helper'),
        }
        dep = SimpleNamespace(home=self.folder, cmd=['docker', 'compose'], service='web')
        docker_job.repair(dep, target, lambda phase: None, web=True)


REQUEST = nginx_route.request


class Hosts(unittest.TestCase):
    """What the tests of a whole repair share (test_repair_undo.py has more of them)."""

    @classmethod
    def setUpClass(cls):
        cls.sites = Sites()
        cls.addClassCleanup(cls.sites.close)

    def hosts(self):
        for kind in (SourceHost, DockerHost):
            folder = tempfile.TemporaryDirectory()
            self.addCleanup(folder.cleanup)
            yield kind(Path(folder.name), self.sites)

    def last(self, host):
        record = verification.load(host.settings)
        ui = tui.UI(io.StringIO(), 'zh', False)
        repair = verification.last_repair(record)
        return record, repair, status.last_repair_text(ui, {'last_repair': repair})


class Acceptance(Hosts):
    def test_only_the_whole_proof_is_kept(self):
        for host in self.hosts():
            with self.subTest(host=type(host).__name__):
                self.assertEqual(host.repair(), 'kept')
                self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'commit'])
                self.assertIn(TOKEN, host.trust.read_text())
                self.assertIn(LINE, host.files['a.example'].read_text())
                record, repair, _ = self.last(host)
                self.assertEqual(record['verified'], list(NAMES))
                self.assertGreater(record['full']['at'], 1_000_000)
                self.assertEqual(repair['result'], 'completed')

    def test_an_answer_that_proves_nothing_undoes_the_repair(self):
        unusable = [('204', code) for code in ('429', '500', '501', '502', '503', '504', '505', '599')]  # fmt: skip
        for pair, code, said in (
            *((pair, 'proof-http-error', f'验证的第二个来源没有得到可用的应答（HTTP {pair[1]}）') for pair in unusable),
            (('500', '404'), 'proof-http-error', '验证的第一个来源没有得到可用的应答（HTTP 500）'),
            (('599', '404'), 'proof-http-error', '验证的第一个来源没有得到可用的应答（HTTP 599）'),
            (('204', '204'), 'proof-not-distinct', '真实访客 IP 验证未通过，未能确认两个来源可以被正确区分'),
            (('404', '404'), 'proxy-proof-failed', 'HTTPS 路由没有带来有效的代理凭证（HTTP 404）'),
        ):  # fmt: skip
            for host in self.hosts():
                with self.subTest(host=type(host).__name__, answers=pair):
                    # The other domain is fine and was proved first.
                    host.answers['b.example'] = pair
                    before = host.state()
                    self.assertEqual(host.repair(), code)
                    self.assertIn(
                        f'修复验证失败：b.example：{said}', host.said.replace('： ', '：')
                    )
                    self.assertEqual(host.calls, ['check', 'inspect', 'apply', 'rollback', 'inspect'])  # fmt: skip
                    self.assertEqual(host.state(), before, 'files, modes, trust, the other site')
                    self.assertEqual(host.services[-1], 'health', 'the service answers again')
                    record, repair, line = self.last(host)
                    self.assertEqual((repair['result'], repair['code']), ('failed', code))
                    self.assertIn('失败，已回滚', line)
                    # The dates of before: a failed repair verified nothing.
                    self.assertEqual(record['full'], host.record['full'])

    def test_an_error_that_passes_in_time_does_not(self):
        for host in self.hosts():
            host.answers['b.example'] = (['500', '204'], ['503', '599', '404'])
            self.assertEqual(host.repair(wait=5), 'kept')
            self.assertEqual(host.calls[-1], 'commit')

    def test_a_rollback_is_claimed_only_when_everything_is_as_it_was(self):
        for leaves in ('b.example', 'pending', 'trust', 'service'):
            for host in self.hosts():
                with self.subTest(host=type(host).__name__, leaves=leaves):
                    host.answers['a.example'] = ('204', '500')
                    host.leaves = leaves
                    self.assertEqual(host.repair(), 'rollback-incomplete')
                    record, repair, line = self.last(host)
                    self.assertEqual(repair['code'], 'rollback-incomplete')
                    self.assertIn('未完全撤销', line)
                    self.assertNotIn('已回滚', line)
                    self.assertEqual(record['full'], host.record['full'])


if __name__ == '__main__':
    unittest.main()
