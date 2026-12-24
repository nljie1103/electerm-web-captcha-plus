#!/usr/bin/python3 -I
"""Fixed root-owned Nginx helper, protocol 2. No user-supplied paths, commands or domains.

check, status, inspect, apply, rollback and commit run through the deployment user's
fixed sudo rule. revoke is not in that rule: only the administrator's own
sudo can run it. Every Nginx parse (nginx -T, nginx -t) is preceded by a
check of the whole include tree, so no file a non-root user can write is
ever parsed as root on demand. Failures print one fixed code, never paths,
configuration or secrets.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

PROTOCOL=2
MAX_SITES=16
OPERATIONS=('check','status','inspect','apply','rollback','commit','revoke')
HOME=Path(__file__).resolve().parent
sys.dont_write_bytecode=True
sys.path.insert(0,str(HOME))


def failed(code):
    print('Proxy helper failed:',code,file=sys.stderr)
    sys.exit(1)


try:
    import proxy_config
    from proxy_config import (DOMAIN_RE,TOKEN_RE,PRIVATE_DIR,ConfigError,include_closure,verify_dump,nginx_paths,
                              config_layout,private_header,include_line,root_owned,require,
                              process,unit_processes,select_master,master_options,daemon_master,runs_file,analyze_route)
    if proxy_config.PROTOCOL!=PROTOCOL:raise ImportError('protocol')
except ImportError:
    # Files from different releases: refuse until the administrator re-authorizes.
    failed('helper-upgrade-required')


class Failure(Exception):
    def __init__(self,code):
        super().__init__(code)
        self.code=code


class fail_as:
    """Report a failure inside the block as `code`, keeping a more specific one."""
    def __init__(self,code):self.code=code
    def __enter__(self):return self
    def __exit__(self,kind,exc,tb):
        if exc is None or isinstance(exc,Failure) or not isinstance(exc,Exception):return False
        raise Failure(getattr(exc,'code',None) or self.code) from exc


def invoke(*args,output='stdout'):
    result=subprocess.run([str(a) for a in args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'},cwd='/',timeout=30)
    return result.stderr if output=='stderr' else result.stdout

def digest(data):
    return hashlib.sha256(data).hexdigest()

def atomic(path,data,mode=0o600,gid=0):
    fd,name=tempfile.mkstemp(prefix='.captcha-plus-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(f.fileno(),mode);os.fchown(f.fileno(),0,gid)
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

def fixed(value):
    """A planned path: absolute, no links, root-owned; a site deleted since is simply absent."""
    path=Path(value)
    require(path.is_absolute() and path.resolve()==path,'Invalid fixed path')
    if path.exists():root_owned(path)

def load_plan():
    with fail_as('helper-plan-invalid'):
        root_owned(HOME);root_owned(Path(__file__).resolve())
        path=HOME/'plan.json'
        root_owned(path)
        require(not path.is_symlink() and stat.S_IMODE(path.stat().st_mode)==0o600,'Private plan required')
        p=json.loads(path.read_text())
        keys={'domain','port','nginx','config','token','identity'}
        require(set(p) in (keys,keys|{'sites'}),'Invalid plan')
        require(DOMAIN_RE.fullmatch(p['domain']) and type(p['port']) is int and 1<=p['port']<=65535 and TOKEN_RE.fullmatch(p['token']),'Invalid plan')
        require(re.fullmatch(r'[a-f0-9]{16}',p['identity']) and HOME.name==p['identity'],'Invalid helper identity')
        fixed(p['nginx']);fixed(p['config'])
        if 'sites' in p:
            # Every HTTPS site of one deployment: the first is the plan's own
            # domain and site; pairs are distinct, sites fixed root paths.
            listed=p['sites']
            require(type(listed) is list and 1<=len(listed)<=MAX_SITES and listed[0]==[p['domain'],p['config']],'Invalid plan')
            require(all(type(s) is list and len(s)==2 and all(type(v) is str for v in s) and DOMAIN_RE.fullmatch(s[0]) for s in listed),'Invalid plan')
            require(len({tuple(s) for s in listed})==len(listed),'Invalid plan')
            for _,config in listed:fixed(config)
        return p

def sites(p):
    """[(domain, [site files])] the plan protects, its own domain first.

    A domain has more than one file when a server block per address serves
    it. Plans from protocol 2 releases before v0.11.0 name one site.
    """
    grouped={}
    for domain,config in p.get('sites') or [[p['domain'],p['config']]]:grouped.setdefault(domain,[]).append(config)
    return list(grouped.items())

def include_path(p):
    return PRIVATE_DIR/(p['identity']+'.conf')

def verify_nginx(p):
    """(pid, process, 'main', 'unit' or 'daemon') of the verified, running Nginx master.

    nginx.service goes first: a native unit names its master as MainPID; a
    unit that runs an init script (the BT/aaPanel arrangement) has none, and
    its master is the only root Nginx master in the unit's control group. A
    master no such unit holds (restarted by the panel, started by hand, or
    run by another unit) is identified by proxy_config.daemon_master. Either
    way it must run the planned binary, the very file.
    """
    with fail_as('nginx-unavailable'):
        show={}
        try:invoke('/usr/bin/systemctl','is-active','--quiet','nginx.service')
        except (OSError,subprocess.SubprocessError):pass
        else:
            show=dict(line.split('=',1) for line in invoke('/usr/bin/systemctl','show','nginx.service','-p','MainPID','-p','ControlGroup').decode().splitlines() if '=' in line)
            require(show.get('MainPID','').isdecimal(),'Unexpected main PID')
        pid=int(show.get('MainPID') or 0)
        try:
            require(bool(show),'nginx.service is not running')
            master,found,how=select_master(pid,set() if pid>0 else unit_processes(show.get('ControlGroup','')))
            if not runs_file(master,p['nginx']) and pid==0:raise ConfigError('Another Nginx')
        except ConfigError:
            if pid!=0:raise
            master,found,how=daemon_master(p['nginx'])
        require(Path('/proc/'+str(master)+'/exe').resolve()==Path(p['nginx']) and runs_file(master,p['nginx']),'Active Nginx binary mismatch')
        again=process(master)
        require(again is not None and again['start']==found['start'],'Nginx master changed during inspection')
        return master,found,how

def configuration(p,found):
    """(prefix, main configuration, start options) of the verified master."""
    with fail_as('nginx-unavailable'):
        return master_options(found['title'],*nginx_paths(invoke(p['nginx'],'-V',output='stderr').decode('utf-8','surrogateescape')))

def workers(master):
    pids=set()
    for entry in Path('/proc').iterdir():
        if entry.name.isdecimal():
            found=process(entry.name)
            if found and found['ppid']==master:pids.add(int(entry.name))
    return pids

def reload_master(master,found,how):
    """Reload the verified master and wait until the new configuration answers.

    A unit that names its master is reloaded by systemd; any other verified
    master gets SIGHUP, as `nginx -s reload` would send (no init script
    runs). Both return before Nginx has acted. It then starts new workers,
    without which the reload is treated as failed, and only afterwards tells
    the old ones to stop accepting connections: until then a visitor, or the
    end-to-end check, can still get the old configuration.
    """
    before=workers(master)
    again=process(master)
    require(again is not None and again['start']==found['start'],'Nginx master changed')
    if how=='main':invoke('/usr/bin/systemctl','reload','nginx.service')
    else:os.kill(master,signal.SIGHUP)
    for _ in range(150):
        time.sleep(0.1)
        if workers(master)-before:break
    else:raise Failure('nginx-unavailable')
    for _ in range(50):
        if not any(accepting(pid) for pid in workers(master)&before):return
        time.sleep(0.1)

def accepting(pid):
    """An old worker that has not been told to stop yet (its title says so)."""
    found=process(pid)
    return found is not None and b'shutting down' not in found['title']

def nginx_tree(p,found=None):
    """({name: bytes}, start options): the verified include closure, read before Nginx itself parses anything."""
    prefix,conf,options=configuration(p,found or verify_nginx(p)[1])
    with fail_as('nginx-tree-untrusted'):
        return include_closure(conf,prefix),options

def dumped_tree(p):
    files,options=nginx_tree(p)
    with fail_as('nginx-test-failed'):
        dump=invoke(p['nginx'],*options,'-T')
    with fail_as('nginx-tree-untrusted'):
        verify_dump(dump,files)
    return {name:data.decode('utf-8','surrogateescape') for name,data in files.items()}

def reload_nginx(p):
    master,found,how=verify_nginx(p)
    _,options=nginx_tree(p,found)
    with fail_as('nginx-test-failed'):
        invoke(p['nginx'],*options,'-t')
    with fail_as('nginx-unavailable'):reload_master(master,found,how)

def prepare_dir():
    with fail_as('nginx-tree-untrusted'):
        if not PRIVATE_DIR.exists():PRIVATE_DIR.mkdir(mode=0o700)
        root_owned(PRIVATE_DIR)
        require(not PRIVATE_DIR.is_symlink() and stat.S_IMODE(PRIVATE_DIR.stat().st_mode)==0o700,'Private include directory required')

def site_path(p,config=None):
    config=Path(config or p['config'])
    with fail_as('nginx-site-changed'):
        require(config.resolve()==config,'Site path changed');root_owned(config)
    return config

def site_files(p):
    """The distinct site files of the plan that still exist, in plan order, each checked."""
    return [site_path(p,c) for c in dict.fromkeys(c for _,configs in sites(p) for c in configs) if Path(c).exists()]

def strip(text,line):
    """text without every exact copy of line, and where each was (in the stripped text)."""
    out,positions,start=[],[],0
    while True:
        at=text.find(line,start)
        if at<0:break
        out.append(text[start:at]);positions.append(sum(map(len,out)));start=at+len(line)
    out.append(text[start:])
    return ''.join(out),positions

def insert(text,positions,line):
    for at in sorted(set(positions),reverse=True):text=text[:at]+line+text[at:]
    return text

def journal_files(p,record):
    """[(site file, its entry)] of a pending journal; v0.10.0 journals name one file."""
    if 'files' not in record:return [(site_path(p),record)]
    require(type(record['files']) is list and 1<=len(record['files'])<=MAX_SITES,'Invalid journal')
    planned=set(site_files(p))
    out=[]
    for entry in record['files']:
        config=site_path(p,entry['config'])
        require(config in planned,'Invalid journal')
        out.append((config,entry))
    return out

def backup_of(entry):
    backup=HOME/entry['backup']
    require(re.fullmatch(r'backup-[a-f0-9]{24}',backup.name) and backup.parent==HOME,'Invalid backup')
    return backup

def rollback(p):
    journal=HOME/'pending.json'
    if not journal.exists():return False
    with fail_as('helper-plan-invalid'):
        record=json.loads(journal.read_text())
        changed=[]
        for config,entry in journal_files(p,record):
            old=backup_of(entry).read_bytes()
            require(digest(old)==entry['original'],'Backup changed')
            changed.append((config,entry,old))
    inc=include_path(p)
    with fail_as('site-edited'):
        # Every file is checked before any is restored.
        for config,entry,_ in changed:
            require(digest(config.read_bytes()) in (entry['original'],entry['updated']),'Site edited since repair; manual recovery required')
        require(not inc.is_symlink(),'Include path changed')
        if inc.exists():
            require(inc.read_text()==private_header(p['token']),'Include changed')
    for config,entry,old in changed:
        atomic(config,old,entry['mode'],entry['gid'])
    # A site added to a working repair keeps the proof the others use.
    if not record.get('include_kept'):inc.unlink(missing_ok=True)
    reload_nginx(p)
    journal.unlink()
    for _,entry,_ in changed:backup_of(entry).unlink(missing_ok=True)
    return True

def survey(p):
    """The running configuration without the proof, and where the proof is and belongs.

    The proof's exact include line is taken out of every file; what remains
    is the sites as they would be without the repair. Returns {'files' (as
    loaded), 'plain' (without the line), 'present' ({file: offsets of the
    line}), 'stray' (the proof's path in any other form)}.
    """
    # Verify the whole include tree, then the running config it produces,
    # never an arbitrary path supplied by the caller.
    files=dumped_tree(p)
    inc=include_path(p);line=include_line(inc)
    plain,present={},{}
    for name,text in files.items():
        plain[name],positions=strip(text,line)
        if positions:present[name]=positions
    return {'files':files,'plain':plain,'present':present,
            'stray':any(str(inc) in text for name,text in plain.items() if Path(name)!=inc)}

def inspect(p):
    """What the end-to-end check and the console need to know, per domain; changes nothing.

    'proof' says whether the private proof is in every route of the domain
    now ('active'), nowhere ('missing') or only in some places ('partial');
    a route the strict checks refuse is named by its fixed code instead.
    'ignored' lists server blocks for the same name that Nginx ignores.
    Only the plan's own domains and where Nginx has them are printed.
    """
    seen=survey(p)
    out=[]
    for domain,_ in sites(p):
        try:route=analyze_route(seen['plain'],domain,p['port'])
        except ConfigError as exc:
            out.append({'domain':domain,'refused':exc.code or 'nginx-site-changed'})
            continue
        held=[offset in seen['present'].get(name,()) for name,offset in route['routes']]
        out.append({'domain':domain,'proof':'active' if all(held) and include_path(p).exists() else 'partial' if any(held) else 'missing','ignored':route['ignored'],**route['target']})
    return {'protocol':PROTOCOL,'pending':(HOME/'pending.json').exists(),'sites':out}

def apply(p):
    """Put the private proof in every planned site, or verify it is there.

    Without the proof's own lines each planned domain must still resolve,
    strictly, to its planned files. The proof then goes after each route's
    proxy_pass. Lines already in place stay; one anywhere else means the
    sites were edited.

    Domains are judged one by one: one that was removed, or whose route can
    no longer be proved safely, loses only its own proof and does not keep
    the others from theirs. inspect says which; if none is left, the first
    refusal is the answer.
    """
    if (HOME/'pending.json').exists():raise Failure('repair-pending')
    prepare_dir()
    inc=include_path(p)
    if inc.is_symlink():raise Failure('nginx-tree-untrusted')
    seen=survey(p)
    files,stripped,present=seen['files'],seen['plain'],seen['present']
    line=include_line(inc)
    configs=site_files(p)
    with fail_as('nginx-site-changed'):
        if inc.exists():require(inc.read_text()==private_header(p['token']),'Existing proof differs')
        require(all(Path(name).resolve() in configs for name in present),'Proof in an unplanned file')
        # Our include may appear only as the exact lines removed above.
        require(not seen['stray'],'Existing proof is not active; manual repair required')
        wanted={}
        refusals=[]
        for domain,planned in sites(p):
            # The location may be in a file the vhost includes (BT/aaPanel
            # proxy/<site>/*.conf); the offset is within that file's text.
            try:routes=analyze_route(stripped,domain,p['port'])['routes']
            except ConfigError as exc:
                refusals.append(exc)
                continue
            # In another file than the administrator authorized.
            require(all(str(config_layout(stripped,name)[1]) in planned for name,_ in routes),'Authorized site changed')
            for name,offset in routes:wanted.setdefault(name,set()).add(offset)
        if not wanted:raise refusals[0]
        for name,positions in present.items():
            require(refusals or (set(positions)<=wanted.get(name,set()) and len(positions)==len(set(positions))),'Existing proof is not where the route needs it')
        if inc.exists() and str(inc) not in files and present:raise Failure('nginx-site-changed')
        changes=[]
        for name in dict.fromkeys((*wanted,*present)):
            offsets=wanted.get(name,set())
            if sorted(present.get(name,()))==sorted(offsets):continue
            config=Path(name).resolve()
            old=config.read_bytes()
            require(old.decode('utf-8','surrogateescape')==files[name],'Site changed during inspection')
            updated=insert(stripped[name],offsets,line).encode('utf-8','surrogateescape')
            changes.append((config,old,updated))
    if not changes:
        # Already installed: verified, no root-side changes. The worker
        # still probes every real HTTPS endpoint.
        with fail_as('nginx-site-changed'):
            require(inc.exists() and str(inc) in files,'Existing proof is not active; manual repair required')
        return
    kept=inc.exists()
    entries=[]
    for config,old,updated in changes:
        st=config.stat()
        backup='backup-'+secrets.token_hex(12)
        atomic(HOME/backup,old)
        entries.append({'config':str(config),'backup':backup,'original':digest(old),'updated':digest(updated),'mode':stat.S_IMODE(st.st_mode),'gid':st.st_gid})
    atomic(HOME/'pending.json',json.dumps({'files':entries,'include_kept':kept}).encode())
    try:
        for config,old,_ in changes:
            if config.read_bytes()!=old:raise Failure('nginx-site-changed')
        if not kept:atomic(inc,private_header(p['token']).encode())
        for (config,_,updated),entry in zip(changes,entries):
            atomic(config,updated,entry['mode'],entry['gid'])
        reload_nginx(p)
    except BaseException:
        rollback(p)
        raise

def commit(p):
    """Keep the repair; its rollback copies are no longer needed."""
    journal=HOME/'pending.json'
    if journal.exists():
        with fail_as('helper-plan-invalid'):
            backups=[backup_of(entry) for _,entry in journal_files(p,json.loads(journal.read_text()))]
        journal.unlink()
        for backup in backups:backup.unlink(missing_ok=True)

def revoke(p):
    """Undo the repair and remove this helper, its plan and its backups.

    The deployment user's sudo rule is removed by the installer first, so
    this runs only with the administrator's own sudo.
    """
    rollback(p)
    inc=include_path(p)
    line=include_line(inc).encode()
    edits=[]
    with fail_as('site-edited'):
        require(not inc.is_symlink(),'Include path changed')
        for config in site_files(p):
            text=config.read_bytes()
            plain=text.replace(line,b'')
            require(str(inc).encode() not in plain,'Site edited since repair; manual recovery required')
            if plain!=text:edits.append((config,text,plain,config.stat()))
    if edits:
        try:
            for config,_,plain,st in edits:atomic(config,plain,stat.S_IMODE(st.st_mode),st.st_gid)
            inc.unlink(missing_ok=True)
            reload_nginx(p)
        except BaseException:
            for config,text,_,st in edits:atomic(config,text,stat.S_IMODE(st.st_mode),st.st_gid)
            atomic(inc,private_header(p['token']).encode())
            raise
    inc.unlink(missing_ok=True)
    with fail_as('helper-failed'):
        for entry in HOME.iterdir():
            if entry.name=='__pycache__' and entry.is_dir() and not entry.is_symlink():shutil.rmtree(entry)
            elif entry.is_file() or entry.is_symlink():entry.unlink()
        HOME.rmdir()
    try:PRIVATE_DIR.rmdir()
    except OSError:pass

# Operations are serialized. One that finds another running waits for it
# (a blocking lock, bounded by an alarm) instead of failing: the update
# worker's periodic check and an administrator's repair may meet.
LOCK_WAIT=20

def acquire(lock,wait=None):
    def expired(signum,frame):raise Failure('helper-busy')
    previous=signal.signal(signal.SIGALRM,expired)
    signal.alarm(wait or LOCK_WAIT)
    try:fcntl.flock(lock,fcntl.LOCK_EX)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM,previous)

def main():
    if os.geteuid()!=0 or len(sys.argv)!=2 or sys.argv[1] not in OPERATIONS:raise Failure('invalid-request')
    p=load_plan()
    action=sys.argv[1]
    try:
        fd=os.open(HOME/'lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        lock=os.fdopen(fd,'w')
    except OSError as exc:
        raise Failure('helper-busy') from exc
    with lock:
        try:acquire(lock)
        except OSError as exc:raise Failure('helper-busy') from exc
        if action=='check':nginx_tree(p)
        elif action=='status':
            # Fixed fields only: no paths, domains or proof values.
            print(json.dumps({'protocol':PROTOCOL,'pending':(HOME/'pending.json').exists()}))
            return
        elif action=='inspect':
            print(json.dumps(inspect(p)))
            return
        elif action=='apply':apply(p)
        elif action=='rollback':rollback(p)
        elif action=='commit':commit(p)
        else:revoke(p)
    print('Proxy helper:',action,'OK')

if __name__=='__main__':
    try:main()
    except Failure as exc:failed(exc.code)
    except Exception:
        # Never return nginx dumps, paths from an error or private proof values.
        failed('helper-failed')
