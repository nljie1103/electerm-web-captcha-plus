"""Where a deployment lives (BaoTa protected trees), the environment record the
host writes for the container, Compose ownership, and conflicting host agents."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import docker_agent
import provision_updater
from manager import common, compose_registration, deploy, docker_host, docker_install, environment


class ProtectedTrees(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self.work.name))
        self.marker = self.root / 'panel' / 'class' / 'jobs.py'
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text('')
        self.protected = self.root / 'www' / 'server' / 'panel'
        self.protected.mkdir(parents=True)
        self.roots = [str(self.protected)]

    def tearDown(self):
        self.work.cleanup()

    def assess(self, path, **kw):
        return environment.assess(path, marker=kw.get('marker', self.marker), roots=self.roots)

    def test_inside_outside_and_component_boundaries(self):
        inside = self.protected / 'electerm'
        inside.mkdir()
        record = self.assess(inside)
        self.assertEqual(record['state'], 'protected_environment')
        self.assertEqual(
            record['baota'], {'present': True, 'source': 'builtin', 'root': str(self.protected)}
        )
        sibling = self.root / 'www' / 'server' / 'panel2'
        sibling.mkdir()
        self.assertEqual(self.assess(sibling)['state'], 'supported')
        self.assertEqual(self.assess(self.root / 'www')['state'], 'supported')

    def test_the_real_path_decides(self):
        outside = self.root / 'srv' / 'electerm'
        outside.mkdir(parents=True)
        inside = self.protected / 'app'
        inside.mkdir()
        into = self.root / 'into'
        into.symlink_to(inside)
        record = self.assess(into)
        self.assertEqual(record['state'], 'protected_environment')
        self.assertTrue(record['symlinked'])
        self.assertEqual(record['canonical'], str(inside))
        out = self.protected / 'link'
        out.symlink_to(outside)
        self.assertEqual(self.assess(out)['state'], 'supported')

    def test_a_root_reached_through_a_link_protects_its_target(self):
        target = self.root / 'data' / 'backup'
        target.mkdir(parents=True)
        link = self.root / 'www' / 'backup'
        link.symlink_to(target)
        self.roots = [str(link)]
        (target / 'x').mkdir()
        self.assertEqual(self.assess(target / 'x')['state'], 'protected_environment')

    def test_without_baota_nothing_is_protected(self):
        record = self.assess(self.protected, marker=self.root / 'missing.py')
        self.assertEqual(record['state'], 'supported')
        self.assertFalse(record['baota']['present'])

    def test_a_panel_that_lets_only_root_look_is_a_panel(self):
        # As on a real host: class/ and class/jobs.py have mode 600, and the
        # deployment user installs a source deployment beside the panel.
        def refusing(real):
            def call(path, *args, **kwargs):
                if str(path) == str(self.marker):
                    raise PermissionError(13, 'Permission denied', str(path))
                return real(path, *args, **kwargs)

            return call

        outside = self.root / 'srv'
        outside.mkdir()
        with patch.object(environment.os, 'stat', refusing(os.stat)), patch.object(
            Path, 'open', refusing(Path.open)
        ):
            inside = self.assess(self.protected)
            beside = self.assess(outside)
        self.assertEqual(inside['state'], 'protected_environment')
        self.assertEqual(inside['baota']['source'], 'builtin')
        self.assertEqual(beside['state'], 'supported')
        self.assertTrue(beside['baota']['present'])

    def test_an_unresolvable_path_is_unknown(self):
        record = self.assess(self.root / 'gone')
        self.assertEqual(record['state'], 'unknown')
        self.assertEqual(record['reason'], 'path-unresolved')

    def test_jobs_py_adds_its_recursive_whole_tree_entries(self):
        extra = self.root / 'opt' / 'custom'
        (extra / 'app').mkdir(parents=True)
        self.marker.write_text(
            'm_paths = [["' + str(extra) + '/","","root",600,True],\n'
            '["' + str(self.root / 'conf') + '","*.conf","root",600,True],\n'
            '["' + str(self.root / 'one') + '","","root",644,False]]\n'
        )
        record = self.assess(extra / 'app')
        self.assertEqual(record['state'], 'protected_environment')
        self.assertEqual(record['baota']['source'], 'jobs.py')
        self.assertEqual(environment.jobs_roots(self.marker.read_text()), [str(extra)])

    def test_the_shipped_list_matches_the_container_side(self):
        marker, roots = environment.builtin()
        self.assertEqual(marker, '/www/server/panel/class/jobs.py')
        self.assertIn('/www/server/panel', roots)
        self.assertIn('/www/backup', roots)


class EnvironmentRecord(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.work.name))
        self.compose = root / 'compose.yaml'
        self.compose.write_text('services: {}\n')
        self.home = docker_host.home_for(self.compose, 'web')
        (self.home / 'host').mkdir(parents=True, mode=0o750)

    def tearDown(self):
        self.work.cleanup()

    def info(self, files=None, mounts=()):
        return {
            'Id': 'c' * 64,
            'Config': {
                'Labels': {
                    'com.docker.compose.project': 'p',
                    'com.docker.compose.service': 'web',
                    docker_host.CONFIG_LABEL: ','.join(
                        files if files is not None else [str(self.compose)]
                    ),
                    docker_host.WORKDIR_LABEL: str(self.compose.parent),
                }
            },
            'Mounts': list(mounts),
        }

    def test_ownership_by_compose_labels(self):
        self.assertEqual(docker_host.ownership(self.info(), self.compose), 'own')
        self.assertEqual(
            docker_host.ownership(self.info(['/old/compose.yaml']), self.compose), 'foreign'
        )
        self.assertEqual(docker_host.ownership(self.info([]), self.compose), 'unknown')

    def test_record_is_written_for_one_container_and_refreshed_on_change(self):
        record, written = docker_host.write_environment(
            self.compose, self.home, self.info(), now=1000
        )
        self.assertTrue(written)
        saved = json.loads((self.home / 'host' / 'environment.json').read_text())
        self.assertEqual(saved['container'], 'c' * 64)
        self.assertEqual(saved['state'], 'supported')
        self.assertEqual(saved['ownership'], 'own')
        self.assertEqual(saved['identity']['configFiles'], [str(self.compose)])
        self.assertEqual(saved['version'], 1)
        _, written = docker_host.write_environment(self.compose, self.home, self.info(), now=1001)
        self.assertFalse(written, 'unchanged: not rewritten')
        heartbeat = 1000 + docker_host.ENVIRONMENT_HEARTBEAT_MS / 1000 + 1
        _, written = docker_host.write_environment(
            self.compose, self.home, self.info(), now=heartbeat
        )
        self.assertTrue(written, 'heartbeat due')
        mount = {'Type': 'bind', 'Source': '/a', 'Destination': '/b'}
        _, written = docker_host.write_environment(
            self.compose, self.home, self.info(mounts=[mount]), now=heartbeat + 1
        )
        self.assertTrue(written)

    def test_the_created_container_is_verified(self):
        ours = [
            {'Type': 'bind', 'Destination': t, 'Source': str(s)}
            for s, t, _ in compose_registration.mounts(self.home, False)
        ]
        docker_host.verify_created(self.info(mounts=ours), self.compose, self.home)
        with self.assertRaises(common.InstallError) as stale:
            docker_host.verify_created(
                self.info(['/old/compose.yaml'], ours), self.compose, self.home
            )
        self.assertIn('/old/compose.yaml', str(stale.exception))
        with self.assertRaises(common.InstallError):
            docker_host.verify_created(self.info(mounts=ours[:1]), self.compose, self.home)


class ForeignContainer(unittest.TestCase):
    """A container created from another Compose file (a copy of the deployment
    elsewhere) is never recreated from this agent's file."""

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.work.name))
        self.dep = docker_host.Deployment(root / 'compose.yaml', 'web', 'p')
        self.dep.home.mkdir()
        (self.dep.home / 'agent').mkdir(mode=0o700)
        (self.dep.home / 'host').mkdir(mode=0o750)
        self.guard = docker_agent.Guard(self.dep)
        self.ours = [
            {'Type': 'bind', 'Destination': t, 'Source': str(s)}
            for s, t, _ in compose_registration.mounts(self.dep.home)
        ]

    def tearDown(self):
        self.work.cleanup()

    def info(self, files, mounts, running=True):
        return {
            'Id': 'c1',
            'State': {'Running': running, 'StartedAt': 't1'},
            'Config': {'Labels': {docker_host.CONFIG_LABEL: ','.join(files)}},
            'Mounts': mounts,
        }

    def run_guard(self, container):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd[:3])
            return type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()

        with patch.object(
            compose_registration, 'status', return_value=('registered', True)
        ), patch.object(
            self.dep.__class__, 'container', side_effect=[container, container]
        ), patch.object(docker_install, 'recreate') as recreate, patch.object(
            docker_agent.subprocess, 'run', side_effect=fake_run
        ), patch.object(docker_agent, 'save_state'), patch.object(
            docker_agent, 'load_state', return_value={'seen': [], 'releases': {}, 'history': []}
        ), patch.object(provision_updater, 'UNIT_ROOT', Path(self.work.name) / 'units'):
            self.guard.due = 0
            self.guard.run()
        return recreate, calls

    def test_a_foreign_container_with_captcha_plus_is_left_alone(self):
        recreate, calls = self.run_guard(self.info(['/old/compose.yaml'], self.ours))
        recreate.assert_not_called()
        self.assertEqual(calls, [])
        saved = json.loads((self.dep.home / 'host' / 'environment.json').read_text())
        self.assertEqual(saved['conflict']['kind'], 'foreign-container')
        self.assertEqual(saved['ownership'], 'foreign')

    def test_a_foreign_container_without_captcha_plus_is_killed_not_recreated(self):
        recreate, calls = self.run_guard(self.info(['/old/compose.yaml'], []))
        recreate.assert_not_called()
        self.assertEqual(calls, [['docker', 'kill', 'c1']])

    def test_a_stopped_foreign_container_is_reported_once_and_stays_stopped(self):
        info = self.info(['/old/compose.yaml'], [], running=False)
        with patch.object(self.guard, 'record') as record:
            recreate, calls = self.run_guard(info)
            self.run_guard(info)
        recreate.assert_not_called()
        self.assertEqual(calls, [])
        record.assert_called_once()
        action, reason = record.call_args[0]
        self.assertEqual(action, 'foreign')
        self.assertIn('/old/compose.yaml', reason)
        self.assertIn('it was not recreated from ' + str(self.dep.compose), reason)

    def test_its_own_container_gets_an_environment_record(self):
        info = self.info([str(self.dep.compose)], self.ours)
        info['Id'] = 'd' * 64
        recreate, _ = self.run_guard(info)
        recreate.assert_not_called()
        saved = json.loads((self.dep.home / 'host' / 'environment.json').read_text())
        self.assertEqual(saved['container'], 'd' * 64)
        self.assertNotIn('conflict', saved)


