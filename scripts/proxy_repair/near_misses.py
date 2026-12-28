"""Nginx sites that do send visitors to a deployment, in a way the repair does
not handle: without HTTPS, under a regular expression name, or from another
location than /. They are named with the reason and the way out, never
treated as if they did not exist, and never changed.
"""

import proxy_config
from manager import lang

# kind: (what is there, what to do), each (Chinese, English).
KINDS = {
    'http-only': (
        (
            '该站点已转发到本服务，但只有 HTTP，没有 HTTPS 监听',
            'this site proxies to the service over HTTP only; it has no HTTPS listener',
        ),
        (
            '先为该站点启用 HTTPS（在面板中部署证书，或在 server 块中加入 listen 443 ssl; 与证书），再重新运行',
            'enable HTTPS for it first (deploy a certificate in the panel, or add listen 443 ssl; and the certificate to '
            'the server block), then run this again',
        ),
    ),
    'regex-name': (
        (
            '该站点已转发到本服务，但域名只写成正则表达式，无法确定要验证哪个域名',
            'this site proxies to the service, but names its hosts only by a regular expression, so there is no hostname '
            'to verify',
        ),
        (
            '把实际使用的域名直接写入该 server 块的 server_name，再重新运行',
            'write the hostname in use into the server_name of this server block, then run this again',
        ),
    ),
    'subpath': (
        (
            '该站点只把一个子路径转发到本服务；修复器只处理根路径 /',
            'this site proxies only a subpath to the service; the repair handles only the root path /',
        ),
        (
            '为 Electerm Web 使用单独的域名并由 location / 转发，或按安装文档“限制与手动配置”自行添加私有证明',
            'give Electerm Web a hostname of its own with location /, or add the private proof by hand (docs/install.md, '
            'Limits and manual setup)',
        ),
    ),
    'regex-location': (
        (
            '该站点用正则表达式 location 转发到本服务；修复器只处理 location /',
            'this site proxies to the service from a regular expression location; the repair handles only location /',
        ),
        (
            '改用 location / 转发，或按安装文档“限制与手动配置”自行添加私有证明',
            'use location / instead, or add the private proof by hand (docs/install.md, Limits and manual setup)',
        ),
    ),
    'target-path': (
        (
            '该站点转发时在 proxy_pass 中附加了路径，会改写请求地址',
            'this site adds a path to proxy_pass, which rewrites the address of every request',
        ),
        (
            '把 proxy_pass 改为只有地址和端口，再重新运行',
            'reduce proxy_pass to the address and port, then run this again',
        ),
    ),
}


def _locations(node, inside=None):
    """(location, proxy_pass) pairs of a server block, nested ones too."""
    for child in node['children'] or []:
        if child['args'][0] == 'proxy_pass' and len(child['args']) == 2 and inside is not None:
            yield inside, child
        elif child['children'] is not None:
            is_location = child['args'][0] == 'location'
            yield from _locations(child, child if is_location else inside)


def find(files, port):
    """[{'kind', 'names', 'place', 'directive'}]: one entry per site and reason.

    A hostname that the repair can handle elsewhere (the plain HTTP block
    beside an HTTPS one) is not listed.
    """
    http = proxy_config.resolve(files)
    targets = proxy_config.backends(http, port)
    bases = sorted({t.rstrip('/') for t in targets})
    handled = set(proxy_config.candidate_hostnames(files, port))
    secure = [
        server for servers in proxy_config.tls_sockets(http).values() for server, _ in servers
    ]
    out = []
    for server in http['children']:
        if server['args'] != ['server'] or server['children'] is None:
            continue
        given = [
            n
            for d in proxy_config.directives(server, 'server_name')
            for n in d['args'][1:]
            if n not in ('_', '""', "''", '')
        ]
        names = [n.lower() for n in given if proxy_config.DOMAIN_RE.fullmatch(n.lower())]
        if names and set(names) <= handled:
            continue
        for location, passed in _locations(server):
            value = passed['args'][1]
            if not any(value == b or value.startswith(b + '/') for b in bases):
                continue
            where = location['args'][1:]
            if where[:1] and where[0] in ('~', '~*'):
                kind = 'regex-location'
            elif location['args'] not in proxy_config.ROUTE_LOCATIONS:
                kind = 'subpath'
            elif value not in targets:
                kind = 'target-path'
            elif not any(server is s for s in secure):
                kind = 'http-only'
            elif not names and any(n.startswith('~') for n in given):
                kind = 'regex-name'
            else:
                continue
            shown = proxy_config.shown(passed if kind in ('target-path', 'http-only') else location)
            if kind == 'regex-name':
                shown = 'server_name ' + ' '.join(given)
            out.append(
                {
                    'kind': kind,
                    'names': [n for n in names if n not in handled] or given or ['_'],
                    'place': proxy_config.place(files, location),
                    'directive': shown,
                }
            )
    unique = {(m['kind'], tuple(m['names']), m['directive']): m for m in reversed(out)}
    return list(reversed(unique.values()))


SHORT = {
    'http-only': ('仅 HTTP', 'HTTP only'),
    'regex-name': ('正则域名', 'regular expression name'),
    'subpath': ('子路径', 'subpath'),
    'regex-location': ('正则路径', 'regular expression location'),
    'target-path': ('转发地址带路径', 'path in proxy_pass'),
}


def short(ui, miss):
    return ui.t(*SHORT[miss['kind']])


def label(miss):
    return ', '.join(miss['names'])


def brief(miss):
    """One line for a list of sites."""
    return label(miss) + ': ' + lang.t(*KINDS[miss['kind']][0])


def describe(miss):
    """Reason, place and remedy, without the names."""
    (zh, en), (zh_remedy, en_remedy) = KINDS[miss['kind']]
    place, directive = miss['place'], miss['directive']
    return lang.t(
        f'{zh}\n  指令：`{directive}`\n  位置：{place}\n  处理：{zh_remedy}',
        f'{en}\n  Directive: `{directive}`\n  Location: {place}\n  Remedy: {en_remedy}',
    )


def explain(misses):
    """Why no site could be used although some send visitors to the service."""
    return (
        lang.t(
            '有站点转发到此部署，但无法自动修复，未做任何更改：',
            'There are sites in front of this deployment, but none the repair can handle; nothing was changed:',
        )
        + '\n'
        + '\n'.join(f'- {label(m)}: {describe(m)}' for m in misses)
    )
