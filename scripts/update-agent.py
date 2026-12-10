#!/usr/bin/env python3
"""Opt-in host-side updater. Never executes commands or paths supplied by the web UI."""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import threading
import time
import urllib.request

REPO='https://github.com/nljie1103/electerm-web-captcha-plus.git'
RELEASE='https://api.github.com/repos/nljie1103/electerm-web-captcha-plus/releases/latest'
TAG=re.compile(r'v(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\Z')


def version_tuple(tag):
    match=TAG.fullmatch(tag) if isinstance(tag,str) else None
    if not match:
        raise ValueError('Invalid stable release tag')
    return tuple(map(int,match.groups()))


def private_dir(path):
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077:
        raise ValueError('Private directory owned by agent user required')


def read_private(path):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_nlink!=1 or s.st_mode&0o077 or s.st_size>4096:
            raise ValueError('Invalid request file')
        return json.loads(f.read(4097))


def write_status(queue,state,tag=None,phase=None,error=None,operation=None,repair_domain=None):
    fd,name=tempfile.mkstemp(prefix='.status-',dir=queue)
    try:
        with os.fdopen(fd,'w') as f:
            json.dump({'state':state,'tag':tag,'updatedAt':int(time.time()*1000),'phase':phase,'error':error,'operation':operation,'repairDomain':repair_domain},f)
        os.replace(name,queue/'status.json')
    finally:
        with contextlib.suppress(FileNotFoundError): os.unlink(name)


def latest_stable():
    request=urllib.request.Request(RELEASE,headers={'Accept':'application/vnd.github+json','User-Agent':'Electerm-Web-CAPTCHA-Plus-agent'})
    with urllib.request.urlopen(request,timeout=10) as response:
        if response.geturl()!=RELEASE: raise ValueError('Unexpected release URL')
        payload=response.read(1024*1024+1)
        if len(payload)>1024*1024:raise ValueError('Release response too large')
        data=json.loads(payload)
    if data.get('draft') is not False or data.get('prerelease') is not False:
        raise ValueError('Not a stable release')
    version_tuple(data.get('tag_name'))
    return data['tag_name']


def backup_settings(settings):
    # SQLite online backup includes committed changes without copying live WAL files.
    # The host administrator is still responsible for backing up all Electerm data.
    backup_root=settings/'update-backups'
    backup_root.mkdir(mode=0o700,exist_ok=True)
    private_dir(backup_root)
    target=Path(tempfile.mkdtemp(prefix='before-',dir=backup_root))
    key=settings/'settings.key'
    db=settings/'settings.sqlite'
    for path in (key,db):
        s=path.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_nlink!=1 or s.st_mode&0o077:
            raise ValueError('Private settings files required')
    shutil.copyfile(key,target/'settings.key')
    (target/'settings.key').chmod(0o600)
    with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as source:
        with contextlib.closing(sqlite3.connect(target/'settings.sqlite')) as destination:
            source.backup(destination)
    (target/'settings.sqlite').chmod(0o600)
    return target


def plan(args):
    if args.host:
        if not args.systemd or not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',args.systemd) or args.systemd.startswith('-'):
            raise ValueError('Source online updates require an explicit systemd service')
        if args.compose_file or args.service or args.project_name:
            raise ValueError('Choose source or Compose, not both')
        host=Path(args.host).resolve(strict=True)
        destination=Path(args.extension_dir).expanduser().absolute() if args.extension_dir else host.parent/'electerm-web-captcha-plus-installed'
        command=['source','upgrade','--host',str(host),'--systemd',args.systemd,'--extension-dir',str(destination)]
    else:
        if not args.compose_file or not args.service or not re.fullmatch(r'[A-Za-z0-9_-]+',args.service) or args.systemd or args.extension_dir:
            raise ValueError('Compose online updates require a file and explicit service')
        compose=Path(args.compose_file).resolve(strict=True)
        destination=compose.parent/('.captcha-plus-'+args.service)/'extension'
        command=['docker','upgrade','--compose-file',str(compose),'--service',args.service]
        if args.project_name:
            if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*',args.project_name):raise ValueError('Invalid project name')
            command+=['--project-name',args.project_name]
    if not (destination/'.captcha-plus-managed').is_file() or destination.is_symlink():
        raise ValueError('Installer-managed extension required')
    if args.tianai:command+=['--tianai']
    return destination,command


