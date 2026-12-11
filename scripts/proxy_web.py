"""Host-side preparation and execution for the fixed web repair job."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import stat
import subprocess
import tempfile
from urllib.parse import urlsplit

import install as manager
from job_errors import CODES, JobError, failing_as
from repair_proxy import parse_env,edit_env,remove_env,atomic_env
from proxy_config import DOMAIN_RE,KEYS,TOKEN_RE,PROTOCOL,root_owned,split_dump,locate_route,config_layout,tree,walk,directives
from provision_updater import properties,unit_matches_host,settings_path

ROOT=Path('/usr/local/lib/captcha-plus-proxy')
# Passwordless operations of the deployment user. revoke is deliberately
# absent: only the administrator's own sudo can remove the repair.
ACTIONS=('check','status','apply','rollback','commit')
V1_ACTIONS=('check','apply','rollback','commit')
MARK='# Managed by Electerm Web CAPTCHA Plus fixed proxy repair'
# Installed in this order, so a partial upgrade never pairs a protocol 2
# helper with a protocol 1 module (the helper refuses that combination).
HELPER_FILES=(('proxy_config.py','scripts/proxy_config.py','0644'),('helper','scripts/proxy-root.py','0755'))
# SHA-256 -> protocol of every helper file a release installed. Files of the
# current PROTOCOL keep working; older ones are replaced only with the
# administrator's consent in the terminal; anything unlisted needs a person.
# tools/check-release.py requires every released file to be listed here.
RELEASED_HELPERS={
    'helper':{
        'a501961b9a4494b34c2ade13766aa623c5a554028716c8cac76c0d1247119950':1,  # v0.6.6, v0.6.7
    },
    'proxy_config.py':{
        'bf7a1eb30bc8fa40b1332ed9c1864538a2da66c50601c5ac32c4e68c90cc594e':1,  # v0.6.6, v0.6.7
    },
}
USABLE=('current','compatible')
JOURNAL='proxy-repair-journal.json'
HELPER_CODE=re.compile(r'Proxy helper failed: ([a-z-]+)\s*\Z')


class HelperFailed(manager.InstallError):
    """The root helper refused or failed, with its fixed code."""


def sha256(data):
    return hashlib.sha256(data if isinstance(data,bytes) else data.encode()).hexdigest()


def policy_for(helper):
    return Path('/etc/sudoers.d')/('zz-captcha-plus-proxy-'+helper.parent.name)


def helper_state(helper):
    """State of the installed helper files.

    'current': this release's files. 'compatible': released files of the
    same protocol, usable as they are. 'upgradable': released files of an
    older protocol (needs one terminal re-authorization). 'unknown': files
    no release installed, or missing (needs a person).
    """
    protocols=[]
    for name,src,_ in HELPER_FILES:
        try:installed,bundled=sha256((helper.parent/name).read_bytes()),sha256((manager.ROOT/src).read_bytes())
        except OSError:return 'unknown'
        protocols.append('bundled' if installed==bundled else RELEASED_HELPERS[name].get(installed))
    if all(v=='bundled' for v in protocols):return 'current'
    if None in protocols:return 'unknown'
    if all(v in ('bundled',PROTOCOL) for v in protocols):return 'compatible'
    return 'upgradable'

def identity(host,unit):
    return hashlib.sha256((str(host)+'\0'+unit).encode()).hexdigest()[:16]

def helper_for(host,unit):
    return ROOT/identity(host,unit)/'helper'

def rule(user,helper,actions=ACTIONS):
    manager.require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*',user) and re.fullmatch(r'/usr/local/lib/captcha-plus-proxy/[a-f0-9]{16}/helper',str(helper)),'Invalid repair authorization')
    return MARK+'\n'+user+' ALL=(root) NOPASSWD: '+', '.join(str(helper)+' '+a for a in actions)+'\n'

def live_env(host,unit):
    info=properties(unit)
    manager.require(info.get('User')==pwd.getpwuid(os.getuid()).pw_name and unit_matches_host(info,host),'Host service does not match deployment user')
    path=host/'.env'
    manager.require(path.is_file() and not path.is_symlink() and path.stat().st_uid==os.getuid() and not path.stat().st_mode&0o022,'Private user-owned .env required')
    text=path.read_text()
    env=parse_env(text)
    pid=info.get('MainPID','')
    manager.require(pid.isdecimal() and int(pid)>0,'Electerm must be running')
    process={}
    for part in (Path('/proc')/pid/'environ').read_bytes().split(b'\0'):
        k,sep,v=part.partition(b'=')
        if sep and k in [n.encode() for n in (*KEYS,'HOST','PORT','BASE_PATH','PUBLIC_ORIGIN')]:process[k.decode()]=v.decode()
    manager.require(not any(k in process for k in KEYS),'Service-level IP overrides require manual review')
    effective={**env,**process}
    manager.require(effective.get('HOST')=='127.0.0.1' and not (effective.get('BASE_PATH') or '').strip('/'),'Loopback root-path source deployment required')
    port=int(effective.get('PORT') or '5577')
    manager.require(1<=port<=65535,'Invalid listener port')
    return path,text,effective,port

def verify_domain(domain,env):
    manager.require(isinstance(domain,str) and DOMAIN_RE.fullmatch(domain),'Specify the public HTTPS hostname')
    manager.require(env.get('PUBLIC_ORIGIN','') in ('','https://'+domain),'Hostname differs from PUBLIC_ORIGIN')

def helper_call(helper,action,admin=False):
    """Run one fixed helper operation; return its output or raise HelperFailed(code).

    The deployment user's calls use a fresh, noninteractive sudo (no cached
    password, no tty, no environment or arbitrary arguments). admin=True is
    the administrator's own sudo, used only for revoke.
    """
    manager.require(action in (ACTIONS+('revoke',) if admin else ACTIONS),'Invalid repair action')
    root_owned(helper)
    manager.require(helper.resolve()==helper,'Invalid helper path')
    command=['/usr/bin/sudo','--',str(helper),action] if admin else ['/usr/bin/sudo','-k','-n','--',str(helper),action]
    result=subprocess.run(command,stdin=None if admin else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=300)
    if result.returncode:
        match=HELPER_CODE.search(result.stderr)
        # No helper message means sudo itself refused: the grant is missing.
        code=(match.group(1) if match.group(1) in CODES else 'helper-failed') if match else 'repair-not-authorized'
        raise HelperFailed('Web repair helper: '+code,code)
    return result.stdout

def fixed_sudo(helper,action):
    return helper_call(helper,action)

def helper_status(helper):
    status=json.loads(helper_call(helper,'status'))
    manager.require(set(status)=={'protocol','pending'} and status['protocol']==2 and isinstance(status['pending'],bool),'Unexpected helper status')
    return status

def read_plan(settings):
    path=settings/'proxy-repair.json'
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        manager.require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and s.st_nlink==1 and not s.st_mode&0o077 and s.st_size<=4096,'Invalid private repair plan')
        p=json.loads(f.read(4097))
    manager.require(set(p)=={'domain','port','token'} and DOMAIN_RE.fullmatch(p['domain']) and TOKEN_RE.fullmatch(p['token']) and type(p['port']) is int and 1<=p['port']<=65535,'Invalid private repair plan')
    return p

class RepairSkipped(Exception):
    """The administrator chose not to authorize web repair now."""


def nginx_binary():
    """Binary of the running nginx.service master.

    /proc/<pid>/exe of a root process is unreadable to the deployment user
    (Path.resolve would silently return the link itself), so it is read with
    the administrator's sudo, exactly as the root helper later checks it.
    """
    if subprocess.run(['systemctl','is-active','--quiet','nginx.service']).returncode:
        raise manager.InstallError('no active nginx.service')
    pid=manager.run('systemctl','show','nginx.service','-p','MainPID','--value',capture=True).strip()
    manager.require(pid.isdecimal() and int(pid)>0,'nginx.service has no main process')
    try:binary=manager.run('sudo','readlink','-e','--','/proc/'+pid+'/exe',capture=True).strip()
    except subprocess.CalledProcessError:
        raise manager.InstallError('cannot identify the running Nginx binary; reload Nginx after a package upgrade')
    manager.require(binary.startswith('/') and '\n' not in binary,'cannot identify the running Nginx binary')
    nginx=Path(binary)
    root_owned(nginx)
    return nginx


def origin_hostname(env):
    """Hostname of a canonical https:// PUBLIC_ORIGIN, else None."""
    origin=env.get('PUBLIC_ORIGIN') or ''
    parts=urlsplit(origin)
    host=(parts.hostname or '').lower()
    if parts.scheme=='https' and parts.port is None and origin=='https://'+host and DOMAIN_RE.fullmatch(host):return host
    return None