class ConflictingAgents(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.units = Path(self.work.name) / 'units'
        self.units.mkdir()
        root = Path(self.work.name)
        self.new = docker_host.Deployment(root / 'new' / 'compose.yaml', 'web', 'p')
        self.old = docker_host.Deployment(root / 'old 100%' / 'compose.yaml', 'web', 'p')
        self.other = docker_host.Deployment(root / 'other' / 'compose.yaml', 'web', 'q')
        for dep in (self.old, self.other):
            name = provision_updater.docker_agent_name(dep.compose, dep.service)
            (self.units / name).write_text(provision_updater.render_docker_agent(dep))
        (self.units / 'captcha-plus-agent-0000000000000000.service').write_text('[Unit]\n')

    def tearDown(self):
        self.work.cleanup()

    def test_same_project_and_service_from_another_file(self):
        found = provision_updater.conflicting_agents(self.new, self.units)
        self.assertEqual(len(found), 1)
        unit, agent = found[0]
        self.assertEqual(agent['compose'], str(self.old.compose))
        self.assertEqual(agent['project'], 'p')
        self.assertEqual(provision_updater.conflicting_agents(self.old, self.units), [])

    def test_an_active_conflicting_agent_refuses_the_install(self):
        with patch.object(provision_updater, 'UNIT_ROOT', self.units), patch.object(
            provision_updater.os, 'geteuid', return_value=0
        ), patch.object(
            provision_updater.shutil, 'which', return_value='/bin/systemctl'
        ), patch.object(provision_updater, 'unit_active', return_value=True):
            with self.assertRaises(common.InstallError) as refused:
                provision_updater.provision_docker_agent(self.new)
        self.assertIn(str(self.old.compose), str(refused.exception))


class InstallerTianai(unittest.TestCase):
    def test_a_protected_location_skips_tianai_with_an_explanation(self):
        note = deploy.tianai_skipped(
            {
                'state': 'protected_environment',
                'canonical': '/www/server/panel/x',
                'baota': {'root': '/www/server/panel'},
            }
        )
        self.assertIn('/www/server/panel', note)
        self.assertIn('Tianai is not supported there', note)
        self.assertIn(
            'installed as usual',
            deploy.tianai_skipped({'state': 'unknown', 'reason': 'path-unresolved'}),
        )


if __name__ == '__main__':
    unittest.main()
