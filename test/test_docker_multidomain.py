"""One Docker deployment behind several domains (handover §13): one plan, every site."""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from manager import common  # noqa: E402
from proxy_repair import docker_job  # noqa: E402

TOKEN = 'b' * 64


def site(domain, config='/etc/nginx/sites-enabled/electerm'):
    return {'domain': domain, 'config': Path(config), 'real_ip': None}


class MultiDomain(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.helper = self.root / 'helpers/0123456789abcdef/helper'
        self.dep = SimpleNamespace(
            home=self.root / 'home',
            compose=self.root / 'compose.yaml',
            service='electerm-web',
            cmd=['docker', 'compose'],
        )
        self.dep.home.mkdir()
        self.found_sites = [site('a.example'), site('b.example', '/etc/nginx/sites-enabled/b')]
        self.calls = []
        for target, name, value in (
            (docker_job, 'live_facts', lambda dep: ({}, 5577, 'net', '192.0.2.1')),
            (docker_job, 'base_trust_free', lambda dep: None),
            (docker_job, 'helper_for', lambda compose, service: self.helper),
            (
                docker_job.nginx_route,
                'detect_sites',
                lambda env, port, domain=None: {
                    'sites': [dict(s) for s in self.found_sites],
                    'source': 'Nginx',
                    'nginx': Path('/usr/sbin/nginx'),
                    'layout': 'system',
                    'skipped': [],
                },
            ),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_all_domains_of_the_deployment_are_one_candidate_and_one_plan(self):
        found = docker_job.assess(self.dep, None)
        self.assertEqual(found['domain'], 'a.example')
        self.assertEqual(found['domains'], ['a.example', 'b.example'])
        self.assertEqual(
            docker_job.plan_sites(found),
            [
                ['a.example', '/etc/nginx/sites-enabled/electerm'],
                ['b.example', '/etc/nginx/sites-enabled/b'],
            ],
        )
        installed = []
        with patch.object(
            docker_job.sudo_rule,
            'install_authorization',
            lambda helper, private, user, web: installed.append(private),
        ):
            docker_job.install_helper(found)
        self.assertEqual(len(installed), 1)
        self.assertEqual([s[0] for s in installed[0]['sites']], ['a.example', 'b.example'])
        self.assertEqual(installed[0]['sites'][0], [installed[0]['domain'], installed[0]['config']])

    def test_a_domain_added_after_installation_updates_the_same_helper(self):
        self.helper.parent.mkdir(parents=True)
        old = {
            'domain': 'b.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': '/etc/nginx/sites-enabled/b',
            'token': TOKEN,
            'identity': self.helper.parent.name,
        }
        updated = []
        with patch.object(docker_job, 'helper_plan', lambda helper: dict(old)), patch.object(
            docker_job.root_helper, 'helper_state', lambda helper: 'current'
        ), patch.object(
            docker_job.sudo_rule, 'update_plan', lambda helper, plan: updated.append(plan)
        ), patch.object(docker_job.root_helper, 'helper_call', lambda *a, **k: ''):
            found = docker_job.assess(self.dep, None)
            # The site authorized first stays first; the grant keeps its domain.
            self.assertEqual(found['domains'], ['b.example', 'a.example'])
            docker_job.install_helper(found)
            self.assertEqual(updated[0]['token'], TOKEN)
            self.assertEqual([s[0] for s in updated[0]['sites']], ['b.example', 'a.example'])
            # Unchanged sites: the plan is left alone.
            updated.clear()
            again = docker_job.assess(self.dep, None)
            updated_plan = {**old, 'sites': docker_job.plan_sites(again)}
            docker_job.install_helper({**again, 'existing': updated_plan})
            self.assertEqual(updated, [])

    def test_removing_the_authorized_domain_needs_a_revoke(self):
        self.helper.parent.mkdir(parents=True)
        old = {
            'domain': 'gone.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': '/etc/nginx/sites-enabled/gone',
            'token': TOKEN,
            'identity': self.helper.parent.name,
        }
        with patch.object(docker_job, 'helper_plan', lambda helper: old), patch.object(
            docker_job.root_helper, 'helper_state', lambda helper: 'current'
        ):
            with self.assertRaisesRegex(common.InstallError, 'revoke'):
                docker_job.assess(self.dep, None)

    def test_the_repair_proves_every_domain_and_records_them(self):
        plan = {
            'domain': 'a.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': '/etc/nginx/sites-enabled/electerm',
            'token': TOKEN,
            'identity': self.helper.parent.name,
            'sites': [
                ['a.example', '/etc/nginx/sites-enabled/electerm'],
                ['b.example', '/etc/nginx/sites-enabled/b'],
            ],
        }
        target = {
            'domain': 'a.example',
            'port': 5577,
            'gateway': '192.0.2.1',
            'network': 'net',
            'helper': str(self.helper),
        }
        proved = []
        stack = contextlib.ExitStack()
        for obj, name, value in (
            (docker_job, 'helper_plan', lambda helper: plan),
            (docker_job.root_helper, 'helper_state', lambda helper: 'current'),
            (docker_job.root_helper, 'helper_call', lambda *a, **k: ''),
            (docker_job.common, 'operation_lock', lambda *a: contextlib.nullcontext()),
            (docker_job.docker_host, 'trust_env', lambda address, token: 'trust'),
            (docker_job.docker_host, 'trust_file', lambda home: home / 'trust'),
            (docker_job.docker_host, 'read_host_file', lambda path: None),
            (docker_job.docker_host, 'ensure_agent_dir', lambda home: None),
            (docker_job.docker_host, 'atomic_private', lambda path, text: None),
            (docker_job, 'journal_path', lambda home: home / 'journal'),
            (docker_job, 'set_trust', lambda dep, text: None),
            (docker_job, 'restart', lambda dep: None),
            (docker_job.docker_install, 'check_http', lambda *a: None),
            (docker_job.nginx_route, 'proof_check', proved.append),
        ):
            stack.enter_context(patch.object(obj, name, value))
        with stack:
            docker_job.repair(self.dep, target, lambda phase: None, web=True)
        self.assertEqual(proved, ['a.example', 'b.example'])

    def test_a_proof_failure_on_any_domain_rolls_back(self):
        plan = {
            'domain': 'a.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': '/etc/nginx/sites-enabled/electerm',
            'token': TOKEN,
            'identity': self.helper.parent.name,
            'sites': [
                ['a.example', '/etc/nginx/sites-enabled/electerm'],
                ['b.example', '/etc/nginx/sites-enabled/b'],
            ],
        }
        target = {
            'domain': 'a.example',
            'port': 5577,
            'gateway': '192.0.2.1',
            'network': 'net',
            'helper': str(self.helper),
        }
        helper_calls = []

        def proof(domain):
            if domain == 'b.example':
                raise common.InstallError('HTTPS proxy proof check failed')

        stack = contextlib.ExitStack()
        for obj, name, value in (
            (docker_job, 'helper_plan', lambda helper: plan),
            (docker_job.root_helper, 'helper_state', lambda helper: 'current'),
            (
                docker_job.root_helper,
                'helper_call',
                lambda helper, action, admin=False: helper_calls.append(action),
            ),
            (docker_job.common, 'operation_lock', lambda *a: contextlib.nullcontext()),
            (docker_job.docker_host, 'trust_env', lambda address, token: 'trust'),
            (docker_job.docker_host, 'trust_file', lambda home: home / 'trust'),
            (docker_job.docker_host, 'read_host_file', lambda path: None),
            (docker_job.docker_host, 'ensure_agent_dir', lambda home: None),
            (docker_job.docker_host, 'atomic_private', lambda path, text: None),
            (docker_job, 'journal_path', lambda home: home / 'journal'),
            (docker_job, 'set_trust', lambda dep, text: None),
            (docker_job, 'restart', lambda dep: None),
            (docker_job.docker_install, 'check_http', lambda *a: None),
            (docker_job.nginx_route, 'proof_check', proof),
        ):
            stack.enter_context(patch.object(obj, name, value))
        with stack, self.assertRaises(docker_job.JobError) as caught:
            docker_job.repair(self.dep, target, lambda phase: None, web=True)
        self.assertEqual(caught.exception.code, 'proxy-proof-failed')
        self.assertEqual(helper_calls, ['check', 'apply', 'rollback'])


if __name__ == '__main__':
    unittest.main()