def tls_proxy_hostnames(files,port):
    """Exact hostnames of TLS server blocks whose location / proxies to the backend.

    Only proposes candidates; locate_route() still validates the chosen one
    strictly. Files this parser cannot read are skipped here.
    """
    backend=([f'http://127.0.0.1:{port}'],[f'http://127.0.0.1:{port}/'])
    hosts=set()
    for text in files.values():
        if 'server_name' not in text:continue
        try:nodes=tree(text)
        except ValueError:continue
        for server in walk(nodes):
            if server['args']!=['server'] or server['children'] is None:continue
            if not any(len(d['args'])>=3 and re.fullmatch(r'(?:.*:)?443',d['args'][1]) and 'ssl' in d['args'][2:] for d in directives(server,'listen')):continue
            if not any(location['args'] in (['location','/'],['location','^~','/']) and any(p['args'][1:] in backend for p in directives(location,'proxy_pass')) for location in directives(server,'location')):continue
            hosts.update(name.lower() for d in directives(server,'server_name') for name in d['args'][1:] if DOMAIN_RE.fullmatch(name.lower()))
    return sorted(hosts)


def choose_hostname(reader,writer,hosts):
    writer.write('\n多个 HTTPS 站点指向本服务 / Several HTTPS sites proxy to this service:\n')
    for index,host in enumerate(hosts,1):writer.write(f'  {index}. {host}\n')
    writer.write('选择编号或输入域名（直接回车跳过） / Number or hostname (blank skips): ');writer.flush()
    choice=reader.readline().strip().lower()
    if not choice:raise RepairSkipped()
    if choice.isdecimal() and 1<=int(choice)<=len(hosts):return hosts[int(choice)-1]
    return choice


