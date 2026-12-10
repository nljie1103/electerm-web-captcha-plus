#!/usr/bin/python3 -I
"""Fixed root-owned Nginx helper. No user-supplied paths, commands or domains."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile

HOME=Path(__file__).resolve().parent
sys.path.insert(0,str(HOME))
from proxy_config import (DOMAIN_RE,TOKEN_RE,PRIVATE_DIR,split_dump,locate_route,config_layout,private_header,root_owned,require)

def invoke(*args):
    return subprocess.run([str(a) for a in args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          text=True,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'},cwd='/',timeout=30).stdout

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

def load_plan():
    root_owned(HOME);root_owned(Path(__file__).resolve())
    path=HOME/'plan.json'
    root_owned(path)
    require(not path.is_symlink() and stat.S_IMODE(path.stat().st_mode)==0o600,'Private plan required')
    p=json.loads(path.read_text())
    require(set(p)=={'domain','port','nginx','config','token','identity'},'Invalid plan')
    require(DOMAIN_RE.fullmatch(p['domain']) and type(p['port']) is int and 1<=p['port']<=65535 and TOKEN_RE.fullmatch(p['token']),'Invalid plan')
    require(re.fullmatch(r'[a-f0-9]{16}',p['identity']) and HOME.name==p['identity'],'Invalid helper identity')
    for key in ('nginx','config'):
        path=Path(p[key]);require(path.is_absolute() and path.resolve()==path,'Invalid fixed path');root_owned(path)
    return p

def include_path(p):
    return PRIVATE_DIR/(p['identity']+'.conf')

def verify_nginx(p):
    # Reload only the known active service; no arbitrary service names.
    invoke('/usr/bin/systemctl','is-active','--quiet','nginx.service')
    unit=invoke('/usr/bin/systemctl','show','nginx.service','-p','ExecStart','--value')
    require(not re.search(r'(?<!\S)-(?:c|p)(?:\s|[^\s;])',unit),'Custom Nginx start options')
    pid=invoke('/usr/bin/systemctl','show','nginx.service','-p','MainPID','--value').strip()
    require(pid.isdecimal() and int(pid)>0 and Path('/proc/'+pid+'/exe').resolve()==Path(p['nginx']),'Active Nginx binary mismatch')

def reload_nginx(p):
    invoke(p['nginx'],'-t')
    invoke('/usr/bin/systemctl','reload','nginx.service')

def prepare_dir():
    if not PRIVATE_DIR.exists():PRIVATE_DIR.mkdir(mode=0o700)
    root_owned(PRIVATE_DIR)
    require(not PRIVATE_DIR.is_symlink() and stat.S_IMODE(PRIVATE_DIR.stat().st_mode)==0o700,'Private include directory required')

def rollback(p):
    journal=HOME/'pending.json'
    if not journal.exists():return
    record=json.loads(journal.read_text())
    config=Path(p['config']);inc=include_path(p)
    require(config.resolve()==config,'Site path changed');root_owned(config)
    backup=HOME/record['backup']
    require(re.fullmatch(r'backup-[a-f0-9]{24}',backup.name) and backup.parent==HOME,'Invalid backup')
    old=backup.read_bytes()
    require(digest(old)==record['original'],'Backup changed')
    current=config.read_bytes()
    require(digest(current) in (record['original'],record['updated']),'Site edited since repair; manual recovery required')
    require(not inc.is_symlink(),'Include path changed')
    if inc.exists():
        require(inc.read_text()==private_header(p['token']),'Include changed')
    atomic(config,old,record['mode'],record['gid'])
    inc.unlink(missing_ok=True)
    reload_nginx(p)
    journal.unlink()

def apply(p):
    require(not (HOME/'pending.json').exists(),'Interrupted repair requires rollback before retry')
    verify_nginx(p)
    prepare_dir()
    config=Path(p['config']);inc=include_path(p)
    require(not inc.is_symlink(),'Include path is a symlink')
    # Verify the running config, not an arbitrary path supplied by the caller.
    files=split_dump(invoke(p['nginx'],'-T'))
    for file in files:
        path=Path(file)
        root_owned(path.parent.resolve());root_owned(path.resolve())
        require(path.lstat().st_uid==0,'Untrusted config link')
    # Already installed: verify the exact include and its contents and perform
    # no root-side changes. The worker still probes the real HTTPS endpoint.
    if inc.exists():
        require(inc.read_text()==private_header(p['token']),'Existing proof differs')
        include_line='include '+str(inc)+';'
        require(str(inc) in files and config.read_text().count(include_line)==1,'Existing proof is not active; manual repair required')
        sanitized={name:(value.replace(include_line,'') if Path(name).resolve()==config else value) for name,value in files.items()}
        name,_=locate_route(sanitized,p['domain'],p['port'])
        _,selected=config_layout(sanitized,name)
        require(selected==config,'Authorized site changed')
        return
    name,_=locate_route(files,p['domain'],p['port'])
    _,selected=config_layout(files,name)
    require(selected==config,'Authorized site changed')
    old=config.read_bytes()
    text=old.decode()
    require(text.rstrip('\n')==files[name].rstrip('\n'),'Site changed during inspection')
    _,offset=locate_route({str(config):text},p['domain'],p['port'])
    updated=(text[:offset]+'\n        include '+str(inc)+'; # Electerm Web CAPTCHA Plus\n'+text[offset:]).encode()
    st=config.stat()
    backup='backup-'+secrets.token_hex(12)
    atomic(HOME/backup,old)
    record={'backup':backup,'original':digest(old),'updated':digest(updated),'mode':stat.S_IMODE(st.st_mode),'gid':st.st_gid}
    atomic(HOME/'pending.json',json.dumps(record).encode())
    try:
        require(config.read_bytes()==old,'Site changed before write')
        atomic(inc,private_header(p['token']).encode())
        atomic(config,updated,record['mode'],record['gid'])
        reload_nginx(p)
    except BaseException:
        rollback(p)
        raise

def main():
    require(os.geteuid()==0 and len(sys.argv)==2 and sys.argv[1] in ('check','apply','rollback','commit'),'Fixed helper operation required')
    p=load_plan()
    fd=os.open(HOME/'lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        action=sys.argv[1]
        if action=='check':verify_nginx(p)
        elif action=='apply':apply(p)
        elif action=='rollback':rollback(p)
        else:(HOME/'pending.json').unlink(missing_ok=True)
    print('Proxy helper:',action,'OK')

if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Never return nginx dumps, paths from an error or private proof values.
        print('Proxy helper failed:',type(exc).__name__,file=sys.stderr)
        sys.exit(1)