def installed_tag(destination):
    return 'v'+json.loads((destination/'package.json').read_text())['version']


def upgrade(tag,settings,destination,command,progress=lambda phase:None):
    progress('checking')
    if tag!=latest_stable() or version_tuple(tag)<=version_tuple(installed_tag(destination)):
        raise ValueError('Requested version is not the newest stable upgrade')
    progress('backup')
    backup_settings(settings)
    progress('download')
    env={**os.environ,'GIT_TERMINAL_PROMPT':'0','CAPTCHA_PLUS_NONINTERACTIVE':'1'}
    with tempfile.TemporaryDirectory(prefix='captcha-plus-update-') as work:
        repo=Path(work)/'repo'
        subprocess.run(['git','init','--quiet',str(repo)],check=True,env=env)
        subprocess.run(['git','-C',str(repo),'fetch','--quiet','--depth','1',REPO,'refs/tags/'+tag+':refs/tags/'+tag],check=True,env=env,stdin=subprocess.DEVNULL)
        subprocess.run(['git','-C',str(repo),'-c','advice.detachedHead=false','checkout','--quiet','--detach','refs/tags/'+tag+'^{commit}'],check=True,env=env,stdin=subprocess.DEVNULL)
        if installed_tag(repo)!=tag:raise ValueError('Release package version mismatch')
        progress('install')
        subprocess.run(['bash',str(repo/'install.sh'),*command],check=True,env=env,stdin=subprocess.DEVNULL)
        progress('health')
        if installed_tag(destination)!=tag:raise ValueError('Installed version mismatch')
        if command[0]=='source':
            subprocess.run(['systemctl','is-active','--quiet',command[command.index('--systemd')+1]],check=True)


_repair_probe_cache={}


