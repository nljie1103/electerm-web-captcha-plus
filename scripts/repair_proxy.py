"""Host-only repair of a simple local Nginx route; never trust a browser header."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile

import install as manager
from quick_install import systemd_candidates
from provision_updater import properties, unit_matches_host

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
        manager.require(match.start()==pos,'Unsupported Nginx syntax')
        pos=match.end(); token=match.group()
        if token.isspace() or token.startswith('#'):continue
        if token in ('{',';'):
            manager.require(bool(words),'Unexpected Nginx delimiter')
            node={'args':[v.strip('"\'') for v,_ in words],'start':words[0][1],'end':pos,'children':[] if token=='{' else None}
            stack[-1].append(node);words=[]
            if token=='{':stack.append(node['children'])
        elif token=='}':
            manager.require(len(stack)>1 and not words,'Unexpected Nginx block')
            stack.pop()
        else:words.append((token,match.start()))
    manager.require(pos==len(text) and len(stack)==1 and not words,'Incomplete Nginx configuration')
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
    manager.require(bool(files) and name in files,'Missing active Nginx configuration')
    main=Path(next(iter(files))).resolve()
    config=Path(name).resolve()
    if main==SYSTEM_CONFIG/'nginx.conf':
        roots=(SYSTEM_CONFIG,)
        layout='system'
    elif main==PANEL_CONFIG/'nginx.conf':
        roots=(PANEL_CONFIG,PANEL_VHOST)
        layout='panel'
    else:
        raise manager.InstallError('Unsupported Nginx main configuration: '+str(main))
    manager.require(any(root in config.parents for root in roots),
                    'Active vhost is outside the recognized Nginx configuration roots')
    root_owned(main)
    root_owned(config)
    return layout,config


def locate_route(files,domain,port):
    manager.require(DOMAIN_RE.fullmatch(domain),'Specify an exact public hostname (without scheme or port)')
    # $remote_addr must be the directly connected visitor, not derived from
    # unverified real-IP headers or PROXY protocol. Advanced chains are manual.
    for text in files.values():
        manager.require(not re.search(r'\b(?:set_real_ip_from|real_ip_header|real_ip_recursive|proxy_set_header_inherit)\b',text)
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
                manager.require(not any(n['children'] is not None for n in location['children']),'Nested proxy locations require manual review')
                manager.require(not directives(location,'include'),'Proxy location includes require manual review')
                headers=directives(location,'proxy_set_header')
                manager.require(bool(headers),'Proxy location inherits headers; configure manually to preserve inheritance')
                manager.require(not any(len(n['args'])>1 and n['args'][1].lower() in ('x-electerm-client-ip','x-electerm-proxy-token') for n in headers),'Existing proxy proof headers require manual review')
                candidates.append((path,passes[0]['end']))
    manager.require(len(candidates)==1,'Cannot uniquely identify a direct Nginx location / for this domain and loopback port')
    return candidates[0]

def private_header(token):
    manager.require(TOKEN_RE.fullmatch(token),'Invalid private proxy proof')
    return 'proxy_set_header X-Electerm-Client-IP $remote_addr;\nproxy_set_header X-Electerm-Proxy-Token '+token+';\n'

def edit_env(original,values,parse):
    before=parse(original)
    text=original
    for key,value in values.items():
        text=re.sub(r'(?m)^[ \t]*(?:export[ \t]+)?'+re.escape(key)+r'[ \t]*=[^\r\n]*(?:\r?\n|$)','',text)
    text=text.rstrip('\r\n')+'\n\n# Electerm Web CAPTCHA Plus: authenticated local proxy\n'+''.join(f'{k}={v}\n' for k,v in values.items())
    manager.require(parse(text)=={**before,**values},'Complex .env syntax: refusing to change unrelated values')
    return text

def parse_env(text):
    return json.loads(subprocess.run(['node','-e',"const fs=require('node:fs');console.log(JSON.stringify(require('node:util').parseEnv(fs.readFileSync(0,'utf8'))))"],input=text,text=True,stdout=subprocess.PIPE,check=True).stdout)

def atomic_env(path,text):
    fd,name=tempfile.mkstemp(prefix='.captcha-plus-env-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            f.write(text);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

def root_owned(path):
    manager.require(path.is_absolute() and all(p.stat().st_uid==0 and not p.stat().st_mode&0o022 for p in (path,*path.parents)),'Nginx configuration must be root-owned and not writable by other users')

def repair(args):
    manager.require(os.geteuid()!=0,'Run as the existing deployment user, not root')
    manager.require(args.domain and DOMAIN_RE.fullmatch(args.domain),'Specify --domain your.public.domain')
    host=manager.detect_host(args.host)
    dest=Path(args.extension_dir).expanduser().absolute() if args.extension_dir else host.parent/'electerm-web-captcha-plus-installed'
    manager.require(manager.managed(dest) and tuple(map(int,manager.version(dest).split('.')))>=(0,6,4),'Upgrade the installed extension to v0.6.4 or later first')
    units=systemd_candidates(host)
    unit=args.systemd or (units[0] if len(units)==1 else None)
    manager.require(unit and re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',unit) and not unit.startswith('-'),'Specify the exact --systemd service')
    import pwd
    info=properties(unit)
    manager.require(info.get('User')==pwd.getpwuid(os.getuid()).pw_name and unit_matches_host(info,host),'Host service must match the installer user and source directory')
    envfile=host/'.env'
    manager.require(envfile.is_file() and not envfile.is_symlink() and envfile.stat().st_uid==os.getuid() and not envfile.stat().st_mode&0o022,'Private user-owned .env required')
    original=envfile.read_text()
    manager.require(not any(ord(c)<32 and c not in '\r\n\t' for c in original),'Unsupported .env encoding')
    env=parse_env(original)
    pid=info.get('MainPID','')
    manager.require(pid.isdecimal() and int(pid)>0,'Host service must be running')
    # Actual service overrides must not defeat the repaired .env.
    process={}
    for item in (Path('/proc')/pid/'environ').read_bytes().split(b'\0'):
        k,sep,v=item.partition(b'=')
        if sep and k in [x.encode() for x in (*KEYS,'HOST','PORT','BASE_PATH','PUBLIC_ORIGIN')]:process[k.decode()]=v.decode()
    effective={**env,**process}
    manager.require(effective.get('HOST')=='127.0.0.1','Automatic repair requires HOST=127.0.0.1; do not expose the backend directly')
    manager.require(not (effective.get('BASE_PATH') or '').strip('/'),'Automatic repair currently supports root-path deployments only')
    manager.require(effective.get('PUBLIC_ORIGIN','') in ('','https://'+args.domain),'Domain does not match configured PUBLIC_ORIGIN')
    manager.require(not any(k in process for k in KEYS),'Systemd overrides the IP source; configure those settings manually')
    manager.require(effective.get(KEYS[0],'disabled') in ('','disabled') and not effective.get(KEYS[2]),'IP source already configured; review the existing proxy rather than replacing its trust')
    manager.require(effective.get('ENABLE_IP_WHITELIST','0') not in ('1','true'),'Disable existing whitelist before changing the IP source')
    port=int(effective.get('PORT') or '5577')
    manager.require(1<=port<=65535,'Invalid listener port')
    manager.require(shutil.which('curl'),'curl is required to verify the actual HTTPS proxy route')
    nginx=shutil.which('nginx') or '/usr/sbin/nginx'
    manager.require(Path(nginx).is_file(),'Local Nginx is required')
    nginx=str(Path(nginx).resolve());root_owned(Path(nginx))
    manager.require(subprocess.run(['systemctl','is-active','--quiet','nginx.service']).returncode==0,'A running standard nginx.service is required')
    nginx_unit=manager.run('systemctl','show','nginx.service','-p','ExecStart','--value',capture=True)
    manager.require(not re.search(r'(?<!\S)-(?:c|p)(?:\s|[^\s;])',nginx_unit),'Explicit custom Nginx -c/-p options require manual review')
    with manager.operation_lock(host/'.captcha-plus-install.lock'):
        dump=manager.run('sudo',nginx,'-T',capture=True)
        files=split_dump(dump)
        name,_=locate_route(files,args.domain,port)
        layout,config=config_layout(files,name)
        print('Detected Nginx layout:',layout,'; active site:',config)
        old=manager.run('sudo','cat',config,capture=True)
        manager.require(old.rstrip('\n')==files[name].rstrip('\n'),'Nginx configuration changed during detection')
        _,at=locate_route({str(config):old},args.domain,port)
        identity=hashlib.sha256((str(host)+'\0'+args.domain).encode()).hexdigest()[:16]
        include=PRIVATE_DIR/(identity+'.conf')
        token=secrets.token_hex(32)
        updated=old[:at]+'\n        include '+str(include)+'; # Electerm Web CAPTCHA Plus\n'+old[at:]
        newenv=edit_env(original,dict(zip(KEYS,('trusted-proxy','127.0.0.1',token))),parse_env)
        with open('/dev/tty','r',encoding='utf8') as reader,open('/dev/tty','w',encoding='utf8') as tty:
            tty.write(f'\n匹配 / Matched: {args.domain} -> 127.0.0.1:{port}, {unit}\n'
                      '仅适用于 Nginx 直接接收访客连接（没有 CDN 或其他上游代理）；备份并修改该路由与 .env，短暂重启服务。不自动启用白名单。\n'
                      'Confirm direct visitor-to-Nginx topology, backup and restart? (y/N) [N]: ');tty.flush()
            manager.require(reader.readline().strip().lower() in ('y','yes'),'Cancelled; no changes')
        control=manager.SystemdControl(unit)
        backup=Path(tempfile.mkdtemp(prefix='.captcha-plus-proxy-backup-',dir=host))
        atomic_env(backup/'env',original)
        # Root-only backup path, outside nginx include globs.
        rootbackup=Path('/var/backups')/('captcha-plus-proxy-'+secrets.token_hex(12))
        manager.run('sudo','install','-d','-o','root','-g','root','-m','0700',rootbackup)
        manager.run('sudo','cp','-p','--',config,rootbackup/'nginx.conf')
        print('Backups:',backup,rootbackup)
        root_owned(PRIVATE_DIR.parent)
        # The directory is root-only, so inspect its contents through sudo.
        if PRIVATE_DIR.exists():
            manager.require(not PRIVATE_DIR.is_symlink() and PRIVATE_DIR.stat().st_uid==0 and stat.S_IMODE(PRIVATE_DIR.stat().st_mode)==0o700,'Existing private Nginx directory is not secure')
        else:manager.run('sudo','install','-d','-o','root','-g','root','-m','0700',PRIVATE_DIR)
        manager.require(subprocess.run(['sudo','test','-e',str(include)]).returncode==1 and subprocess.run(['sudo','test','-L',str(include)]).returncode==1,'Existing private proxy file requires manual review')
        st=config.stat()
        def install_config(path):
            manager.run('sudo','install','-o','root','-g',str(st.st_gid),'-m',format(stat.S_IMODE(st.st_mode),'04o'),path,config)
        changed_nginx=False;changed_env=False;restart_attempted=False
        try:
            with tempfile.TemporaryDirectory(prefix='captcha-proxy-') as work:
                candidate=Path(work)/'nginx.conf';candidate.write_text(updated)
                proof=Path(work)/'proof.conf';proof.write_text(private_header(token));proof.chmod(0o600)
                manager.require(manager.run('sudo','cat',config,capture=True)==old and envfile.read_text()==original,'Configuration changed; retry detection')
                manager.run('sudo','install','-o','root','-g','root','-m','0600',proof,include)
                changed_nginx=True
                install_config(candidate)
            manager.run('sudo',nginx,'-t')
            manager.run('sudo','systemctl','reload','nginx.service')
            atomic_env(envfile,newenv);changed_env=True
            restart_attempted=True
            control.command('stop');control.command('start')
            manager.check_source_http(unit,('127.0.0.1',port,''))
            # Verify the real TLS virtual host and the authenticated header
            # path, not merely the existence of config files. Use another
            # loopback address to distinguish the test client from the proxy.
            result=manager.run('curl','--silent','--show-error','--fail','--max-time','10',
                '--noproxy','*','--interface','127.0.0.2','--resolve',args.domain+':443:127.0.0.1',
                '--header','X-Electerm-Client-IP: 203.0.113.254',
                '--header','X-Electerm-Proxy-Token: invalid-probe',
                '--output','/dev/null','--write-out','%{http_code}',
                'https://'+args.domain+'/captcha-settings/proxy-check',capture=True)
            manager.require(result.strip()=='204','Actual HTTPS proxy proof or header overwrite check failed')
        except BaseException:
            print('Repair failed; attempting to restore original configuration.')
            failures=[]
            def recover(fn):
                try:fn()
                except Exception as exc:failures.append(type(exc).__name__)
            if changed_env:recover(lambda:atomic_env(envfile,original))
            if changed_nginx:
                def nginx_restore():
                    manager.run('sudo','cp','-p','--',rootbackup/'nginx.conf',config)
                    manager.run('sudo','rm','-f','--',include)
                    manager.run('sudo',nginx,'-t')
                    manager.run('sudo','systemctl','reload','nginx.service')
                recover(nginx_restore)
            if restart_attempted:
                recover(lambda:control.command('stop'))
                recover(lambda:control.command('start'))
            if failures:print('WARNING: rollback incomplete; use the printed backups before retrying.')
            raise
        print('Proxy repair complete. Refresh Access protection and confirm the displayed IP before adding it to the whitelist.')
