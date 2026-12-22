"""Nginx route analysis for the proxy repair: the selected site's own scope.

Synthetic BT/aaPanel-style and standard layouts only (example domains,
documentation addresses, Cloudflare's published ranges).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config as pc
from proxy_repair import nginx_route

MAIN = '/www/server/nginx/conf/nginx.conf'
VHOSTS = '/www/server/panel/vhost/nginx'
SITE = VHOSTS + '/electerm.example.com.conf'
OTHER = VHOSTS + '/other.example.org.conf'
TCP = VHOSTS + '/tcp.example.net.conf'
PROXY = VHOSTS + '/proxy/electerm.example.com/0a1b2c3d.conf'
CLOUDFLARE = '/www/server/nginx/conf/cloudflare.conf'

MAIN_TEXT = """user www www;
events { worker_connections 1024; }
http {
    include mime.types;
    #include cloudflare.conf;
    map $http_upgrade $connection_upgrade { default upgrade; '' close; }
    include /www/server/panel/vhost/nginx/*.conf;
}
"""
CF_TEXT = """# Cloudflare: restore the visitor address (real_ip_header below)
set_real_ip_from 173.245.48.0/20;
set_real_ip_from 103.21.244.0/22;
set_real_ip_from 2400:cb00::/32;
real_ip_header CF-Connecting-IP;
"""
SITE_TEXT = """server {
    listen 80;
    listen 443 ssl http2;
    server_name electerm.example.com;
    ssl_certificate /www/server/panel/vhost/cert/electerm.example.com/fullchain.pem;
    #PROXY-START/
    include /www/server/panel/vhost/nginx/proxy/electerm.example.com/*.conf;
    #PROXY-END/
}
"""
PROXY_TEXT = """location ^~ /
{
    proxy_pass http://127.0.0.1:5577;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_http_version 1.1;
}
"""
# Another site on the same backend, with its own real-IP and PROXY protocol
# listener on a separate socket: neither concerns electerm.example.com.
OTHER_TEXT = """server {
    listen 443 ssl;
    server_name other.example.org;
    set_real_ip_from 0.0.0.0/0;
    real_ip_header X-Forwarded-For;
    real_ip_recursive on;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host $host;
    }
}
"""
TCP_TEXT = """server {
    listen 8443 ssl proxy_protocol;
    server_name tcp.example.net;
    set_real_ip_from 192.0.2.10;
    real_ip_header proxy_protocol;
    location / { proxy_pass http://127.0.0.1:5577; proxy_set_header Host $host; }
}
"""


def layout(
    main=MAIN_TEXT,
    site=SITE_TEXT,
    proxy=PROXY_TEXT,
    cloudflare=None,
    other=OTHER_TEXT,
    tcp=TCP_TEXT,
):
    files = {MAIN: main, '/www/server/nginx/conf/mime.types': 'types { text/html html; }\n'}
    if cloudflare is not None:
        files[CLOUDFLARE] = cloudflare
        files[MAIN] = main.replace('#include cloudflare.conf;', 'include cloudflare.conf;')
    files[OTHER] = other
    files[SITE] = site
    files[TCP] = tcp
    files[PROXY] = proxy
    return files


def refusal(files, domain='electerm.example.com'):
    try:
        pc.analyze_route(files, domain, 5577)
    except pc.ConfigError as exc:
        return exc
    raise AssertionError('the route was accepted')


class RouteTests(unittest.TestCase):
    def test_bt_layout_with_unrelated_real_ip_and_proxy_protocol_sites(self):
        files = layout()
        route = pc.analyze_route(files, 'electerm.example.com', 5577)
        self.assertEqual(route['name'], PROXY)
        self.assertTrue(
            files[PROXY][: route['offset']].endswith('proxy_pass http://127.0.0.1:5577;')
        )
        self.assertIsNone(route['real_ip'])

    def test_comments_naming_real_ip_directives_do_not_count(self):
        files = layout(
            site=SITE_TEXT.replace(
                '#PROXY-END/', '# real_ip_header CF-Connecting-IP; proxy_protocol\n    #PROXY-END/'
            )
        )
        self.assertEqual(pc.analyze_route(files, 'electerm.example.com', 5577)['name'], PROXY)

    def test_cloudflare_restoration_inherited_from_http_is_accepted(self):
        files = layout(cloudflare=CF_TEXT)
        route = pc.analyze_route(files, 'electerm.example.com', 5577)
        self.assertEqual(
            route['real_ip'],
            {
                'header': 'cf-connecting-ip',
                'recursive': False,
                'trusted': {'cloudflare': 3},
                'scope': 'http',
            },
        )

    def test_cloudflare_restoration_in_the_server_block(self):
        site = SITE_TEXT.replace('#PROXY-START/', CF_TEXT + '    #PROXY-START/')
        route = pc.analyze_route(layout(site=site), 'electerm.example.com', 5577)
        self.assertEqual(route['real_ip']['scope'], 'server')

    def test_cloudflare_with_x_forwarded_for_only_without_recursion(self):
        xff = CF_TEXT.replace('CF-Connecting-IP', 'X-Forwarded-For')
        self.assertEqual(
            pc.analyze_route(layout(cloudflare=xff), 'electerm.example.com', 5577)['real_ip'][
                'header'
            ],
            'x-forwarded-for',
        )
        exc = refusal(layout(cloudflare=xff + 'real_ip_recursive on;\n'))
        self.assertEqual(exc.detail['kind'], 'real-ip-recursive-cdn')
        self.assertEqual((exc.detail['file'], exc.detail['line']), (CLOUDFLARE, 6))
        self.assertTrue(exc.detail['inherited'])

    def test_headers_cloudflare_passes_through_are_refused(self):
        for header in ('X-Real-IP', 'True-Client-IP', 'X-Client-IP'):
            with self.subTest(header=header):
                exc = refusal(layout(cloudflare=CF_TEXT.replace('CF-Connecting-IP', header)))
                self.assertEqual(exc.detail['kind'], 'real-ip-header-forgeable')
                self.assertEqual(exc.detail['directive'], 'real_ip_header ' + header)
        # Without real_ip_header Nginx reads X-Real-IP.
        exc = refusal(layout(cloudflare=CF_TEXT.replace('real_ip_header CF-Connecting-IP;\n', '')))
        self.assertEqual(exc.detail['kind'], 'real-ip-header-forgeable')
        self.assertIn('X-Real-IP', exc.detail['remedy'])

    def test_trusting_everyone_is_refused_with_its_location(self):
        for value in ('0.0.0.0/0', '::/0', '203.0.113.0/8', 'proxy.example.com'):
            with self.subTest(value=value):
                cf = f'set_real_ip_from {value};\nreal_ip_header X-Forwarded-For;\n'
                exc = refusal(layout(cloudflare=cf))
                self.assertEqual(exc.detail['kind'], 'real-ip-trust-broad')
                self.assertEqual(exc.detail['directive'], 'set_real_ip_from ' + value)
                self.assertEqual(exc.detail['scope'], 'http')
                self.assertEqual((exc.detail['file'], exc.detail['line']), (CLOUDFLARE, 1))

    def test_local_and_exact_proxies_are_trusted_as_configured(self):
        cf = 'set_real_ip_from 127.0.0.1;\nset_real_ip_from 203.0.113.10;\nset_real_ip_from unix:;\nreal_ip_header X-Real-IP;\n'
        self.assertEqual(
            pc.analyze_route(layout(cloudflare=cf), 'electerm.example.com', 5577)['real_ip'][
                'trusted'
            ],
            {'local': 2, 'proxy': 1},
        )

    def test_trusting_the_probe_address_is_refused(self):
        for value in ('127.0.0.0/8', '127.0.0.2'):
            with self.subTest(value=value):
                exc = refusal(
                    layout(
                        cloudflare=f'set_real_ip_from {value};\nreal_ip_header X-Forwarded-For;\n'
                    )
                )
                self.assertEqual(exc.detail['kind'], 'real-ip-trusts-probe')

    def test_the_innermost_level_replaces_inherited_trust(self):
        # Nginx merges set_real_ip_from per level: the location's list replaces
        # the http level's, so the broad http list does not apply here.
        cf = 'set_real_ip_from 0.0.0.0/0;\nreal_ip_header X-Forwarded-For;\n'
        proxy = PROXY_TEXT.replace(
            'proxy_http_version 1.1;', 'proxy_http_version 1.1;\n    set_real_ip_from 127.0.0.1;'
        )
        route = pc.analyze_route(layout(cloudflare=cf, proxy=proxy), 'electerm.example.com', 5577)
        self.assertEqual(route['real_ip']['scope'], 'location')
        self.assertEqual(route['real_ip']['header'], 'x-forwarded-for')

    def test_proxy_protocol_on_the_sites_own_socket_is_refused(self):
        # Another vhost sets proxy_protocol for every server on *:443.
        other = OTHER_TEXT.replace('listen 443 ssl;', 'listen 443 ssl proxy_protocol;')
        exc = refusal(layout(other=other))
        self.assertEqual(exc.detail['kind'], 'proxy-protocol-socket')
        self.assertEqual((exc.detail['file'], exc.detail['line']), (OTHER, 2))
        # On another address of the same port it is a different socket.
        other = OTHER_TEXT.replace('listen 443 ssl;', 'listen 192.0.2.10:443 ssl proxy_protocol;')
        pc.analyze_route(layout(other=other), 'electerm.example.com', 5577)

    def test_listening_sockets_group_like_nginx(self):
        for a, b in (('443', '*:443'), ('0.0.0.0:443', '443'), ('[::]:443', '[::]:443')):
            self.assertEqual(pc.listen_socket(a), pc.listen_socket(b))
        self.assertNotEqual(pc.listen_socket('[::]:443'), pc.listen_socket('443'))
        self.assertNotEqual(pc.listen_socket('192.0.2.10:443'), pc.listen_socket('443'))
        self.assertIsNone(pc.listen_socket('unix:/run/nginx.sock'))

    def test_several_https_sites_on_one_backend_each_resolve(self):
        files = layout()
        # other.example.org trusts 0.0.0.0/0 for itself: refused for itself only.
        self.assertEqual(refusal(files, 'other.example.org').detail['kind'], 'real-ip-trust-broad')
        self.assertEqual(pc.analyze_route(files, 'electerm.example.com', 5577)['name'], PROXY)

    def test_inherited_headers_are_named(self):
        proxy = 'location ^~ / { proxy_pass http://127.0.0.1:5577; proxy_http_version 1.1; }\n'
        site = SITE_TEXT.replace('#PROXY-START/', 'proxy_set_header Host $host;\n    #PROXY-START/')
        exc = refusal(layout(site=site, proxy=proxy))
        self.assertEqual(exc.detail['kind'], 'headers-inherited')
        self.assertEqual(
            (exc.detail['file'], exc.detail['scope'], exc.detail['inherited']),
            (SITE, 'server', True),
        )
        exc = refusal(layout(proxy=proxy))
        self.assertEqual(exc.detail['kind'], 'headers-missing')

    def test_existing_proof_header_is_redacted(self):
        token = 'f' * 64
        proxy = PROXY_TEXT.replace(
            'proxy_http_version 1.1;', f'proxy_set_header X-Electerm-Proxy-Token {token};'
        )
        exc = refusal(layout(proxy=proxy))
        self.assertEqual(exc.detail['kind'], 'proof-exists')
        self.assertNotIn(token, str(exc))
        self.assertNotIn(token, nginx_route.describe(exc, 'en'))
        self.assertEqual(exc.detail['directive'], 'proxy_set_header <redacted>')

    def test_ambiguous_route_lists_the_candidates(self):
        site = SITE_TEXT.replace(
            '#PROXY-END/',
            '#PROXY-END/\n    location / { proxy_pass http://127.0.0.1:5577; proxy_set_header Host $host; }',
        )
        exc = refusal(layout(site=site))
        self.assertEqual(exc.detail['kind'], 'route-ambiguous')
        self.assertIn(PROXY + ':3', exc.detail['file'])
        self.assertIn(SITE + ':', exc.detail['file'])

    def test_explanations_in_both_languages(self):
        exc = refusal(layout(cloudflare='set_real_ip_from 0.0.0.0/0;\n'))
        en = nginx_route.describe(exc, 'en')
        zh = nginx_route.describe(exc, 'zh')
        self.assertIn('Directive: `set_real_ip_from 0.0.0.0/0`', en)
        self.assertIn(CLOUDFLARE + ' line 1 (http level, inherited by the selected location)', en)
        self.assertIn('第 1 行（http 级，被所选 location 继承）', zh)
        self.assertNotIn('Directive', zh)
        self.assertIn('Remedy:', en)
        both = nginx_route.describe(exc, None)
        self.assertIn('处理：', both)
        self.assertIn('Remedy:', both)

    def test_existing_strict_checks_still_apply(self):
        for proxy in (
            PROXY_TEXT.replace('proxy_http_version 1.1;', 'include extra.conf;'),
            PROXY_TEXT.replace('proxy_http_version 1.1;', 'location /x { }'),
            PROXY_TEXT.replace(
                'proxy_pass http://127.0.0.1:5577;',
                'proxy_pass http://127.0.0.1:5577;\n    proxy_pass http://127.0.0.1:9;',
            ),
        ):
            with self.subTest(proxy=proxy):
                with self.assertRaises(pc.ConfigError):
                    pc.analyze_route(layout(proxy=proxy), 'electerm.example.com', 5577)
        with self.assertRaises(pc.ConfigError):
            pc.analyze_route(layout(), 'missing.example.com', 5577)


if __name__ == '__main__':
    unittest.main()