def detect_route(env,port,domain=None,choose=None):
    """Find the HTTPS site to authorize: (domain, source, nginx, config, layout)."""
    nginx=nginx_binary()
    files=split_dump(manager.run('sudo',nginx,'-T',capture=True))
    if domain:source='--domain'
    elif origin_hostname(env):domain,source=origin_hostname(env),'PUBLIC_ORIGIN'
    else:
        hosts=tls_proxy_hostnames(files,port)
        manager.require(hosts,f'no HTTPS Nginx site proxies location / to 127.0.0.1:{port}')
        if len(hosts)==1:domain,source=hosts[0],'Nginx'
        else:domain,source=choose(hosts),'selected'
    verify_domain(domain,env)
    name,_=locate_route(files,domain,port)
    layout,config=config_layout(files,name)
    for name in files:
        file=Path(name)
        root_owned(file.parent.resolve());root_owned(file.resolve())
        manager.require(file.lstat().st_uid==0,'Untrusted configuration link')
    return domain,source,nginx,config,layout


def configure(args,settings,domain=None):
    host=manager.detect_host(args.host)
    unit=args.systemd
    helper=helper_for(host,unit)
    path,original,env,port=live_env(host,unit)
    planfile=settings/'proxy-repair.json'
    if (planfile.exists() or planfile.is_symlink()) and not (helper.parent.exists() or helper.parent.is_symlink()):
        # The helper was removed by hand: the private plan alone grants nothing.
        manager.require(not policy_for(helper).exists() and not policy_for(helper).is_symlink(),'Repair sudo rule without its helper requires administrator review')
        planfile.unlink()
    if planfile.exists() or planfile.is_symlink():
        plan=read_plan(settings)
        verify_domain(plan['domain'],env)
        manager.require(port==plan['port'] and (not domain or domain==plan['domain']),'Existing authorization is bound to another route')
        state=helper_state(helper)
        manager.require(state!='unknown','Installed repair helper matches no release; administrator review required')
        if state in USABLE:
            try:
                helper_status(helper);fixed_sudo(helper,'check')
                print('Web proxy repair: existing fixed authorization reused and verified')
                return
            except HelperFailed as exc:
                # A missing or protocol 1 sudo rule is re-granted below.
                if exc.code!='repair-not-authorized':raise
        reauthorize(helper,plan,explicit=bool(domain))
        return
    if not domain and (env.get(KEYS[0],'disabled') not in ('','disabled') or env.get(KEYS[2])):
        print('Web proxy repair: this host already has a terminal-configured IP source; it is kept unchanged.')
        return
    # Interactive installation is the only operation that can grant this authority.
    try:
        reader=open('/dev/tty','r',encoding='utf8')
        writer=open('/dev/tty','w',encoding='utf8')
    except OSError:
        if domain:raise manager.InstallError('Host terminal required for initial repair authorization')
        return
    explicit=bool(domain)
    with reader,writer:
        manager.require(env.get(KEYS[0],'disabled') in ('','disabled') and not env.get(KEYS[2]),'Existing IP trust configured; manual review required')
        try:
            domain,source,nginx,config,layout=detect_route(env,port,domain,lambda hosts:choose_hostname(reader,writer,hosts))
        except RepairSkipped:
            print('Web proxy repair: skipped; authorize later with the authorize-repair command.')
            return
        except manager.InstallError as exc:
            if explicit:raise
            # Installation and online updates are unaffected; explain and move on.
            print('Web proxy repair: not offered on this host ('+str(exc)+'). Terminal repair-ip remains available.')
            return
        origin={'PUBLIC_ORIGIN':'PUBLIC_ORIGIN','Nginx':'唯一 Nginx HTTPS 站点 / the only Nginx HTTPS site','selected':'已选择 / selected','--domain':'--domain'}[source]
        writer.write('\n后台一键 IP 修复 / Web IP repair\n'
                     f'  域名 / Domain:   {domain}  ({origin})\n'
                     f'  站点 / Site:     {config}  ({layout})\n'
                     f'  后端 / Backend:  127.0.0.1:{port} · {unit}\n'
                     '  授权 / Grants:   root 修复器仅可对此站点执行 check/apply/rollback/commit 四项固定操作\n'
                     '                   a root-owned helper limited to check/apply/rollback/commit on this site\n'
                     '仅限 Nginx 直接接收访客连接（无 CDN/上游代理）；不会自动启用白名单。\n'
                     'Only for Nginx receiving visitors directly (no CDN or upstream proxy). Never enables the allowlist.\n'
                     '授权？ / Authorize? (y/N) [N]: ');writer.flush()
        if reader.readline().strip().lower() not in ('y','yes'):
            if explicit:raise manager.InstallError('Web repair authorization declined')
            print('Web proxy repair: not authorized; authorize later with the authorize-repair command.')
            return
    manager.require(not helper.parent.exists() and not helper.parent.is_symlink(),'An earlier web repair helper exists without its plan; remove it with "install.sh source revoke-repair" first')
    root_owned(ROOT.parent)
    if ROOT.exists() or ROOT.is_symlink():
        manager.require(not ROOT.is_symlink(),'Invalid helper directory');root_owned(ROOT)
    else:manager.run('sudo','install','-d','-o','root','-g','root','-m','0755',ROOT)
    manager.run('sudo','install','-d','-o','root','-g','root','-m','0755',helper.parent)
    root_owned(helper.parent)
    token=secrets.token_hex(32)
    plan={'domain':domain,'port':port,'token':token}
    private={**plan,'nginx':str(nginx),'config':str(config),'identity':helper.parent.name}
    policy=Path('/etc/sudoers.d')/('zz-captcha-plus-proxy-'+helper.parent.name)
    manager.require(not policy.exists() and not policy.is_symlink(),'Existing repair sudoers rule requires review')
    user=pwd.getpwuid(os.getuid()).pw_name
    installed_policy=False
    try:
        with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
            work=Path(work)
            (work/'plan.json').write_text(json.dumps(private));(work/'plan.json').chmod(0o600)
            candidate=work/policy.name;candidate.write_text(rule(user,helper));candidate.chmod(0o440)
            visudo=shutil.which('visudo') or '/usr/sbin/visudo'
            manager.run('sudo',visudo,'-cf',candidate)
            for src,dst,mode in ((manager.ROOT/'scripts/proxy-root.py',helper,'0755'),(manager.ROOT/'scripts/proxy_config.py',helper.parent/'proxy_config.py','0644'),(work/'plan.json',helper.parent/'plan.json','0600')):
                manager.run('sudo','install','-o','root','-g','root','-m',mode,src,dst)
            manager.run('sudo','install','-o','root','-g','root','-m','0440',candidate,policy)
            installed_policy=True
        manager.run('sudo',visudo,'-c')
        fixed_sudo(helper,'check')
        atomic_env(settings/'proxy-repair.json',json.dumps(plan))
    except BaseException:
        if installed_policy:subprocess.run(['sudo','rm','--',str(policy)],check=False)
        # Only files in this newly created fixed directory are ours. No Nginx
        # mutations have happened yet, and no previous plan can be deleted.
        subprocess.run(['sudo','rm','-f','--',str(helper),str(helper.parent/'proxy_config.py'),str(helper.parent/'plan.json'),str(helper.parent/'lock')],check=False)
        subprocess.run(['sudo','rmdir','--',str(helper.parent)],check=False)
        print('Web repair authorization incomplete; retry from the host terminal.')
        raise
    print('Web proxy repair: authorized / 后台一键 IP 修复已授权')

