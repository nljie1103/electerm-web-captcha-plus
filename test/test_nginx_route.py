"""Nginx route analysis for the proxy repair: the selected site's own scope.

Synthetic BT/aaPanel-style and standard layouts only (example domains,
documentation addresses, Cloudflare's published ranges).
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import proxy_config as pc
from proxy_repair import nginx_route, repair_plan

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
            # An include of a file Nginx did not load.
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


def server(name, body='', listen='443 ssl', port=5577, headers='proxy_set_header Host $host;'):
    return (
        f'server {{ listen {listen}; server_name {name}; {body}\n'
        f'location / {{ proxy_pass http://127.0.0.1:{port}; {headers} }} }}\n'
    )


def nginx(*sites, http='', **more):
    """/etc/nginx with one file per site, loaded in this order."""
    files = {'/etc/nginx/nginx.conf': 'http { ' + http + ' include conf.d/*.conf; }\n'}
    files.update({f'/etc/nginx/conf.d/{i:02}.conf': text for i, text in enumerate(sites)})
    files.update(more.get('files', {}))
    return files


class EffectiveConfigurationTests(unittest.TestCase):
    """The server block Nginx itself would use, not merely one that names the domain."""

    domain = 'login.example.com'

    def route(self, *sites, domain=None, **kwargs):
        return pc.analyze_route(nginx(*sites, **kwargs), domain or self.domain, 5577)

    def test_unrelated_conflicts_do_not_matter_and_an_ignored_duplicate_is_only_named(self):
        shop = 'server { listen 443 ssl; server_name shop.example; return 204; }\n'
        found = self.route(shop, shop, server(self.domain), server(self.domain))
        self.assertEqual(found['name'], '/etc/nginx/conf.d/02.conf')
        self.assertEqual(found['ignored'], ['/etc/nginx/conf.d/03.conf:1'])

    def test_a_domain_nginx_serves_from_another_site_is_refused_with_both_places(self):
        first = '\n' + server('other.example ' + self.domain, port=9000)
        with self.assertRaises(pc.ConfigError) as caught:
            self.route(first, server(self.domain))
        exc = caught.exception
        self.assertEqual((exc.code, exc.detail['kind']), ('nginx-route-shadowed', 'route-shadowed'))
        text = nginx_route.describe(exc, 'zh') + nginx_route.describe(exc, 'en')
        for part in ('/etc/nginx/conf.d/00.conf:2', '/etc/nginx/conf.d/01.conf:1', self.domain):
            self.assertIn(part, text)
        # The reverse order is no conflict for this site: Nginx uses it.
        self.assertEqual(
            self.route(server(self.domain), first)['name'], '/etc/nginx/conf.d/00.conf'
        )

    def test_names_are_matched_as_nginx_does(self):
        wild, exact = server('*.example.com'), server(self.domain, port=9000)
        with self.assertRaises(pc.ConfigError):
            self.route(wild, exact)
        for name in ('*.example.com', '.example.com', 'login.example.*', '*.com .example.com'):
            self.assertTrue(self.route(server(name)), name)
        with self.assertRaises(pc.ConfigError):
            self.route(server('*.com'), server('*.example.com', port=9000))
        # A regular expression could match before the default server.
        with self.assertRaises(pc.ConfigError) as caught:
            self.route(server('_', listen='443 ssl default_server'), server('~^login', port=1))
        self.assertEqual(caught.exception.detail['kind'], 'route-regex')

    def test_a_catch_all_counts_a_default_site_of_another_name_does_not(self):
        self.assertTrue(self.route(server('_')))
        self.assertTrue(
            self.route(
                server('named.example', port=1), server('_', listen='443 ssl default_server')
            )
        )
        with self.assertRaises(pc.ConfigError):
            self.route(server('named.example'))
        with self.assertRaises(pc.ConfigError):
            self.route(server('named.example', port=1), server('_'))

    def test_the_check_goes_where_nginx_listens_for_the_domain(self):
        local = 'server { listen 127.0.0.1:443 ssl; server_name local.example; return 418; }\n'
        for listen, address, port in (
            ('443 ssl', '127.0.0.3', 443),
            ('192.0.2.5:443 ssl', '192.0.2.5', 443),
            ('8443 ssl', '127.0.0.1', 8443),
        ):
            with self.subTest(listen=listen):
                target = self.route(local, server(self.domain, listen=listen))['target']
                self.assertEqual((target['address'], target['port']), (address, port))
        with self.assertRaises(pc.ConfigError) as caught:
            self.route(server(self.domain, listen='[::]:443 ssl'))
        self.assertEqual(caught.exception.detail['kind'], 'route-ipv6-only')
        both = server(self.domain, 'listen [::]:443 ssl; listen 443 quic;')
        self.assertEqual(self.route(both)['target']['address'], '127.0.0.1')

    def test_one_server_block_per_address_is_two_routes_of_one_domain(self):
        found = self.route(
            server(self.domain, listen='192.0.2.5:443 ssl'),
            server(self.domain, listen='192.0.2.6:443 ssl'),
        )
        self.assertEqual([name[-7:] for name, _ in found['routes']], ['00.conf', '01.conf'])

    def test_tls_belongs_to_the_socket(self):
        # ssl set by another site on the same socket, or by the older directive.
        self.assertTrue(self.route(server('x.example', port=1), server(self.domain, listen='443')))
        self.assertTrue(self.route(server(self.domain, 'ssl on;', listen='443')))
        with self.assertRaises(pc.ConfigError):
            self.route(server(self.domain, listen='443'))

    def test_upstreams_localhost_and_included_headers(self):
        up = 'upstream app { server 127.0.0.1:5577 max_fails=0; keepalive 8; }'
        site = server(self.domain).replace('http://127.0.0.1:5577', 'http://app')
        self.assertTrue(self.route(site, http=up))
        for other in ('server 192.0.2.9:80;', 'server 127.0.0.1:1;'):
            with self.assertRaises(pc.ConfigError):
                self.route(site, http=up.replace('keepalive 8;', other))
        self.assertTrue(self.route(server(self.domain).replace('127.0.0.1', 'localhost')))
        included = server(self.domain, headers='include proxy_params;')
        params = {'/etc/nginx/proxy_params': 'proxy_set_header Host $http_host;\n'}
        self.assertTrue(self.route(included, files=params))
        for bad in ('proxy_set_header X-Electerm-Client-IP 1;', 'location /x { }'):
            with self.assertRaises(pc.ConfigError):
                self.route(
                    included,
                    files={'/etc/nginx/proxy_params': params['/etc/nginx/proxy_params'] + bad},
                )

    def test_proxy_protocol_needs_the_address_it_carries(self):
        listen = '443 ssl proxy_protocol'
        with self.assertRaises(pc.ConfigError) as caught:
            self.route(server(self.domain, listen=listen))
        self.assertEqual(caught.exception.code, 'nginx-real-ip-unsafe')
        real = 'set_real_ip_from 192.0.2.10; real_ip_header proxy_protocol;'
        found = self.route(server(self.domain, real, listen=listen))
        self.assertEqual(
            (found['target']['proxy_protocol'], found['real_ip']['header']),
            (True, 'proxy_protocol'),
        )
        with self.assertRaises(pc.ConfigError):
            self.route(server(self.domain, real.replace('192.0.2.10', '0.0.0.0/0'), listen=listen))

    def test_several_login_domains_are_kept_with_a_recommendation(self):
        notes = []
        plan = SimpleNamespace(note=lambda section, text: notes.append((section, text)))
        repair_plan.recommend_one_domain(plan, ['a.example'])
        repair_plan.recommend_one_domain(plan, None)
        self.assertEqual(notes, [])
        repair_plan.recommend_one_domain(plan, ['a.example', 'b.example'])
        [(section, text)] = notes
        self.assertEqual(section, 'caution')
        for part in ('建议每个部署只使用一个 HTTPS 登录域名', 'all keep working', 'PUBLIC_ORIGIN'):
            self.assertIn(part, text)

    def test_two_deployments_in_one_nginx_are_kept_apart(self):
        files = nginx(
            server('a.example'), server('b.example', port=6677), server('c.example c2.example')
        )
        self.assertEqual(
            pc.candidate_hostnames(files, 5577), ['a.example', 'c.example', 'c2.example']
        )
        self.assertEqual(pc.candidate_hostnames(files, 6677), ['b.example'])


if __name__ == '__main__':
    unittest.main()