def repair_capability(settings,command):
    if command[:2]!=['source','upgrade']:return None
    try:
        from proxy_web import read_plan,helper_for,root_owned
        plan=read_plan(settings)
        helper=helper_for(Path(command[command.index('--host')+1]).resolve(),command[command.index('--systemd')+1])
        root_owned(helper)
        if helper.resolve()!=helper:return None
        key=(str(helper),plan['domain'],(settings/'proxy-repair.json').stat().st_mtime_ns)
        previous=_repair_probe_cache.get(key)
        now=time.monotonic()
        if previous and now-previous[0]<30:return previous[1]
        result=subprocess.run(['/usr/bin/sudo','-k','-n','--',str(helper),'check'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
        domain=plan['domain'] if result.returncode==0 else None
        _repair_probe_cache.clear()
        _repair_probe_cache[key]=(now,domain)
        return domain
    except (OSError,ValueError,TypeError,KeyError,IndexError,RuntimeError):return None
    except Exception:
        # No privileged helper or invalid private plan means no web repair.
        return None


def process_request(queue,settings,destination,command,perform=upgrade,repair=None,repair_domain=None):
    request=queue/'request.json'
    active=queue/'active.json'
    if not request.exists():return None
    # The publisher atomically links its private file, then removes the temporary name.
    if request.lstat().st_nlink!=1:return None
    # Retain the request until completion so its exclusive publication name
    # also prevents another submission while the worker is running.
    with os.fdopen(os.open(active,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600),'w') as marker:
        marker.write('running\n')
    tag=None
    operation=None
    stop=threading.Event()
    thread=None
    phase='checking'
    error=None
    try:
        job=read_private(request)
        if not isinstance(job,dict) or not isinstance(job.get('id'),str) or not re.fullmatch(r'[a-f0-9-]{36}',job['id']):
            raise ValueError('Malformed job')
        if set(job)=={'id','tag'}:
            tag=job['tag']
            version_tuple(tag)
            operation='update'
        elif set(job)=={'id','action'} and job['action']=='repair-ip':
            operation='repair-ip'
            if not repair_domain or command[:2]!=['source','upgrade']:raise ValueError('Repair not authorized')
        else:raise ValueError('Malformed job')
        def progress(next_phase):
            nonlocal phase
            phase=next_phase
            write_status(queue,'running',tag,phase,operation=operation,repair_domain=repair_domain)
        progress('checking')
        def heartbeat():
            while not stop.wait(5):write_status(queue,'running',tag,phase,operation=operation,repair_domain=repair_domain)
        thread=threading.Thread(target=heartbeat,daemon=True)
        thread.start()
        if operation=='repair-ip':
            if repair is None:
                from proxy_web import repair_job
                repair=repair_job
            repair(settings,destination,command,progress)
        elif perform is upgrade:perform(tag,settings,destination,command,progress)
        else:perform(tag,settings,destination,command)
        state='succeeded'
    except Exception as exc:
        print('Online update failed:',type(exc).__name__,flush=True)
        state='failed'
        error='failed-'+phase
    finally:
        stop.set()
        if thread:thread.join()
        request.unlink(missing_ok=True)
    write_status(queue,state,tag if isinstance(tag,str) and TAG.fullmatch(tag) else None,phase,error,operation,repair_domain)
    active.unlink(missing_ok=True)
    return state,tag if isinstance(tag,str) and TAG.fullmatch(tag) else None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--settings-dir',required=True)
    parser.add_argument('--host')
    parser.add_argument('--systemd')
    parser.add_argument('--extension-dir')
    parser.add_argument('--compose-file')
    parser.add_argument('--service')
    parser.add_argument('--project-name')
    parser.add_argument('--tianai',action='store_true')
    args=parser.parse_args()
    if os.geteuid()==0:parser.error('Run the updater as the unprivileged deployment administrator, not root')
    os.umask(0o077)
    os.environ['CAPTCHA_PLUS_NONINTERACTIVE']='1'
    settings=Path(args.settings_dir).absolute()
    private_dir(settings)
    destination,command=plan(args)
    queue=settings/'online-update'
    queue.mkdir(mode=0o700,exist_ok=True)
    private_dir(queue)
    fd=os.open(queue/'agent.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state,tag='idle',None
        phase,error,operation=None,None,None
        try:
            last=read_private(queue/'status.json')
            if last.get('state') in ('succeeded','failed'):
                state,tag=last['state'],last.get('tag')
                phase,error,operation=last.get('phase'),last.get('error'),last.get('operation')
        except (OSError,ValueError,TypeError):pass
        # Never replay a job interrupted by a crash.
        if (queue/'active.json').exists():
            try:
                job=read_private(queue/'request.json')
                operation='repair-ip' if job.get('action')=='repair-ip' else 'update'
            except (OSError,ValueError,TypeError):pass
            (queue/'request.json').unlink(missing_ok=True)
            (queue/'active.json').unlink()
            state='failed';error='interrupted'
        while True:
            domain=repair_capability(settings,command)
            write_status(queue,state,tag,phase,error,operation,domain)
            result=process_request(queue,settings,destination,command,repair_domain=domain)
            if result:
                state,tag=result
                last=read_private(queue/'status.json')
                phase,error,operation=last.get('phase'),last.get('error'),last.get('operation')
                if state=='succeeded' and operation=='update':
                    # Load the updater shipped with the newly installed release.
                    import sys
                    os.execv(sys.executable,[sys.executable,str(destination/'scripts/update-agent.py'),*sys.argv[1:]])
            time.sleep(3)


if __name__=='__main__':
    main()