def install_helper_files(helper):
    """Replace the helper code atomically, file by file; plan and backups are kept."""
    for name,src,mode in HELPER_FILES:
        staged=helper.parent/('.'+name+'.new')
        manager.run('sudo','install','-o','root','-g','root','-m',mode,manager.ROOT/src,staged)
        manager.run('sudo','mv','-f','-T','--',staged,helper.parent/name)
    manager.require(helper_state(helper)=='current','Helper upgrade did not complete')


def existing_rule(helper,user):
    """True if an installer-written rule (either protocol) exists; refuse anything else."""
    policy=policy_for(helper)
    if not policy.exists() and not policy.is_symlink():return False
    manager.require(not policy.is_symlink(),'Existing custom repair policy preserved')
    root_owned(policy)
    manager.require(manager.run('sudo','cat',policy,capture=True) in (rule(user,helper),rule(user,helper,V1_ACTIONS)),'Existing custom repair policy preserved')
    return True


def install_rule(helper,user):
    policy=policy_for(helper)
    existing_rule(helper,user)
    visudo=shutil.which('visudo') or '/usr/sbin/visudo'
    with tempfile.TemporaryDirectory(prefix='captcha-plus-proxy-auth-') as work:
        candidate=Path(work)/policy.name;candidate.write_text(rule(user,helper));candidate.chmod(0o440)
        manager.run('sudo',visudo,'-cf',candidate)
        # sudo ignores sudoers.d names containing '.', so the staged copy is inert.
        staged=policy.parent/('.'+policy.name+'.new')
        manager.run('sudo','install','-o','root','-g','root','-m','0440',candidate,staged)
        manager.run('sudo','mv','-f','-T','--',staged,policy)
    manager.run('sudo',visudo,'-c')


