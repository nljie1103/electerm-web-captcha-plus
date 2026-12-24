"""Shared, strict Nginx configuration inspection (standard library only).

Installed beside the root helper, so it must stay self-contained.
"""
import fnmatch
import glob
import ipaddress
import os
from pathlib import Path
import re
import stat

# Root helper protocol. The helper refuses a proxy_config.py of another
# protocol, so a half-finished upgrade fails closed.
PROTOCOL=2


class ConfigError(ValueError):
    """A refused configuration, with an optional fixed code (no paths or values).

    detail, when given, names what was refused for the administrator: kind,
    directive (secrets redacted), scope (http, server, location or socket),
    inherited (written above the selected location), file, line, remedy.
    The root helper prints only the code; the installer prints the detail.
    """
    def __init__(self,message,code=None,detail=None):
        super().__init__(message)
        self.code=code
        self.detail=detail

    def __str__(self):
        text=super().__str__();d=self.detail
        if not d:return text
        where=' at '+d['file']+(':'+str(d['line']) if d.get('line') else '') if d.get('file') else ''
        scope=d.get('scope')
        how=(' ('+scope+' level, inherited by the selected location)' if d.get('inherited') else ' ('+scope+' level)') if scope else ''
        return text+': `'+d['directive']+'`'+how+where+'. '+d.get('remedy','')


def require(condition,message,code=None,detail=None):
    if not condition:raise ConfigError(message,code,detail)


