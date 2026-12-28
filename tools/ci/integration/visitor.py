"""One HTTPS request to a local Nginx as a chosen visitor.

visitor.py DOMAIN ADDRESS PORT METHOD PATH [--from IP] [--proxy CLIENT_IP]
           [--header 'Name: value']... [--data JSON]

--from binds the connection to a loopback address, which is the visitor
Nginx sees; --proxy sends a PROXY protocol header first, as a load balancer
would. The certificate is not checked. Prints the HTTP status.
"""

import argparse
import http.client
import socket
import ssl

p = argparse.ArgumentParser()
for name in ('domain', 'address', 'port', 'method', 'path'):
    p.add_argument(name)
p.add_argument('--from', dest='source', default='127.0.0.1')
p.add_argument('--proxy')
p.add_argument('--header', action='append', default=[])
p.add_argument('--data')
a = p.parse_args()

context = ssl.create_default_context()
context.minimum_version = ssl.TLSVersion.TLSv1_2
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
raw = socket.create_connection((a.address, int(a.port)), 10, (a.source, 0))
if a.proxy:
    raw.sendall(f'PROXY TCP4 {a.proxy} {a.address} 40000 {a.port}\r\n'.encode())
connection = http.client.HTTPSConnection(a.domain, timeout=10)
connection.sock = context.wrap_socket(raw, server_hostname=a.domain)
headers = {'Origin': f'https://{a.domain}', 'Content-Type': 'application/json'}
headers.update(h.split(': ', 1) for h in a.header)
connection.request(a.method, a.path, a.data, headers)
print(connection.getresponse().status)