def reauthorize(helper,plan,explicit):
    """Terminal-only, consented upgrade of a v0.6.6/v0.6.7 helper or a removed rule."""
    try:
        reader=open('/dev/tty','r',encoding='utf8')
        writer=open('/dev/tty','w',encoding='utf8')
    except OSError:
        print('Web proxy repair: re-authorization required; run "install.sh source authorize-repair --domain '+plan['domain']+'" in the host terminal once.')
        if explicit:raise manager.InstallError('Host terminal required for repair re-authorization')
        return
    with reader,writer:
        writer.write('\n后台一键 IP 修复：特权修复器升级 / Web IP repair: privileged helper upgrade\n'
                     f'  域名 / Domain:   {plan["domain"]}\n'
                     '  新版在 Nginx 解析前校验每个配置文件及其目录归 root 所有，并增加只读状态查询与中断恢复。\n'
                     '  The new helper checks that every Nginx file and directory is root-owned before Nginx parses it,\n'
                     '  and adds a read-only status operation used to recover interrupted repairs.\n'
                     '  授权 / Grants:   root 修复器仅可执行 check/status/apply/rollback/commit 固定操作\n'
                     '                   a root-owned helper limited to check/status/apply/rollback/commit\n'
                     '升级并重新授权？ / Upgrade and re-authorize? (y/N) [N]: ');writer.flush()
        answer=reader.readline().strip().lower()
    if answer not in ('y','yes'):
        if explicit:raise manager.InstallError('Web repair re-authorization declined')
        print('Web proxy repair: not re-authorized; web repair stays unavailable until authorize-repair is run.')
        return
    if helper_state(helper) not in USABLE:install_helper_files(helper)
    install_rule(helper,pwd.getpwuid(os.getuid()).pw_name)
    helper_status(helper);fixed_sudo(helper,'check')
    print('Web proxy repair: helper upgraded and re-authorized / 网页修复器已升级并重新授权')


