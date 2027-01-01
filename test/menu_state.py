"""A deployment's state as manager/status.py reports it, for the menu tests."""

INSTALLED = {
    'kind': 'docker',
    'path': '/www/server/panel/data/compose/example-project/docker-compose.yaml',
    'method': ('', 'docker'),
    'project': 'example-project',
    'compose_service': 'electerm-web',
    'container': 'electerm-web',
    'container_id': '0123456789ab',
    'unit': None,
    'backend': {'state': 'open', 'bindings': [('127.0.0.1', 15577)], 'port': 5577},
    'system': 'Debian GNU/Linux 12 / AMD64',
    'electerm': '6.8.6',
    'version': '0.14.2',
    'retained': None,
    'service': 'running',
    'extension': 'loaded',
    'registration': 'extension',
    'listener': ('127.0.0.1', 15577, ''),
    'domains': ['a.example', 'b.example'],
    'other_sites': [],
    'recorded_domains': [],
    'nginx': None,
    'tianai': 'sleeping',
    'update': 'authorized',
    'host_service': 'running',
    'service_name': 'captcha-plus-agent-0123456789abcdef.service',
    'repair': 'valid',
    'expires': None,
    'helper': 'current',
    'real_ip': 'verified',
    'verified_at': None,
    'verified_names': [],
    'real_ip_domains': [],
    'last_repair': None,
    'site_files': None,
}


def installed(**changes):
    return {**INSTALLED, **changes}


def fresh(**changes):
    return installed(
        version=None,
        extension=None,
        registration=None,
        tianai='not-installed',
        update='unauthorized',
        host_service='absent',
        service_name=None,
        repair='unauthorized',
        helper='not-installed',
        real_ip='not-configured',
        **changes,
    )
