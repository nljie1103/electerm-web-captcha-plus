"""Shared, strict Nginx configuration inspection (standard library only).

Installed beside the root helper, so it must stay self-contained.
"""
import glob
import os
from pathlib import Path
import re
import stat

# Root helper protocol. The helper refuses a proxy_config.py of another
# protocol, so a half-finished upgrade fails closed.
PROTOCOL=2


class ConfigError(ValueError):
    """A refused configuration, with an optional fixed code (no paths or values)."""
    def __init__(self,message,code=None):
        super().__init__(message)
        self.code=code


def require(condition,message,code=None):
    if not condition:raise ConfigError(message,code)


# Only recognized installation layouts from the live nginx -T dump.
SYSTEM_CONFIG=Path('/etc/nginx')
PANEL_CONFIG=Path('/www/server/nginx/conf')
PANEL_VHOST=Path('/www/server/panel/vhost/nginx')
PRIVATE_DIR=Path('/etc/captcha-plus-nginx')
# Terminal repair before v0.7.0 kept its include in one of these directories.
LEGACY_PRIVATE_DIRS=(PRIVATE_DIR,Path('/etc/nginx/captcha-plus-private'))
KEYS=('PLUS_LOGIN_IP_SOURCE','PLUS_TRUSTED_PROXY_IPS','PLUS_TRUSTED_PROXY_TOKEN')
TOKEN_RE=re.compile(r'[a-f0-9]{64}\Z')
DOMAIN_RE=re.compile(r'(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z')
# Owner every Nginx file and directory must have. Tests substitute their uid.
TRUSTED_UID=0
# Tokenize common Nginx syntax with exact byte positions. Unsupported or
# ambiguous structures fail closed rather than being rewritten heuristically.
# As in Nginx, '#' starts a comment only at the start of a token.
LEX=re.compile(r'''\s+|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[{};]|(?:\\.|[^\s{};#"'])(?:\\.|[^\s{};"'])*''')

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
        raise ConfigError('Unsupported Nginx main configuration: '+str(main),'nginx-site-changed')
    require(any(root in config.parents for root in roots),
                    'Active vhost is outside the recognized Nginx configuration roots','nginx-site-changed')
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
                        'Custom upstream/real-IP configuration requires manual review','nginx-site-changed')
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
                require(not any(n['children'] is not None for n in location['children']),'Nested proxy locations require manual review','nginx-site-changed')
                require(not directives(location,'include'),'Proxy location includes require manual review','nginx-site-changed')
                headers=directives(location,'proxy_set_header')
                require(bool(headers),'Proxy location inherits headers; configure manually to preserve inheritance','nginx-site-changed')
                require(not any(len(n['args'])>1 and n['args'][1].lower() in ('x-electerm-client-ip','x-electerm-proxy-token') for n in headers),'Existing proxy proof headers require manual review','nginx-site-changed')
                candidates.append((path,passes[0]['end']))
    require(len(candidates)==1,'Cannot uniquely identify a direct Nginx location / for this domain and loopback port','nginx-site-changed')
    return candidates[0]

def private_header(token):
    require(TOKEN_RE.fullmatch(token),'Invalid private proxy proof')
    return 'proxy_set_header X-Electerm-Client-IP $remote_addr;\nproxy_set_header X-Electerm-Proxy-Token '+token+';\n'

def include_line(path):
    """The exact text repair inserts after proxy_pass, and revoke removes."""
    return '\n        include '+str(path)+'; # Electerm Web CAPTCHA Plus\n'

def root_owned(path):
    require(path.is_absolute() and all(p.stat().st_uid==TRUSTED_UID and not p.stat().st_mode&0o022 for p in (path,*path.parents)),'Nginx configuration must be root-owned and not writable by other users','nginx-tree-untrusted')


# Include-tree preflight (before Nginx parses anything as root) --------------

GLOB_CHARS=re.compile(r'[*?\[]')
MAX_TREE_BYTES=16*1024*1024


def nginx_paths(version_output):
    """(prefix, main configuration) compiled into Nginx, from `nginx -V`.

    The helper refuses units with -c or -p, so these are the paths the
    running service and `nginx -T` both use.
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
                    base=pattern.rsplit('/',1)[0] or '/'
                    require(not GLOB_CHARS.search(base),'Wildcard include directories require manual review','nginx-tree-unsupported')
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