ENV_BACKUP_PREFIX='.captcha-plus-proxy-backup-'


def prune_env_backups(host,keep):
    """After a verified repair, keep the newest `keep` private .env copies."""
    backups=[]
    for entry in host.iterdir():
        if entry.name.startswith(ENV_BACKUP_PREFIX) and not entry.is_symlink() and entry.is_dir() and entry.stat().st_uid==os.getuid():
            backups.append((entry.stat().st_mtime_ns,entry))
    for _,entry in sorted(backups,reverse=True)[max(1,keep):]:
        shutil.rmtree(entry)


def repair_job(settings,destination,command,progress):
    if command[:2]!=['source','upgrade']:raise JobError('repair-not-authorized')
    host=Path(command[command.index('--host')+1]).resolve()
    unit=command[command.index('--systemd')+1]
    helper=helper_for(host,unit)
    if helper_state(helper) not in USABLE:raise JobError('helper-upgrade-required')
    with failing_as('repair-plan-invalid'):
        plan=read_plan(settings)
    domain=plan['domain']
    with contextlib.ExitStack() as stack:
        with failing_as('installer-busy'):
            stack.enter_context(manager.operation_lock(host/'.captcha-plus-install.lock'))
        with failing_as('host-config-changed'):
            path,original,env,port=live_env(host,unit)
            verify_domain(domain,env)
            manager.require(port==plan['port'],'Listener changed since authorization')
            expected=dict(zip(KEYS,('trusted-proxy','127.0.0.1',plan['token'])))
            manager.require((env.get(KEYS[0],'disabled') in ('','disabled') and not env.get(KEYS[2])) or all(env.get(k)==v for k,v in expected.items()),'Existing trust differs from authorized plan')
        with failing_as('env-update-failed'):
            new=edit_env(original,expected,parse_env)
        progress('backup')
        with failing_as('env-update-failed'):
            backup=Path(tempfile.mkdtemp(prefix=ENV_BACKUP_PREFIX,dir=host))
            atomic_env(backup/'env',original)
            # Lets a restarted worker undo exactly this job (recover_repair).
            atomic_env(settings/JOURNAL,json.dumps({'backup':backup.name,'original':sha256(original),'updated':sha256(new)}))
        control=manager.SystemdControl(unit)
        changed=False;attempted=False;applied=False
        try:
            progress('install')
            with failing_as('helper-check-failed'):
                fixed_sudo(helper,'check')
            with failing_as('helper-apply-failed'):
                fixed_sudo(helper,'apply')
            applied=True
            if path.read_text()!=original:raise JobError('host-config-changed')
            if not all(env.get(k)==v for k,v in expected.items()):
                with failing_as('env-update-failed'):
                    atomic_env(path,new);changed=True
                attempted=True
                with failing_as('service-restart-failed'):
                    control.command('stop');control.command('start')
            progress('health')
            with failing_as('health-check-failed'):
                manager.check_source_http(unit,('127.0.0.1',port,''))
            with failing_as('proxy-proof-failed'):
                result=manager.run('curl','--silent','--show-error','--fail','--max-time','10','--noproxy','*','--interface','127.0.0.2','--resolve',domain+':443:127.0.0.1','--header','X-Electerm-Client-IP: 203.0.113.254','--header','X-Electerm-Proxy-Token: invalid-probe','--output','/dev/null','--write-out','%{http_code}','https://'+domain+'/captcha-settings/proxy-check',capture=True)
                manager.require(result.strip()=='204','HTTPS proxy proof check failed')
            with failing_as('helper-apply-failed'):
                fixed_sudo(helper,'commit')
        except BaseException as exc:
            failures=[]
            def recover(fn):
                try:fn()
                except Exception as e:failures.append(type(e).__name__)
            if changed:recover(lambda:atomic_env(path,original))
            if applied:recover(lambda:fixed_sudo(helper,'rollback'))
            if attempted:
                recover(lambda:control.command('stop'));recover(lambda:control.command('start'))
            if failures:
                print('Proxy repair rollback incomplete; inspect host logs and backups',flush=True)
                if isinstance(exc,Exception):raise JobError('rollback-incomplete') from exc
            else:(settings/JOURNAL).unlink(missing_ok=True)
            raise
        (settings/JOURNAL).unlink(missing_ok=True)
        prune_env_backups(host,manager.keep_backups())


