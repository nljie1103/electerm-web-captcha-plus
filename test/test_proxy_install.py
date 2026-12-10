import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import repair_proxy as p
import install as m

VHOST='''server {
    listen 443 ssl;
    server_name electerm.example;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
'''
class ProxyRepairTests(unittest.TestCase):
    def test_exact_tls_proxy_location(self):
        files={'/etc/nginx/sites-enabled/electerm':VHOST}
        name,offset=p.locate_route(files,'electerm.example',5577)
        self.assertEqual(name,next(iter(files)))
        self.assertTrue(VHOST[:offset].endswith('proxy_pass http://127.0.0.1:5577;'))
        updated=VHOST[:offset]+'\n include /etc/nginx/captcha-plus-private/fixture.conf;'+VHOST[offset:]
        self.assertEqual(len(list(p.walk(p.tree(updated)))),8)
    def test_rejects_ambiguous_or_advanced_proxy_topologies(self):
        for text in (VHOST+VHOST,VHOST.replace('listen 443 ssl','listen 80'),VHOST.replace('127.0.0.1','0.0.0.0'),VHOST.replace('proxy_set_header Host $host;','include headers.conf;'),VHOST.replace('proxy_set_header Host $host;','').replace('proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;',''), 'set_real_ip_from 0.0.0.0/0;\n'+VHOST):
            with self.subTest(text=text),self.assertRaises(m.InstallError):p.locate_route({'/etc/nginx/test':text},'electerm.example',5577)
        with self.assertRaises(m.InstallError):p.locate_route({'/etc/nginx/test':VHOST},'other.example',5577)
    def test_env_edit_preserves_unrelated_values_and_private_header(self):
        def parse(text):
            return dict(line.split('=',1) for line in text.splitlines() if '=' in line and not line.lstrip().startswith('#'))
        original='HOST=127.0.0.1\nSERVER_PASS=fixture\nPLUS_LOGIN_IP_SOURCE=disabled\n'
        token='a'*64
        values=dict(zip(p.KEYS,('trusted-proxy','127.0.0.1',token)))
        text=p.edit_env(original,values,parse)
        self.assertEqual(parse(text),{**parse(original),**values})
        self.assertEqual(text.count('PLUS_LOGIN_IP_SOURCE='),1)
        self.assertIn('X-Electerm-Client-IP $remote_addr;',p.private_header(token))
        self.assertIn('X-Electerm-Proxy-Token '+token+';',p.private_header(token))
        with self.assertRaises(m.InstallError):p.private_header('invalid')
    def test_dump_parser_preserves_original_content(self):
        data='# configuration file /etc/nginx/nginx.conf:\n\nhttp {}\n\n# configuration file /etc/nginx/sites-enabled/electerm:\n'+VHOST
        files=p.split_dump(data)
        self.assertEqual(files['/etc/nginx/sites-enabled/electerm'],VHOST)
        self.assertTrue(files['/etc/nginx/nginx.conf'].startswith('\nhttp'))
