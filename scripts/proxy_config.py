"""Shared, strict Nginx configuration inspection (standard library only)."""
import os
from pathlib import Path
import re


def require(condition,message):
    if not condition:raise ValueError(message)


# Only recognized installation layouts from the live nginx -T dump.
SYSTEM_CONFIG=Path('/etc/nginx')
PANEL_CONFIG=Path('/www/server/nginx/conf')
PANEL_VHOST=Path('/www/server/panel/vhost/nginx')
PRIVATE_DIR=Path('/etc/captcha-plus-nginx')
KEYS=('PLUS_LOGIN_IP_SOURCE','PLUS_TRUSTED_PROXY_IPS','PLUS_TRUSTED_PROXY_TOKEN')
TOKEN_RE=re.compile(r'[a-f0-9]{64}\Z')
DOMAIN_RE=re.compile(r'(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
# Tokenize common Nginx syntax with exact byte positions. Unsupported or
# ambiguous structures fail closed rather than being rewritten heuristically.
LEX=re.compile(r'''\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|[^\s{};#"'])+''')

def tree(text):
    root=[]; stack=[root]; words=[]; pos=0
    for match in LEX.finditer(text):
        require(match.start()==pos,'Unsupported Nginx syntax')
        pos=match.end(); token=match.group()
        if token.isspace() or token.startswith('#'):continue
        if token in ('{',';'):
            require(bool(words),'Unexpected Nginx delimiter')
            node={'args':[v.strip('"\'') for v,_ in words],'start':words[0][1],'end':pos,'children':[] if token=='{' else None}
            stack[-1].append(node);words=[]
            if token=='{':stack.append(node['children'])
        elif token=='}':
            require(len(stack)>1 and not words,'Unexpected Nginx block')
            stack.pop()
        else:words.append((token,match.start()))
    require(pos==len(text) and len(stack)==1 and not words,'Incomplete Nginx configuration')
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
    # The first nginx -T file is the main configuration. Restrict both the
    # installation root and the resolved vhost, not just the textual path.
    require(bool(files) and name in files,'Missing active Nginx configuration')
    main=Path(next(iter(files))).resolve()
    config=Path(name).resolve()
    if main==SYSTEM_CONFIG/'nginx.conf':
        roots=(SYSTEM_CONFIG,)
        layout='system'
    elif main==PANEL_CONFIG/'nginx.conf':
        roots=(PANEL_CONFIG,PANEL_VHOST)
        layout='panel'
    else:
        raise ValueError('Unsupported Nginx main configuration: '+str(main))
    require(any(root in config.parents for root in roots),
                    'Active vhost is outside the recognized Nginx configuration roots')
    root_owned(main)
    root_owned(config)
    return layout,config


def locate_route(files,domain,port):
    require(DOMAIN_RE.fullmatch(domain),'Specify an exact public hostname (without scheme or port)')
    # $remote_addr must be the directly connected visitor, not derived from
    # unverified real-IP headers or PROXY protocol. Advanced chains are manual.
    for text in files.values():
        require(not re.search(r'\b(?:set_real_ip_from|real_ip_header|real_ip_recursive|proxy_set_header_inherit)\b',text)
                        and not re.search(r'\bproxy_protocol\b',text),
                        'Custom upstream/real-IP configuration requires manual review')
    candidates=[]
    for path,text in files.items():
        if domain not in text or 'server_name' not in text:continue
        for server in walk(tree(text)):
            if server['args']!=['server'] or server['children'] is None:continue
            names=[n for d in directives(server,'server_name') for n in d['args'][1:]]
            if domain not in names:continue
            # The public route must actually be the TLS vhost, not a port-80 redirect.
            if not any(len(d['args'])>=3 and re.fullmatch(r'(?:.*:)?443',d['args'][1]) and 'ssl' in d['args'][2:] for d in directives(server,'listen')):continue
            for location in directives(server,'location'):
                if location['args'] not in (['location','/'],['location','^~','/']):continue
                passes=directives(location,'proxy_pass')
                if len(passes)!=1 or passes[0]['args'][1:] not in ([f'http://127.0.0.1:{port}'],[f'http://127.0.0.1:{port}/']):continue
                require(not any(n['children'] is not None for n in location['children']),'Nested proxy locations require manual review')
                require(not directives(location,'include'),'Proxy location includes require manual review')
                headers=directives(location,'proxy_set_header')
                require(bool(headers),'Proxy location inherits headers; configure manually to preserve inheritance')
                require(not any(len(n['args'])>1 and n['args'][1].lower() in ('x-electerm-client-ip','x-electerm-proxy-token') for n in headers),'Existing proxy proof headers require manual review')
                candidates.append((path,passes[0]['end']))
    require(len(candidates)==1,'Cannot uniquely identify a direct Nginx location / for this domain and loopback port')
    return candidates[0]

def private_header(token):
    require(TOKEN_RE.fullmatch(token),'Invalid private proxy proof')
    return 'proxy_set_header X-Electerm-Client-IP $remote_addr;\nproxy_set_header X-Electerm-Proxy-Token '+token+';\n'

def root_owned(path):
    require(path.is_absolute() and all(p.stat().st_uid==0 and not p.stat().st_mode&0o022 for p in (path,*path.parents)),'Nginx configuration must be root-owned and not writable by other users')
