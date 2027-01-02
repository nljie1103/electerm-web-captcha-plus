"""One Docker deployment behind several domains (handover §13): one plan, every site."""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from proxy_repair import docker_job  # noqa: E402

TOKEN = 'b' * 64


def site(domain, config='/etc/nginx/sites-enabled/electerm'):
    return {
        'domain': domain,
        'config': Path(config),
        'configs': [Path(config)],
        'real_ip': None,
        'target': {'address': '127.0.0.1', 'port': 443, 'proxy_protocol': False},
        'ignored': [],
    }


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
                lambda env, port, domain=None, helper=None: {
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
            docker_job.nginx_route.site_pairs(found),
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
            # --domain does not take the other site out of an existing plan.
            self.assertEqual(docker_job.assess(self.dep, 'a.example')['domains'], found['domains'])
            with self.assertRaisesRegex(docker_job.common.InstallError, 'c.example does not'):
                docker_job.assess(self.dep, 'c.example')
            # Unchanged sites: the plan is left alone.
            updated.clear()
            again = docker_job.assess(self.dep, None)
            updated_plan = {**old, 'sites': docker_job.nginx_route.site_pairs(again)}
            docker_job.install_helper({**again, 'existing': updated_plan})
            self.assertEqual(updated, [])

    def test_a_removed_first_domain_gives_way_to_the_ones_that_remain(self):
        self.helper.parent.mkdir(parents=True)
        old = {
            'domain': 'gone.example',
            'port': 5577,
            'nginx': '/usr/sbin/nginx',
            'config': '/etc/nginx/sites-enabled/gone',
            'token': TOKEN,
            'identity': self.helper.parent.name,
        }
        updated = []
        with patch.object(docker_job, 'helper_plan', lambda helper: old), patch.object(
            docker_job.root_helper, 'helper_state', lambda helper: 'current'
        ), patch.object(
            docker_job.sudo_rule, 'update_plan', lambda helper, plan: updated.append(plan)
        ), patch.object(docker_job.root_helper, 'helper_call', lambda *a, **k: ''):
            docker_job.install_helper(docker_job.assess(self.dep, None))
        (plan,) = updated
        self.assertEqual((plan['token'], plan['identity']), (TOKEN, old['identity']))
        self.assertEqual([s[0] for s in plan['sites']], ['a.example', 'b.example'])
        self.assertEqual([plan['domain'], plan['config']], plan['sites'][0])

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
        inspected = [
            {'domain': 'a.example', 'address': '127.0.0.1', 'port': 443},
            {'domain': 'b.example', 'address': '192.0.2.7', 'port': 443},
        ]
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
            (docker_job.nginx_route, 'behaviour', lambda domain, target: (200, 401)),
            (
                docker_job.root_helper,
                'helper_report',
                lambda *a: {'pending': False, 'sites': inspected},
            ),
            (
                docker_job.nginx_route,
                'proof_check',
                lambda domain, target: proved.append((domain, target['address'])) or True,
            ),
        ):
            stack.enter_context(patch.object(obj, name, value))
        with stack:
            result = docker_job.repair(self.dep, target, lambda phase: None, web=True)
        # Each where Nginx listens for it, not at an assumed address.
        self.assertEqual(proved, [('a.example', '127.0.0.1'), ('b.example', '192.0.2.7')])
        self.assertEqual(result['verified'], ['a.example', 'b.example'])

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

        def proof(domain, target):
            if domain == 'b.example':
                raise docker_job.nginx_route.ProofFailed(domain, 'no proof')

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
            (
                docker_job.root_helper,
                'helper_report',
                lambda *a: {'pending': False, 'sites': []},
            ),
            (docker_job.nginx_route, 'behaviour', lambda domain, target: (200, 401)),
            (docker_job.nginx_route, 'proof_check', proof),
        ):
            stack.enter_context(patch.object(obj, name, value))
        with stack, self.assertRaises(docker_job.JobError) as caught:
            docker_job.repair(self.dep, target, lambda phase: None, web=True)
        self.assertEqual(caught.exception.code, 'proxy-proof-failed')
        self.assertEqual(caught.exception.__cause__.domain, 'b.example')
        self.assertEqual(helper_calls, ['check', 'apply', 'rollback'])


if __name__ == '__main__':
    unittest.main()