def read_journal(settings):
    path=settings/JOURNAL
    try:fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:return None
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        manager.require(stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid() and not s.st_mode&0o077 and s.st_size<=4096,'Invalid repair journal')
        record=json.loads(f.read(4097))
    manager.require(set(record)=={'backup','original','updated'} and re.fullmatch(re.escape(ENV_BACKUP_PREFIX)+r'[A-Za-z0-9_]+',record['backup'])
                    and all(re.fullmatch(r'[a-f0-9]{64}',record[k]) for k in ('original','updated')),'Invalid repair journal')
    return record


def recover_repair(settings,command):
    """Undo a repair-ip job the worker was running when it died.

    Called by a restarted worker before it accepts new jobs. Returns
    'completed' when the job had already committed, otherwise 'recovered'.
    The helper restores the site only while its own journal is pending, and
    only if the site still matches the digests it recorded; .env is restored
    only if it still holds exactly what this job wrote.
    """
    if command[:2]!=['source','upgrade']:raise JobError('repair-not-authorized')
    host=Path(command[command.index('--host')+1]).resolve()
    unit=command[command.index('--systemd')+1]
    helper=helper_for(host,unit)
    with failing_as('repair-plan-invalid'):
        record=read_journal(settings)
    if helper_state(helper) not in USABLE:raise JobError('helper-upgrade-required')
    with failing_as('helper-check-failed'):
        pending=helper_status(helper)['pending']
    if pending:
        with failing_as('rollback-incomplete'):
            fixed_sudo(helper,'rollback')
    outcome='recovered'
    control=manager.SystemdControl(unit)
    if record:
        path=host/'.env'
        with failing_as('rollback-incomplete'):
            current=sha256(path.read_text())
            if current==record['updated'] and not pending:
                outcome='completed'
            elif current==record['updated']:
                saved=(host/record['backup']/'env').read_text()
                manager.require(sha256(saved)==record['original'],'Repair backup changed')
                atomic_env(path,saved)
                control.command('stop')
            else:
                manager.require(current==record['original'],'.env changed outside the repair')
        (settings/JOURNAL).unlink()
    with failing_as('service-restart-failed'):
        control.command('start')
    return outcome

def revoke(args):
    """Remove the web repair completely: sudo rule, helper, site change and plan.

    Used by uninstall and by `source revoke-repair`. The sudo rule goes
    first, so nothing new can start; the helper then undoes the Nginx change
    with the administrator's own sudo (refusing a site edited since the
    repair) and deletes itself. .env loses the proxy keys only if they still
    hold the authorized values. Returns True if .env changed.
    """
    if not args.systemd:return False
    host=manager.detect_host(args.host)
    unit=args.systemd
    helper=helper_for(host,unit)
    user=pwd.getpwuid(os.getuid()).pw_name
    if existing_rule(helper,user):
        manager.run('sudo','rm','--',policy_for(helper))
        print('Web proxy repair: passwordless helper rule removed')
    if helper.parent.exists() or helper.parent.is_symlink():
        manager.require(not helper.parent.is_symlink(),'Invalid helper directory')
        root_owned(helper.parent)
        state=helper_state(helper)
        manager.require(state!='unknown','Installed repair helper matches no release; it was left for administrator review')
        # Protocol 1 helpers cannot revoke; the known files are replaced first.
        if state=='upgradable':install_helper_files(helper)
        helper_call(helper,'revoke',admin=True)
        print('Web proxy repair: Nginx site restored; helper, plan and backups removed')
    envfile=host/'.env'
    settings=settings_path(parse_env(envfile.read_text()),host)
    planfile=settings/'proxy-repair.json'
    changed=False
    if planfile.exists() or planfile.is_symlink():
        plan=read_plan(settings)
        text=envfile.read_text()
        env=parse_env(text)
        if all(env.get(k)==v for k,v in zip(KEYS,('trusted-proxy','127.0.0.1',plan['token']))):
            atomic_env(envfile,remove_env(text,KEYS,parse_env))
            changed=True
            print('Web proxy repair: proxy trust removed from .env')
        planfile.unlink()
        (settings/JOURNAL).unlink(missing_ok=True)
    return changed
