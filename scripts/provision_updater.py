"""Register an opt-in host updater without altering sudo or Docker permissions."""
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import tempfile

import install as manager
from quick_install import unit_matches_host

MARK='# Managed by Electerm Web CAPTCHA Plus online updater'


def unit_name(mode,path,service):
    identity=hashlib.sha256((mode+'\0'+str(path)+'\0'+service).encode()).hexdigest()[:16]
    return 'captcha-plus-update-'+identity+'.service'


def quote(value):
    value=str(value)
    manager.require(not any(ord(c)<32 or ord(c)==127 for c in value),'Unsupported systemd argument')
    return '"'+value.replace('\\','\\\\').replace('"','\\"').replace('%','%%').replace('$','$$')+'"'


def properties(unit):
    result=manager.run('systemctl','show',unit,'-p','LoadState','-p','User','-p','WorkingDirectory','-p','ExecStart','-p','MainPID',capture=True)
    return dict(line.split('=',1) for line in result.splitlines() if '=' in line)


def settings_path(raw,host):
    data=Path(raw.get('DB_PATH') or 'data')
    settings=raw.get('CAPTCHA_SETTINGS_DIR')
    if settings:
        manager.require(Path(settings).is_absolute(),'CAPTCHA_SETTINGS_DIR must be absolute')
        return Path(settings)
    return (host/data/'captcha-plus').absolute()


def private_settings(path):
    manager.require(path.is_dir() and not path.is_symlink() and path.stat().st_uid==os.getuid()
                    and path.stat().st_mode&0o077==0,'Private settings directory must be accessible to the deployment user')
    for filename in ('settings.key','settings.sqlite'):
        p=path/filename
        manager.require(p.is_file() and not p.is_symlink() and p.stat().st_uid==os.getuid()
                        and p.stat().st_mode&0o077==0,'Private security database and key required')
    return path


def source_plan(args):
    manager.require(args.systemd,'Automatic updater needs a systemd-managed source host')
    host=manager.detect_host(args.host)
    destination=Path(args.extension_dir).expanduser().absolute() if args.extension_dir else host.parent/'electerm-web-captcha-plus-installed'
    info=properties(args.systemd)
    user=pwd.getpwuid(os.getuid()).pw_name
    manager.require(info.get('User')==user and unit_matches_host(info,host),'Host service must run as the installer user and match the source directory')
    # Check noninteractive authorization without making policy changes.
    ctl=manager.SystemdControl.__new__(manager.SystemdControl)
    ctl.unit=args.systemd
    ctl.binary=shutil.which('systemctl')
    ctl.sudo=shutil.which('sudo')
    manager.require(ctl.binary and ctl.sudo and all(ctl.no_password(action) for action in ('stop','start')),
                    'Noninteractive stop/start authorization for '+args.systemd+' is required; no sudo policy was changed')
    pid=info.get('MainPID','')
    manager.require(pid.isdecimal() and int(pid)>0,'Host service must be running')
    entries=Path('/proc')/pid/'environ'
    manager.require(entries.stat().st_uid==os.getuid(),'Cannot verify the host process owner')
    env={}
    for part in entries.read_bytes().split(b'\0'):
        key,sep,value=part.partition(b'=')
        if sep and key in (b'DB_PATH',b'CAPTCHA_SETTINGS_DIR'):
            env[key.decode()]=value.decode()
    # dotenv variables are added after process start and may not appear in /proc.
    code="""const fs=require('node:fs'),u=require('node:util');let e={};if(fs.existsSync(process.argv[1]))e=u.parseEnv(fs.readFileSync(process.argv[1],'utf8'));console.log(JSON.stringify({DB_PATH:e.DB_PATH,CAPTCHA_SETTINGS_DIR:e.CAPTCHA_SETTINGS_DIR}));"""
    dotenv=json.loads(manager.run('node','-e',code,host/'.env',capture=True))
    directory=private_settings(settings_path({**dotenv,**env},host))
    command=['--settings-dir',str(directory),'--host',str(host),'--systemd',args.systemd,'--extension-dir',str(destination)]
    return unit_name('source',host,args.systemd),destination,command


def docker_plan(args):
    path,cmd,name,service=manager.compose_base(args)
    mounts=[v for v in service.get('volumes',[]) if isinstance(v,dict) and v.get('target')==manager.DATA and v.get('type')=='bind' and not v.get('read_only')]
    manager.require(len(mounts)==1,'Automatic updater requires a writable host bind mount for the data directory')
    directory=private_settings(Path(mounts[0]['source']).absolute()/'captcha-plus')
    destination=path.parent/('.captcha-plus-'+name)/'extension'
    combined=cmd+['-f',str(destination.parent/'compose.override.json')]
    probe="console.log(JSON.stringify({uid:process.getuid(),dir:process.env.CAPTCHA_SETTINGS_DIR||process.env.DB_PATH+'/captcha-plus'}))"
    info=json.loads(manager.run(*combined,'exec','-T',name,'node','-e',probe,capture=True))
    manager.require(info=={'uid':os.getuid(),'dir':manager.DATA+'/captcha-plus'},'Container settings directory and owner must match host deployment user')
    project=args.project_name
    if not project:
        project=json.loads(manager.run(*cmd,'config','--format','json',capture=True)).get('name')
    manager.require(isinstance(project,str) and re.fullmatch(r'[a-z0-9][a-z0-9_-]*',project),'Cannot identify the Compose project name')
    command=['--settings-dir',str(directory),'--compose-file',str(path),'--service',name,'--project-name',project]
    return unit_name('docker',path,name),destination,command


