"""A container started with docker run, recreated with and without CAPTCHA Plus.

A small in-memory Docker stands in for the engine; the real one is used by
tools/ci/integration/docker-standalone.sh.
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from manager import common, compose_registration, docker_host, docker_install, standalone

IMAGE_ID = 'sha256:' + 'a' * 64
IMAGE = 'zxdong262/electerm-web:6.8.6'


class Docker:
    """docker inspect, create, rename, start, stop and rm of one host."""

    def __init__(self):
        self.containers = {}
        self.images = {IMAGE: IMAGE_ID}
        self.next = 0
        self.fail_start = False

    def inspect(self, kind, name):
        if kind == 'image':
            wanted = self.images.get(name, name)
            if wanted not in self.images.values():
                return None
            return {'Id': wanted, 'Config': {'Cmd': ['node'], 'Entrypoint': None, 'User': ''}}
        for info in self.containers.values():
            if name in (info['Id'], info['Name'][1:]):
                return info
        return None

    def add(self, name, body, running=False):
        self.next += 1
        cid = format(self.next, 'x').rjust(64, 'c')
        host = body.pop('HostConfig')
        networks = body.pop('NetworkingConfig')['EndpointsConfig']
        mounts = [
            {
                'Type': m['Type'],
                'Name': m['Source'] if m['Type'] == 'volume' else None,
                'Source': m['Source'],
                'Destination': m['Target'],
            }
            for m in host.get('Mounts') or []
        ]
        for bind in host.get('Binds') or []:
            source, target, *_ = bind.split(':')
            mounts.append(
                {'Type': 'volume', 'Name': source, 'Source': source, 'Destination': target}
            )
        # What Docker fills in: host name, addresses, the alias, an anonymous volume.
        body.setdefault('Hostname', cid[:12])
        for target in body.get('Volumes') or {}:
            if target not in [m['Destination'] for m in mounts]:
                volume = 'anon' + str(self.next)
                mounts.append(
                    {'Type': 'volume', 'Name': volume, 'Source': volume, 'Destination': target}
                )
        self.containers[cid] = {
            'Id': cid,
            'Name': '/' + name,
            'Image': self.images.get(body['Image'], body['Image']),
            'Config': body,
            'HostConfig': host,
            'Mounts': mounts,
            'State': {'Running': running, 'Status': 'running' if running else 'created'},
            'NetworkSettings': {
                'Networks': {
                    n: {
                        **e,
                        'Aliases': [*(e.get('Aliases') or []), cid[:12]],
                        'Gateway': '192.0.2.1',
                        'IPAddress': '192.0.2.7',
                    }
                    for n, e in networks.items()
                }
            },
        }
        return cid

    def engine(self, method, path, body):
        if path.startswith('/containers/create'):
            name = path.partition('name=')[2]
            if self.inspect('container', name):
                raise common.InstallError('Docker: name in use')
            return {'Id': self.add(name, json.loads(json.dumps(body)))}
        network = path.split('/')[2]
        info = self.containers[body['Container']]
        info['NetworkSettings']['Networks'][network] = {
            **body['EndpointConfig'],
            'Gateway': '192.0.2.129',
        }
        return {}

    def run(self, *args, capture=False, **kwargs):
        _, verb, *rest = map(str, args)
        info = next(
            (self.inspect('container', a) for a in rest if self.inspect('container', a)), None
        )
        if verb == 'rename':
            info['Name'] = '/' + rest[1]
        elif verb == 'start':
            if self.fail_start and info['Config'].get('Labels', {}).get(standalone.LABEL):
                raise common.InstallError('start failed')
            info['State'] = {'Running': True, 'Status': 'running'}
        elif verb == 'stop':
            info['State'] = {'Running': False, 'Status': 'exited'}
        elif verb == 'rm':
            del self.containers[info['Id']]
        else:
            raise AssertionError(args)
        return ''


def container(**host):
    return {
        'Image': IMAGE,
        'Env': ['ENABLE_AUTH=1', 'SERVER_PASS=fixture', 'DB_PATH=/home/electerm/data', 'A=b=c'],
        'Cmd': ['node'],
        'Entrypoint': None,
        'User': '',
        'WorkingDir': '/app/electerm-web',
        'Labels': {'owner': 'administrator'},
        'Volumes': {'/anonymous': {}},
        'HostConfig': {
            'NetworkMode': 'front',
            'Binds': ['data:/home/electerm/data'],
            'Mounts': None,
            'Memory': 1024,
            'RestartPolicy': {'Name': 'unless-stopped'},
            'PortBindings': {'5577/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '5577'}]},
            **host,
        },
        'NetworkingConfig': {'EndpointsConfig': {'front': {'Aliases': ['terminal']}}},
    }


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.docker = Docker()
        self.path = Path(work.name) / 'web' / 'container.json'
        for patcher in (
            patch.object(standalone, '_inspect', self.docker.inspect),
            patch.object(standalone, 'engine', self.docker.engine),
            patch.object(common, 'run', self.docker.run),
            patch.object(standalone.time, 'sleep'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.first = self.docker.add('web', container(), running=True)
        self.docker.engine(
            'POST', '/networks/extra/connect', {'Container': self.first, 'EndpointConfig': {}}
        )

    def facts(self):
        """Everything of the container the administrator chose."""
        return standalone.definition(standalone.live('web'))

    def test_the_mounts_are_added_and_removed_and_nothing_else_changes(self):
        before = self.facts()
        self.assertEqual(
            compose_registration.status(self.path, standalone.home_of(self.path)), ('absent', None)
        )
        self.assertTrue(compose_registration.register(self.path, 'electerm-web', None, None, True))
        standalone.up(self.path, wait=True)
        info = standalone.live('web')
        self.assertNotEqual(info['Id'], self.first)
        self.assertEqual(docker_host.registration(info, standalone.home_of(self.path)), 'extension')
        self.assertEqual(docker_host.ownership(info, self.path), 'own')
        self.assertEqual(docker_host.compose_identity(info)['configFiles'], [str(self.path)])
        self.assertEqual(self.facts(), before)
        # The anonymous volume is the same one, now by name; addresses are Docker's.
        self.assertIn('anon1', [m['Name'] for m in info['Mounts']])
        self.assertNotIn('IPAddress', json.dumps(before))
        self.assertEqual(len(self.docker.containers), 1)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertTrue(compose_registration.unregister(self.path, 'electerm-web', None, None))
        standalone.up(self.path)
        info = standalone.live('web')
        self.assertEqual(docker_host.registration(info, standalone.home_of(self.path)), 'base')
        self.assertEqual(
            (self.facts(), info['Config']['Labels']), (before, {'owner': 'administrator'})
        )

    def test_a_container_that_does_not_start_is_replaced_by_the_old_one(self):
        compose_registration.register(self.path, 'electerm-web', None, None, True)
        self.docker.fail_start = True
        with self.assertRaisesRegex(common.InstallError, 'start failed'):
            standalone.up(self.path)
        info = standalone.live('web')
        self.assertEqual((info['Id'], info['State']['Running']), (self.first, True))
        self.assertEqual(len(self.docker.containers), 1)

    def test_an_interrupted_recreation_is_undone_or_finished(self):
        self.docker.run('docker', 'rename', self.first, 'web' + standalone.PREVIOUS)
        self.docker.run('docker', 'stop', self.first)
        half = self.docker.add('web', {**container(), 'Env': []})
        # The plan already describes the container that goes back.
        self.assertEqual(standalone.preflight(self.path)['Id'], self.first)
        self.assertIn('ENABLE_AUTH=1', standalone.load(self.path)['definition']['config']['Env'])
        standalone.recover('web')
        self.assertEqual(standalone.live('web')['Id'], self.first)
        self.assertNotIn(half, self.docker.containers)
        self.docker.run('docker', 'rename', self.first, 'web' + standalone.PREVIOUS)
        done = self.docker.add('web', container(), running=True)
        standalone.recover('web')
        self.assertEqual(list(self.docker.containers), [done])

    def test_a_container_run_again_by_hand_is_adopted_as_it_is(self):
        compose_registration.register(self.path, 'electerm-web', None, None, True)
        standalone.up(self.path)
        self.docker.run('docker', 'rm', 'web')
        again = container(Memory=2048)
        again['Env'].append('NEW=1')
        self.docker.add('web', again)
        standalone.up(self.path)
        info = standalone.live('web')
        self.assertEqual((info['HostConfig']['Memory'], info['Config']['Env'][-1]), (2048, 'NEW=1'))
        self.assertEqual(docker_host.registration(info, standalone.home_of(self.path)), 'extension')

    def test_a_moved_tag_keeps_the_image_that_runs(self):
        compose_registration.register(self.path, 'electerm-web', None, None, True)
        self.docker.images[IMAGE] = 'sha256:' + 'b' * 64
        self.docker.images['kept'] = IMAGE_ID
        standalone.up(self.path)
        self.assertEqual(standalone.live('web')['Image'], IMAGE_ID)

    def test_the_model_reads_like_a_compose_service(self):
        service = standalone.compose_model(self.path)['services'][standalone.SERVICE]
        self.assertEqual(service['image'], IMAGE)
        self.assertEqual(service['environment']['A'], 'b=c')
        self.assertEqual(
            service['volumes'][0],
            {'type': 'volume', 'source': 'data', 'target': '/home/electerm/data'},
        )
        self.assertNotIn('command', service)
        self.docker.containers[self.first]['Config']['Cmd'] = ['sh']
        self.assertEqual(
            standalone.compose_model(self.path)['services'][standalone.SERVICE]['command'], ['sh']
        )

    def test_what_cannot_be_recreated_is_refused(self):
        info = self.docker.containers[self.first]
        self.assertTrue(standalone.preflight(self.path))
        info['HostConfig']['AutoRemove'] = True
        with self.assertRaisesRegex(common.InstallError, '--rm'):
            standalone.preflight(self.path)
        info['HostConfig']['AutoRemove'] = False
        info['Config']['Labels']['com.docker.compose.project'] = 'shop'
        with self.assertRaisesRegex(common.InstallError, 'Compose project'):
            standalone.preflight(self.path)
        with self.assertRaisesRegex(common.InstallError, 'No container'):
            standalone.preflight(self.path.parent.parent / 'gone' / 'container.json')

    def test_records_and_compose_files_are_told_apart(self):
        self.assertEqual(
            standalone.record_path('web'), Path('/opt/electerm-captcha-plus/web/container.json')
        )
        for name in ('../x', '', 'a/b', None):
            with self.assertRaises(common.InstallError):
                standalone.record_path(name)
        self.assertEqual(
            standalone.command('/srv/compose.yaml', 'p'),
            ['docker', 'compose', '-f', '/srv/compose.yaml', '-p', 'p'],
        )
        self.assertTrue(
            standalone.command(self.path)[1].endswith('scripts/standalone-container.py')
        )
        dep = docker_host.Deployment(self.path, 'electerm-web', 'standalone-web')
        self.assertEqual(dep.filters(), ['--filter', 'container=web'])
        self.assertEqual(dep.container()['Id'], self.first)
        self.assertTrue(docker_install.MOUNT)

    def test_the_gateway_of_several_networks_is_the_default_route(self):
        info = self.docker.containers[self.first]
        # 192.0.2.129, little-endian as in /proc/net/route.
        routes = 'Iface Destination Gateway\neth1 000200C0 00000000 1\neth1 00000000 810200C0 3\n'
        self.assertEqual(docker_host.gateway(info, lambda: routes), ('extra', '192.0.2.129'))
        with self.assertRaisesRegex(common.InstallError, 'default gateway'):
            docker_host.gateway(info, lambda: '')
        del info['NetworkSettings']['Networks']['extra']
        self.assertEqual(docker_host.gateway(info), ('front', '192.0.2.1'))


if __name__ == '__main__':
    unittest.main()