# The known installation layouts; any other is 'custom' (config_layout).
SYSTEM_CONFIG=Path('/etc/nginx')
PANEL_CONFIG=Path('/www/server/nginx/conf')
PRIVATE_DIR=Path('/etc/captcha-plus-nginx')
# Terminal repair before v0.7.0 kept its include in one of these directories.
LEGACY_PRIVATE_DIRS=(PRIVATE_DIR,Path('/etc/nginx/captcha-plus-private'))
KEYS=('PLUS_LOGIN_IP_SOURCE','PLUS_TRUSTED_PROXY_IPS','PLUS_TRUSTED_PROXY_TOKEN')
TOKEN_RE=re.compile(r'[a-f0-9]{64}\Z')
DOMAIN_RE=re.compile(r'(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
# Owner every Nginx file and directory must have. Tests substitute their uid.
TRUSTED_UID=0
# Tokenize Nginx syntax with exact byte positions, as ngx_conf_read_token
# does: '#' and quotes are special only at the start of a token, and '${name}'
# is part of one. Unsupported or ambiguous structures fail closed rather than
# being rewritten heuristically.
LEX=re.compile(r'''\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|\$\{|[^\s{};#"'\\])(?:\\.|\$\{|[^\s{;\\])*''',re.S)
LUA_BLOCK=re.compile(r'[a-z_]+_by_lua_block\Z')
LUA_LEX=re.compile(r'''--\[(=*)\[.*?\]\1\]|--[^\n]*|\[(=*)\[.*?\]\2\]|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|[{}]|[^{}"'\[-]+|.''',re.S)

def lua_end(text,pos):
    """The offset after the '}' that closes the Lua block whose code starts at pos."""
    depth=1
    for match in LUA_LEX.finditer(text,pos):
        if match.group()=='{':depth+=1
        elif match.group()=='}':
            depth-=1
            if depth==0:return match.end()
    raise ConfigError('Incomplete Lua block')

def tree(text):
    root=[]; stack=[root]; words=[]; pos=0
    while pos<len(text):
        match=LEX.match(text,pos)
        require(match is not None,'Unsupported Nginx syntax')
        start=pos; pos=match.end(); token=match.group()
        if token.isspace() or token.startswith('#'):continue
        if token in ('{',';'):
            require(bool(words),'Unexpected Nginx delimiter')
            node={'args':[v.strip('"\'') for v,_ in words],'start':words[0][1],'end':pos,'children':[] if token=='{' else None}
            words=[]
            if token=='{' and LUA_BLOCK.match(node['args'][0]):
                # Code, not configuration: Nginx hands it to Lua unread.
                node['end']=pos=lua_end(text,pos)
                stack[-1].append(node)
                continue
            stack[-1].append(node)
            if token=='{':stack.append(node['children'])
        elif token=='}':
            require(len(stack)>1 and not words,'Unexpected Nginx block')
            stack.pop()
        else:words.append((token,start))
    require(len(stack)==1 and not words,'Incomplete Nginx configuration')
    return root

def walk(nodes):
    for node in nodes:
        yield node
        if node['children'] is not None:yield from walk(node['children'])

def directives(node,name):
    return [item for item in (node['children'] or []) if item['args'][0]==name]

def split_dump(text):
    markers=list(re.finditer(r'^# configuration file (/[^:\n]+):[ \t]*\n',text,re.M))
    return {m.group(1):text[m.end():markers[i+1].start() if i+1<len(markers) else len(text)] for i,m in enumerate(markers)}

def config_layout(files, name):
    """(layout, resolved site file) of a loaded configuration file.

    'system' and 'panel' are the two known installations; any other Nginx,
    whose running binary and compiled configuration the helper identifies
    (running_master), is 'custom'. All must be root-owned throughout.
    """
    require(bool(files) and name in files,'Missing active Nginx configuration')
    main=Path(next(iter(files))).resolve()
    config=Path(name).resolve()
    layout={SYSTEM_CONFIG/'nginx.conf':'system',PANEL_CONFIG/'nginx.conf':'panel'}.get(main,'custom')
    root_owned(main)
    root_owned(config)
    return layout,config


# Real-IP restoration (ngx_http_realip_module) decides what $remote_addr,
# and so the proof header, carries. It is judged only where it applies: the
# selected location, its server block and the http level it inherits from.
# Cloudflare's published ranges (https://www.cloudflare.com/ips/, checked
# 2026-12-20). Cloudflare passes client request headers through unchanged and
# sets only CF-Connecting-IP itself, and appends to X-Forwarded-For.
CLOUDFLARE=tuple(ipaddress.ip_network(n) for n in (
    '173.245.48.0/20','103.21.244.0/22','103.22.200.0/22','103.31.4.0/22','141.101.64.0/18',
    '108.162.192.0/18','190.93.240.0/20','188.114.96.0/20','197.234.240.0/22','198.41.128.0/17',
    '162.158.0.0/15','104.16.0.0/13','104.24.0.0/14','172.64.0.0/13','131.0.72.0/22',
    '2400:cb00::/32','2606:4700::/32','2803:f800::/32','2405:b500::/32','2405:8100::/32',
    '2a06:98c0::/29','2c0f:f248::/32'))
# Addresses only this host or its private networks can connect from.
LOCAL_NETS=tuple(ipaddress.ip_network(n) for n in (
    '127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','169.254.0.0/16',
    '::1/128','fc00::/7','fe80::/10'))
ROUTE_LOCATIONS=(['location','/'],['location','^~','/'])
# The address the repair's HTTPS check connects from (forged headers attached);
# the console's proxy probe accepts exactly this client address.
PROBE=ipaddress.ip_address('127.0.0.2')
# Directives a BT/aaPanel proxy location's if blocks may contain: none of them
# changes proxy headers or where the request goes.
SAFE_IF=('set','expires','add_header')
SECRET_RE=re.compile(r'(?i)x-electerm-proxy-token|\b[a-f0-9]{64}\b')


def resolve(files):
    """The http context as Nginx assembles it, includes expanded in place.

    Every node keeps 'file' (where it is written) and its offsets there; an
    include directive stays in place, followed by what it loaded. The main
    file's top level stands in when it has no http block (a one-file
    fixture), and files no include reached count as loaded at http level,
    which can only add checks.
    """
    parsed={};reached=set()
    def load(name,depth):
        require(depth<=32,'Nginx includes nest too deep','nginx-tree-unsupported')
        if name not in parsed:parsed[name]=tree(files[name])
        reached.add(name)
        return expand(parsed[name],name,depth)
    def expand(nodes,name,depth):
        out=[]
        for node in nodes:
            item=dict(node,file=name)
            if node['children'] is not None:item['children']=expand(node['children'],name,depth)
            out.append(item)
            if node['args'][0]=='include' and len(node['args'])==2:
                for target in included(files,node['args'][1]):out.extend(load(target,depth+1))
        return out
    top=load(next(iter(files)),0)
    http=next((n for n in top if n['args']==['http'] and n['children'] is not None),None)
    http=dict(http,children=list(http['children'])) if http else {'args':['http'],'children':top}
    for name in files:
        if name not in reached:http['children']+=load(name,0)
    return http


def shown(node):
    """A directive as the administrator may see it: never a proof token."""
    text=' '.join(node['args'])
    return node['args'][0]+' <redacted>' if SECRET_RE.search(text) else text


def refuse(files,message,node,scope,kind,remedy,inherited=False):
    raise ConfigError(message,'nginx-real-ip-unsafe' if kind.startswith(('real-ip','proxy-protocol')) else 'nginx-route-unsupported',{
        'kind':kind,'directive':shown(node),'scope':scope,'inherited':inherited,
        'file':node.get('file'),'line':files[node['file']].count('\n',0,node['start'])+1 if node.get('file') in files else None,
        'remedy':remedy})


def trust_kind(value):
    """How far a set_real_ip_from entry reaches: local, cloudflare, proxy, broad or any."""
    if value.startswith('unix:'):return 'local'
    try:net=ipaddress.ip_network(value,strict=False)
    except ValueError:return None
    if net.prefixlen==0:return 'any'
    if any(net.version==n.version and net.subnet_of(n) for n in LOCAL_NETS):return 'local'
    if any(net.version==n.version and net.subnet_of(n) for n in CLOUDFLARE):return 'cloudflare'
    return 'proxy' if net.prefixlen>=(24 if net.version==4 else 48) else 'broad'


def effective(chain,name):
    """(scope, nodes) of the innermost level of chain that sets `name` (Nginx inheritance)."""
    for scope,block in chain:
        found=directives(block,name)
        if found:return scope,found
    return None,[]


def real_ip(files,chain):
    """What real-IP restoration does for the selected location; refuses what a client could forge.

    Returns None (none: $remote_addr is the connected peer) or
    {'header', 'recursive', 'trusted': {kind: count}, 'scope'}.
    """
    for scope,block in chain:
        for node in directives(block,'proxy_set_header_inherit'):
            refuse(files,'Header inheritance is changed for the selected location',node,scope,'inherit-changed',
                   'remove it from the scopes of this site, or configure the proxy proof manually',scope!='location')
    scope,froms=effective(chain,'set_real_ip_from')
    if not froms:return None
    inherited=scope!='location'
    trusted={}
    for node in froms:
        kind=trust_kind(node['args'][1]) if len(node['args'])==2 else None
        if kind in (None,'any','broad'):
            refuse(files,'Real-IP restoration trusts addresses that anyone could connect from',node,scope,'real-ip-trust-broad',
                   'trust only your CDN\'s published ranges (for Cloudflare, https://www.cloudflare.com/ips/), '
                   'your load balancers\' exact addresses or local proxies',inherited)
        if kind=='local' and not node['args'][1].startswith('unix:') and PROBE in ipaddress.ip_network(node['args'][1],strict=False):
            refuse(files,'Real-IP restoration trusts the address the repair verifies from',node,scope,'real-ip-trusts-probe',
                   'trust your local proxies by exact address (for example set_real_ip_from 127.0.0.1;) instead of a whole range',inherited)
        trusted[kind]=trusted.get(kind,0)+1
    hscope,headers=effective(chain,'real_ip_header')
    header=headers[-1]['args'][1].lower() if headers and len(headers[-1]['args'])==2 else 'x-real-ip'
    rscope,recursion=effective(chain,'real_ip_recursive')
    recursive=bool(recursion) and recursion[-1]['args'][1:]==['on']
    if 'cloudflare' in trusted:
        # Through Cloudflare a client controls every header except
        # CF-Connecting-IP and the last X-Forwarded-For address.
        if header=='x-forwarded-for' and recursive:
            refuse(files,'Recursive X-Forwarded-For from Cloudflare can be forged through Cloudflare itself',recursion[-1],rscope,
                   'real-ip-recursive-cdn','use real_ip_header CF-Connecting-IP (or real_ip_recursive off)',rscope!='location')
        if header not in ('cf-connecting-ip','x-forwarded-for','proxy_protocol'):
            node=headers[-1] if headers else froms[0]
            refuse(files,'Cloudflare passes this header from the client unchanged',node,hscope or scope,'real-ip-header-forgeable',
                   'use real_ip_header CF-Connecting-IP for Cloudflare'+('' if headers else ' (without real_ip_header Nginx reads X-Real-IP)'),
                   (hscope or scope)!='location')
    return {'header':header,'recursive':recursive,'trusted':trusted,'scope':scope}


def listen_socket(arg):
    """(address, port) of a listen argument as Nginx groups listening sockets."""
    arg=arg.lower()
    if arg.startswith('unix:'):return None
    if arg.isdecimal():return ('*',arg)
    if arg.startswith('[') and arg.endswith(']'):return (arg,'80')
    host,colon,port=arg.rpartition(':')
    if not colon or not port.isdecimal() or (host.startswith('[')!=host.endswith(']')):return (arg,'80')
    return ('*' if host in ('*','0.0.0.0') else host,port)


def proxy_protocol(files,http,sockets,restored):
    """Whether Nginx expects PROXY protocol on the site's TLS sockets.

    The parameter applies to every server on the same address and port, so a
    vhost elsewhere in the configuration can set it for this site; vhosts on
    other sockets do not matter. Without real-IP restoration from the PROXY
    header every visitor would have the load balancer's address, so that is
    refused.
    """
    for server in http['children']:
        if server['args']!=['server'] or server['children'] is None:continue
        for node in directives(server,'listen'):
            if len(node['args'])>=2 and 'proxy_protocol' in node['args'][2:] and listen_socket(node['args'][1]) in sockets:
                if not restored or restored['header']!='proxy_protocol':
                    refuse(files,'This site\'s HTTPS socket receives connections through PROXY protocol, but the visitor address in it is not used',node,'socket','proxy-protocol-socket',
                           'add real_ip_header proxy_protocol; and set_real_ip_from with the exact address of your load balancer to this site')
                return True
    return False


def check_location(files,chain,location):
    # Files the location includes (Debian's proxy_params, for example) are
    # expanded in place by resolve() and judged like the location itself.
    for node in directives(location,'include'):
        if len(node['args'])!=2 or not GLOB_CHARS.search(node['args'][1]) and not included(files,node['args'][1]):
            refuse(files,'The proxy location includes a file that is not part of the running configuration',node,'location','location-include',
                   'correct the include, or write its directives into the location')
    for node in location['children']:
        if node['children'] is not None and not (node['args'][0]=='if' and all(c['children'] is None and c['args'][0] in SAFE_IF for c in node['children'])):
            refuse(files,'A nested block in the proxy location could change the forwarded headers',node,'location','nested-block',
                   'move it out of location /, or configure the proxy proof manually')
    headers=directives(location,'proxy_set_header')
    if not headers:
        for scope,block in chain[1:]:
            for node in directives(block,'proxy_set_header'):
                refuse(files,'The proxy location inherits its headers; a header added there would end that inheritance',node,scope,
                       'headers-inherited','copy the inherited proxy_set_header lines into location / and run the repair again',True)
        refuse(files,'The proxy location sets no proxy_set_header',location,'location','headers-missing',
               'add at least proxy_set_header Host $host; to location / and run the repair again')
    for node in headers:
        if len(node['args'])>1 and node['args'][1].lower() in ('x-electerm-client-ip','x-electerm-proxy-token'):
            refuse(files,'The proxy location already sets a proxy proof header',node,'location','proof-exists',
                   'remove the manually added X-Electerm-* lines, or keep the manual configuration')


def tls_sockets(http):
    """{(address, port): [(server block, listen node)]} of every socket Nginx serves TLS on.

    In configuration order. As in Nginx, the ssl parameter belongs to the
    socket: one server block that sets it (or the older `ssl on`) sets it for
    every block on the same address and port. QUIC sockets are UDP and unix
    sockets have no visitor address; neither is listed.
    """
    sockets,tls={},set()
    for server in http['children']:
        if server['args']!=['server'] or server['children'] is None:continue
        legacy=any(d['args'][1:]==['on'] for d in directives(server,'ssl'))
        for node in directives(server,'listen'):
            if len(node['args'])<2 or 'quic' in node['args'][2:]:continue
            where=listen_socket(node['args'][1])
            if where is None:continue
            sockets.setdefault(where,[]).append((server,node))
            if legacy or 'ssl' in node['args'][2:]:tls.add(where)
    return {where:servers for where,servers in sockets.items() if where in tls}


def server_for(servers,domain):
    """(server block, how, ignored blocks) Nginx uses for `domain` on one socket.

    Its documented order: the exact name, the longest leading wildcard, the
    longest trailing wildcard, the first matching regular expression, then the
    default server. A name repeated on the same socket is ignored with a
    warning ("conflicting server name"): the first block keeps it. how is
    'exact', 'wildcard', 'regex' (a regular expression is present and was not
    evaluated, so the answer is unknown and the block is None) or 'default'.
    """
    exact,leading,trailing,regex=[],{},{},False
    for server,_ in servers:
        for name in (n.lower() for d in directives(server,'server_name') for n in d['args'][1:]):
            if name.startswith('~'):regex=True
            elif name in (domain,'.'+domain):exact.append(server)
            elif name.startswith(('*.','.')) and domain.endswith(name.lstrip('*')):leading.setdefault(len(name.lstrip('*')),[]).append(server)
            elif name.endswith('.*') and domain.startswith(name[:-1]):trailing.setdefault(len(name),[]).append(server)
    for how,found in (('exact',exact),('wildcard',leading.get(max(leading,default=0))),('wildcard',trailing.get(max(trailing,default=0)))):
        if found:
            unique=[s for i,s in enumerate(found) if not any(s is e for e in found[:i])]
            return unique[0],how,unique[1:]
    if regex:return None,'regex',[]
    default=[s for s,node in servers if {'default_server','default'}&set(node['args'][2:])]
    return (default or [servers[0][0]])[0],'default',[]


def backends(http,port):
    """Every proxy_pass value that reaches the loopback port and nothing else.

    An upstream counts when all its servers are that address, so keepalive
    settings can be used.
    """
    hosts=[f'127.0.0.1:{port}',f'localhost:{port}']
    for block in http['children']:
        if block['args'][0]=='upstream' and len(block['args'])==2 and block['children'] is not None:
            servers=directives(block,'server')
            if servers and all(len(d['args'])>1 and d['args'][1] in hosts[:2] for d in servers):hosts.append(block['args'][1])
    return {'http://'+host+end for host in hosts for end in ('','/')}


def proxied_locations(server,targets):
    """[(location, proxy_pass)] of a server block's `location /` that proxies to one of targets."""
    found=[]
    for location in directives(server,'location'):
        if location['args'] not in ROUTE_LOCATIONS:continue
        passes=directives(location,'proxy_pass')
        if len(passes)==1 and len(passes[0]['args'])==2 and passes[0]['args'][1] in targets:found.append((location,passes[0]))
    return found


def line_of(files,node):
    return files[node['file']].count('\n',0,node['start'])+1 if node.get('file') in files else None


def place(files,node):
    """'file:line' of a directive, for a message."""
    return str(node.get('file'))+':'+str(line_of(files,node))


def name_node(server,domain):
    """The server_name directive that names domain, else the server block."""
    return next((d for d in directives(server,'server_name') if domain in [n.lower().lstrip('.') for n in d['args'][1:]]),server)


def candidate_hostnames(files,port):
    """Exact hostnames whose HTTPS server block proxies location / to the loopback port, sorted.

    Proposals only: analyze_route still judges each one, including one whose
    server block Nginx ignores.
    """
    http=resolve(files);targets=backends(http,port);names=set()
    for servers in tls_sockets(http).values():
        for server,_ in servers:
            if proxied_locations(server,targets):
                names.update(n.lower() for d in directives(server,'server_name') for n in d['args'][1:] if DOMAIN_RE.fullmatch(n.lower()))
    return sorted(names)


def analyze_route(files,domain,port):
    """Where visitors of `domain` reach the loopback port over HTTPS, judged in its own scope.

    Follows Nginx's own selection: on each TLS socket, the server block that
    answers for the name; there, `location /` with a proxy_pass to the port.
    Other sites matter only where they share a socket and answer for the same
    name. Returns {'name','offset'} (file and offset right after the first
    route's proxy_pass), 'routes' (all of them: the site may have a server
    block per address), 'real_ip' (what real-IP restoration applies, None if
    none), 'target' (address, port and PROXY protocol for the end-to-end
    check) and 'ignored' (server blocks for the same name Nginx ignores).
    """
    require(DOMAIN_RE.fullmatch(domain),'Specify an exact public hostname (without scheme or port)')
    http=resolve(files);targets=backends(http,port);sockets=tls_sockets(http)
    answers={where:server_for(servers,domain) for where,servers in sockets.items()}
    named={w:a for w,a in answers.items() if a[1]!='default'}
    # Where no server block names the domain, only a deliberate catch-all
    # (server_name _ or none) counts, never a site of another name that
    # happens to be the default.
    considered=named or {w:a for w,a in answers.items() if not any(DOMAIN_RE.fullmatch(n.lower()) for d in directives(a[0],'server_name') for n in d['args'][1:])}
    found=[(where,server,location,passed) for where,(server,_,_) in considered.items() if server
           for location,passed in proxied_locations(server,targets)]
    if not found:route_missing(files,domain,port,targets,considered)
    for _,server,_,_ in found:
        both=proxied_locations(server,targets)
        if len(both)>1:
            raise ConfigError('This server block proxies to the service in more than one location /','nginx-route-unsupported',{
                'kind':'route-ambiguous','directive':'proxy_pass http://127.0.0.1:'+str(port),'scope':None,'inherited':False,
                'file':', '.join(place(files,passed) for _,passed in both),'line':None,'remedy':'keep exactly one location / for this site'})
    restored=protocol=None
    routes=[]
    for where,server,location,passed in found:
        chain=[('location',location),('server',server),('http',http)]
        check_location(files,chain,location)
        real=real_ip(files,chain)
        expects=proxy_protocol(files,http,{where},real)
        if not routes:restored,protocol=real,expects
        if (passed['file'],passed['end']) not in routes:routes.append((passed['file'],passed['end']))
    ignored=[place(files,name_node(s,domain)) for _,(_,_,rest) in considered.items() for s in rest]
    target=check_target([w for w,*_ in found],set(sockets),protocol)
    require(target is not None,'This site is served over IPv6 only, which the end-to-end check cannot reach','nginx-route-missing',{
        'kind':'route-ipv6-only','directive':'listen','scope':None,'inherited':False,'file':place(files,found[0][1]),'line':None,
        'remedy':'add an IPv4 listen (listen 443 ssl;) to this server block'})
    return {'name':routes[0][0],'offset':routes[0][1],'routes':routes,'real_ip':restored,'target':target,'ignored':list(dict.fromkeys(ignored))}


def check_target(serving,sockets,protocol):
    """{'address','port','proxy_protocol'}: where a local connection reaches the route.

    A listen on one address is reached there. A wildcard listen is reached
    on any loopback address that has no listen of its own. None: only IPv6.
    """
    for address,port in serving:
        if address=='*':
            address=next(a for a in ['127.0.0.1']+['127.0.0.'+str(n) for n in range(3,40)] if (a,port) not in sockets)
        elif address.startswith('['):continue
        return {'address':address,'port':int(port),'proxy_protocol':bool(protocol)}
    return None


def route_missing(files,domain,port,targets,considered):
    """Refuse a domain without a usable route, saying which of the reasons it is."""
    wanted='proxy_pass http://127.0.0.1:'+str(port)
    for server,_,ignored in considered.values():
        ours=next((s for s in ignored if proxied_locations(s,targets)),None)
        if ours:
            mine,first=name_node(ours,domain),name_node(server,domain)
            raise ConfigError('Nginx ignores this server block: an earlier one has the same server_name on the same address and port','nginx-route-shadowed',{
                'kind':'route-shadowed','directive':shown(mine) if mine is not ours else 'server_name '+domain,'scope':None,'inherited':False,'file':place(files,first)+' > '+place(files,mine),'line':None,
                'remedy':'visitors get the first server block, not the one that proxies to this service. Remove '+domain+' from the server_name that should not have it (first '
                         +place(files,first)+', ignored '+place(files,mine)+'), then run this again'})
    if any(how=='regex' for _,how,_ in considered.values()):
        raise ConfigError('Only a regular expression server_name could match this domain','nginx-route-missing',{
            'kind':'route-regex','directive':'server_name ~...','scope':None,'inherited':False,'file':None,'line':None,
            'remedy':'write '+domain+' into the server_name of the HTTPS server block that proxies to this service'})
    selected=[place(files,name_node(s,domain)) for s,how,_ in considered.values() if s and how!='default']
    raise ConfigError('No HTTPS location / proxies this domain to the loopback port','nginx-route-missing',{
        'kind':'route-missing','directive':wanted,'scope':None,'inherited':False,'file':', '.join(dict.fromkeys(selected)) or None,'line':None,
        'remedy':'the site needs an HTTPS server block (listen 443 ssl) whose location / proxies to http://127.0.0.1:'+str(port)})


def locate_route(files,domain,port):
    """(file, offset after proxy_pass) of the first route analyze_route accepts."""
    route=analyze_route(files,domain,port)
    return route['name'],route['offset']


def included(files,pattern):
    """Names in a verified dump that one include pattern loaded, in dump order.

    Relative patterns are relative to the main configuration's directory, as
    in Nginx; a wildcard matches within one path component (glob).
    """
    main=next(iter(files))
    if not pattern.startswith('/'):pattern=main.rsplit('/',1)[0]+'/'+pattern
    if not GLOB_CHARS.search(pattern):return [pattern] if pattern in files else []
    parts=pattern.split('/')
    return [name for name in files if name.count('/')==len(parts)-1
            and all(fnmatch.fnmatchcase(a,b) and not (a.startswith('.') and not b.startswith('.')) for a,b in zip(name.split('/'),parts))]


def private_header(token):
    require(TOKEN_RE.fullmatch(token),'Invalid private proxy proof')
    return 'proxy_set_header X-Electerm-Client-IP $remote_addr;\nproxy_set_header X-Electerm-Proxy-Token '+token+';\n'

def include_line(path):
    """The exact text repair inserts after proxy_pass, and revoke removes."""
    return '\n        include '+str(path)+'; # Electerm Web CAPTCHA Plus\n'

def root_owned(path):
    require(path.is_absolute(),'Relative Nginx path','nginx-tree-untrusted')
    for p in (path,*path.parents):
        st=p.stat()
        require(st.st_uid==TRUSTED_UID and not st.st_mode&0o022,'Nginx configuration must be root-owned and not writable by other users','nginx-tree-untrusted',{
            'kind':'tree-untrusted','directive':str(p),'scope':None,'inherited':False,'file':str(path),'line':None,
            'remedy':'Nginx reads this file as root, so only root may change it: sudo chown root '+str(p)+' && sudo chmod go-w '+str(p)})


# Include-tree preflight (before Nginx parses anything as root) --------------

GLOB_CHARS=re.compile(r'[*?\[]')
MAX_TREE_BYTES=16*1024*1024


def nginx_paths(version_output):
    """(prefix, main configuration) compiled into Nginx, from `nginx -V`.

    The running master's own -p and -c, if any, go first (master_options).
    """
    def option(name):
        found=re.findall(r'(?:^|\s)--'+name+r'=(\S+)',version_output)
        require(len(found)<=1,'Ambiguous Nginx build options','nginx-unavailable')
        return found[0] if found else None
    prefix=option('prefix') or '/usr/local/nginx'
    require(prefix.startswith('/'),'Relative Nginx prefix','nginx-unavailable')
    prefix=prefix.rstrip('/')+'/'
    conf=option('conf-path') or 'conf/nginx.conf'
    if not conf.startswith('/'):conf=prefix+conf
    return prefix,conf


def trusted_path(name):
    """The path, every directory above it and whatever it resolves to are root-owned."""
    path=Path(name)
    try:
        require(path.is_absolute(),'Relative Nginx path','nginx-tree-untrusted')
        root_owned(path)
        root_owned(path.resolve(strict=True))
    except OSError as exc:
        raise ConfigError('Nginx path unavailable','nginx-tree-untrusted') from exc


def trusted_directory(name):
    """Nobody but root can add files below the nearest existing directory."""
    path=Path(name)
    while not path.exists() and path!=path.parent:path=path.parent
    trusted_path(str(path))


def read_trusted(name):
    trusted_path(name)
    resolved=Path(name).resolve(strict=True)
    try:
        fd=os.open(resolved,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    except OSError as exc:
        raise ConfigError('Nginx file unavailable','nginx-tree-untrusted') from exc
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_uid==TRUSTED_UID and not s.st_mode&0o022 and s.st_size<=MAX_TREE_BYTES,
                'Nginx file is not a private regular file','nginx-tree-untrusted')
        return f.read(MAX_TREE_BYTES+1)


def include_closure(conf,prefix):
    """Every file `nginx -T` loads from `conf`, in dump order, verified first.

    Each file and every directory above it (and above its resolved target)
    must be root-owned and not group- or other-writable before it is read,
    so nothing a non-root user can change reaches a root Nginx parse. Code
    loaded at configuration time (modules, Lua files and search paths) is
    held to the same rule; embedded Perl is refused. Returns {name: bytes}
    with names spelled as Nginx prints them.
    """
    conf_prefix=conf.rsplit('/',1)[0]+'/'
    files={}
    total=[0]

    def code(target):
        trusted_path(target if target.startswith('/') else prefix+target)

    def load(name):
        require('\n' not in name and ':\n' not in name,'Unsupported Nginx file name','nginx-tree-untrusted')
        if name in files:return
        data=read_trusted(name)
        total[0]+=len(data)
        require(total[0]<=MAX_TREE_BYTES,'Nginx configuration too large','nginx-tree-untrusted')
        files[name]=data
        try:nodes=tree(data.decode('utf-8','surrogateescape'))
        except ConfigError as exc:
            raise ConfigError('Unsupported Nginx syntax','nginx-tree-unsupported') from exc
        for node in walk(nodes):
            args=node['args'];kind=args[0]
            if kind=='include':
                require(len(args)==2,'Unsupported include','nginx-tree-unsupported')
                pattern=args[1] if args[1].startswith('/') else conf_prefix+args[1]
                if GLOB_CHARS.search(pattern):
                    # Every directory a wildcard can match in: nobody else may
                    # add a file (or a directory) there before Nginx looks.
                    parts=pattern.split('/')
                    for depth in range(1,len(parts)):
                        if not GLOB_CHARS.search('/'.join(parts[:depth+1])):continue
                        for base in glob.glob('/'.join(parts[:depth]) or '/'):
                            if Path(base).is_dir():trusted_directory(base)
                    base=pattern[:GLOB_CHARS.search(pattern).start()].rsplit('/',1)[0] or '/'
                    trusted_directory(base)
                    for match in sorted(glob.glob(pattern)):load(match)
                else:load(pattern)
            elif kind=='load_module' or kind.endswith('_by_lua_file'):
                require(len(args)>=2,'Unsupported module directive','nginx-tree-unsupported')
                code(args[-1])
            elif kind in ('lua_package_path','lua_package_cpath'):
                require(len(args)==2,'Unsupported Lua search path','nginx-tree-unsupported')
                for template in args[1].replace('${prefix}',prefix).replace('$prefix',prefix).split(';'):
                    if not template:continue
                    require(template.startswith('/'),'Relative Lua search path','nginx-tree-unsupported')
                    trusted_directory(template.split('?',1)[0].rsplit('/',1)[0] or '/')
            elif kind in ('perl_modules','perl_require'):
                raise ConfigError('Embedded Perl requires manual review','nginx-tree-unsupported')

    load(conf)
    return files


def verify_dump(dump,files):
    """`nginx -T` output must be exactly the verified files, byte for byte.

    The dump is consumed sequentially by known lengths, so a configuration
    comment that imitates a '# configuration file' marker cannot split it.
    """
    pos=0
    seen=set()
    heads={name:b'# configuration file '+os.fsencode(name)+b':\n' for name in files}
    while pos<len(dump):
        for name,data in files.items():
            head=heads[name]
            if dump.startswith(head,pos) and dump.startswith(data+b'\n',pos+len(head)):
                pos+=len(head)+len(data)+1
                seen.add(name)
                break
        else:
            raise ConfigError('Nginx loaded configuration that was not verified','nginx-tree-untrusted')
    require(seen==set(files),'Nginx did not load the verified configuration','nginx-tree-untrusted')


# The running Nginx master ---------------------------------------------------
# systemd tracks a native nginx.service by its main PID. A unit it generates
# from an init script (the BT/aaPanel /etc/init.d/nginx, "LSB: starts the
# nginx web server") has no main PID: its master is then identified as the
# only root Nginx master in the unit's control group, which systemd itself
# maintains. A master outside nginx.service (restarted by the panel, started
# by hand, or run by another unit such as openresty.service) is accepted only
# on the evidence daemon_master checks.

UNIT_CGROUP=re.compile(r'/(?:[A-Za-z0-9_.@-]+/)*nginx\.service\Z')
MASTER_TITLE=b'nginx: master process '


def process(pid,proc=Path('/proc')):
    """Root ownership, parent, start time and title of a process; None once it is gone."""
    base=Path(proc)/str(pid)
    try:
        status=(base/'status').read_text()
        raw=(base/'stat').read_text()
        title=(base/'cmdline').read_bytes().split(b'\0',1)[0]
    except OSError:return None
    uids=re.search(r'^Uid:\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$',status,re.M)
    fields=raw[raw.rindex(')')+2:].split()
    return {'root':bool(uids) and set(uids.groups())=={'0'},'ppid':int(fields[1]),'start':int(fields[19]),'title':title}


def unit_processes(cgroup,root=Path('/sys/fs/cgroup')):
    """PIDs systemd accounts to nginx.service (cgroup v2, else the v1 systemd hierarchy)."""
    # A unit with no process left has no control group (ControlGroup is empty).
    if cgroup=='':return set()
    require(UNIT_CGROUP.fullmatch(cgroup) is not None and '/../' not in cgroup+'/','Unexpected nginx.service control group','nginx-unavailable')
    for base in (Path(root),Path(root)/'systemd'):
        try:return {int(v) for v in (base/cgroup.lstrip('/')/'cgroup.procs').read_text().split()}
        except (OSError,ValueError):continue
    return set()


def select_master(main_pid,members,proc=Path('/proc')):
    """(pid, process, 'main' or 'unit') of the Nginx master running nginx.service."""
    def master(pid):
        found=process(pid,proc)
        return found if found and found['root'] and found['title'].startswith(MASTER_TITLE) else None
    if main_pid>0:
        found=master(main_pid)
        require(found is not None,'nginx.service main process is not a root Nginx master','nginx-unavailable')
        return main_pid,found,'main'
    masters=[(pid,found) for pid,found in ((pid,master(pid)) for pid in sorted(members)) if found]
    require(masters,'nginx.service reports no main process and its control group holds no Nginx master; '
            'Nginx appears to have been started outside systemd (restart it once with: sudo systemctl restart nginx)','nginx-unavailable')
    require(len(masters)==1,'nginx.service runs more than one Nginx master','nginx-unavailable')
    return masters[0][0],masters[0][1],'unit'


def same_system(pid,proc=Path('/proc')):
    """The process shares this mount and PID namespace and root directory: not in a container or chroot."""
    base=Path(proc)/str(pid);me=Path(proc)/'self'
    try:
        if any(os.readlink(base/'ns'/ns)!=os.readlink(me/'ns'/ns) for ns in ('mnt','pid')):return False
        there,here=os.stat(base/'root'),os.stat(me/'root')
    except OSError:return False
    return (there.st_dev,there.st_ino)==(here.st_dev,here.st_ino)


def runs_file(pid,binary,proc=Path('/proc')):
    """The process executes this very file (same device and inode), not merely a file of that name."""
    try:exe,want=os.stat(Path(proc)/str(pid)/'exe'),os.stat(binary)
    except OSError:return False
    return (exe.st_dev,exe.st_ino)==(want.st_dev,want.st_ino)


def daemon_master(binary,proc=Path('/proc')):
    """(pid, process, 'daemon') of the root Nginx master running `binary` outside nginx.service.

    The evidence does not depend on who started it: the authorized binary,
    owned by root with every directory above it; a root daemon (parent PID 1)
    in this mount and PID namespace, so not one in a container, whose
    executable is that very file; and exactly one such master on the system.
    PID files, unit files and init scripts are not consulted.
    """
    trusted_path(str(binary))
    found=[]
    for entry in Path(proc).iterdir():
        if not entry.name.isdecimal():continue
        pid=int(entry.name);candidate=process(pid,proc)
        if (candidate and candidate['root'] and candidate['ppid']==1 and candidate['title'].startswith(MASTER_TITLE)
                and runs_file(pid,binary,proc) and same_system(pid,proc)):
            found.append((pid,candidate))
    require(found,'No root Nginx master running '+str(binary)+' in this system was found','nginx-unavailable')
    require(len(found)==1,'More than one Nginx master is running '+str(binary),'nginx-unavailable')
    return (*found[0],'daemon')


def master_options(title,prefix,conf):
    """(prefix, conf, options) a running master uses, from its title (its command line).

    options are its own -p and -c, to be repeated for nginx -T and -t so that
    those read the configuration that is running. Whatever they name must
    still be root-owned throughout (include_closure).
    """
    words=title[len(MASTER_TITLE):].decode('utf-8','surrogateescape').split()
    options={}
    index=1
    while index<len(words):
        word=words[index]
        # The rest belongs to -g and may hold any text.
        if word.startswith('-g'):break
        if word[:2] in ('-p','-c'):
            value=word[2:] or (words[index+1] if index+1<len(words) else '')
            if not word[2:]:index+=1
            require(value and word[:2] not in options,'Unreadable Nginx start options','nginx-unavailable')
            options[word[:2]]=value
        index+=1
    if '-p' in options:
        require(options['-p'].startswith('/'),'Nginx runs with a relative prefix','nginx-unavailable')
        prefix=options['-p'].rstrip('/')+'/'
    if '-c' in options:conf=options['-c'] if options['-c'].startswith('/') else prefix+options['-c']
    return prefix,os.path.normpath(conf),[v for key in ('-p','-c') if key in options for v in (key,options[key])]