def render_unit(user,destination,command):
    # The service runs with the ordinary deployment user's existing rights.
    # Never source an environment file or pass credentials into a unit.
    dirs=[str(Path(sys.executable).resolve().parent)]
    node=shutil.which('node')
    if node:dirs.append(str(Path(node).resolve().parent))
    npm=shutil.which('npm')
    if npm and not (node and (Path(node).resolve().parent/'npm').exists()):
        dirs.append(str(Path(npm).absolute().parent))
    for name in ('git','docker','sudo'):
        binary=shutil.which(name)
        if binary:dirs.append(str(Path(binary).resolve().parent))
    dirs+=['/usr/local/bin','/usr/bin','/bin']
    path=':'.join(dict.fromkeys(dirs))
    executable=[str(Path(sys.executable).resolve()),str(destination/'scripts/update-agent.py'),*command]
    return (MARK+'\n[Unit]\nDescription=Electerm Web CAPTCHA Plus online updater\nAfter=network-online.target\nWants=network-online.target\n'
            '[Service]\nType=simple\nUser='+user+'\nWorkingDirectory=/\nEnvironment='+quote('PATH='+path)+'\n'
            'ExecStart='+' '.join(quote(v) for v in executable)+'\nRestart=on-failure\nRestartSec=5\n'
            '[Install]\nWantedBy=multi-user.target\n')


def provision(args):
    manager.require(sys.platform.startswith('linux') and os.getuid()!=0,'Automatic updater requires a non-root Linux deployment user')
    manager.require(shutil.which('systemctl') and shutil.which('sudo'),'systemd and sudo are required for boot-time updater registration')
    name,destination,command=source_plan(args) if args.mode=='source' else docker_plan(args)
    manager.require(manager.managed(destination),'Installer-managed extension required')
    user=pwd.getpwuid(os.getuid()).pw_name
    manager.require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*',user),'Unsupported deployment account name')
    unit=Path('/etc/systemd/system')/name
    content=render_unit(user,destination,command)
    created=False
    if unit.exists() or unit.is_symlink():
        manager.require(not unit.is_symlink() and unit.stat().st_uid==0 and unit.read_text().startswith(MARK+'\n'),'Existing custom updater unit preserved')
        manager.require(unit.read_text()==content,'Existing updater configuration differs; review it manually')
    else:
        with tempfile.TemporaryDirectory(prefix='captcha-plus-unit-') as work:
            candidate=Path(work)/name
            candidate.write_text(content)
            if shutil.which('systemd-analyze'):
                manager.run('systemd-analyze','verify',candidate)
            manager.run('sudo','install','-o','root','-g','root','-m','0644',candidate,unit)
        created=True
    try:
        if created:manager.run('sudo','systemctl','daemon-reload')
        enabled=subprocess.run(['systemctl','is-enabled','--quiet',name]).returncode==0
        active=subprocess.run(['systemctl','is-active','--quiet',name]).returncode==0
        if not enabled or not active:
            manager.run('sudo','systemctl','enable','--now',name)
            manager.run('systemctl','is-active','--quiet',name)
    except (OSError,subprocess.SubprocessError):
        if created:
            subprocess.run(['sudo','systemctl','disable','--now',name],check=False)
            subprocess.run(['sudo','rm','--',str(unit)],check=False)
            subprocess.run(['sudo','systemctl','daemon-reload'],check=False)
        raise
    print('Online update: service enabled / 在线更新服务已启用:',name)


def disable(args):
    # Only touch the installer-owned unit corresponding to this exact host.
    if not sys.platform.startswith('linux'):return
    if args.mode=='source':
        if not args.systemd:return
        name=unit_name('source',manager.detect_host(args.host),args.systemd)
    else:
        path,_cmd,service,_config=manager.compose_base(args)
        name=unit_name('docker',path,service)
    unit=Path('/etc/systemd/system')/name
    if not unit.exists() and not unit.is_symlink():return
    manager.require(not unit.is_symlink() and unit.stat().st_uid==0 and unit.read_text().startswith(MARK+'\n'),'Existing custom updater unit preserved')
    manager.run('sudo','systemctl','disable','--now',name)
    print('Online update: service disabled:',name)
