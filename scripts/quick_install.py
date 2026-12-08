"""Interactive entry point for the pinned release installer."""
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

import install as manager

COMPOSE_NAMES = ('compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml')
OFFICIAL_TAG = '6.3.6'


def ask(tty, prompt, default=None):
    suffix = f' [{default}]' if default is not None else ''
    tty.write(prompt + suffix + ': ')
    tty.flush()
    line = tty.readline()
    if not line:
        raise manager.InstallError('Input closed; no automatic confirmation.')
    return line.strip() or default or ''


def confirm(tty, prompt):
    if ask(tty, prompt + ' (y/N)', 'N').lower() not in ('y', 'yes'):
        raise manager.InstallError('Cancelled.')


def source_candidates():
    locations = (Path.cwd(), Path.cwd()/'electerm-web', Path.home()/'electerm-web',
                 Path('/opt/electerm-web'), Path('/app/electerm-web'))
    return sorted({p.resolve() for p in locations if manager.host_ok(p)})


def compose_candidates():
    dirs = (Path.cwd(), Path.cwd()/'electerm-web', Path.home()/'electerm-web',
            Path('/opt/electerm'), Path('/opt/electerm-web'), Path('/app/electerm-web'))
    candidates = {(p/name).resolve() for p in dirs for name in COMPOSE_NAMES if (p/name).is_file()}
    # Compose reports project names and file paths; do not inspect environment values.
    if shutil.which('docker'):
        try:
            result = subprocess.run(['docker','compose','ls','--all','--format','json'],
                                    check=True, capture_output=True, text=True, timeout=10)
            for project in json.loads(result.stdout):
                files = project.get('ConfigFiles','').split(',')
                base = Path(files[0]) if files and files[0] else None
                if base and base.is_file() and (len(files)==1 or
                     (len(files)==2 and Path(files[1]).name=='compose.override.json' and
                      Path(files[1]).parent.name.startswith('.captcha-plus-'))):
                    candidates.add(base.resolve())
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return sorted(candidates)


def choose_path(tty, candidates, label):
    for i,path in enumerate(candidates,1):
        tty.write(f'  {i}. {path}\n')
    default = '1' if len(candidates)==1 else None
    choice = ask(tty, label+'（编号或完整路径 / number or path）', default)
    if choice.isdecimal() and 1 <= int(choice) <= len(candidates):
        return candidates[int(choice)-1]
    if not choice:
        raise manager.InstallError('Specify a path.')
    return Path(choice).expanduser().resolve()


def compose_project(path):
    # Reuse an existing Compose project name when it can be identified uniquely.
    try:
        result=subprocess.run(['docker','compose','ls','--all','--format','json'],
                              check=True,capture_output=True,text=True,timeout=10)
        names={p['Name'] for p in json.loads(result.stdout)
               if p.get('ConfigFiles','').split(',')[0]==str(path)}
        if len(names)==1:
            return names.pop()
        if len(names)>1:
            raise manager.InstallError('Multiple Compose projects use this file; specify --project-name explicitly.')
    except (OSError,subprocess.SubprocessError,ValueError):
        pass
    return None


def create_new(tty):
    manager.require(shutil.which('docker'), 'Install Docker Engine and Compose first.')
    manager.run('docker','compose','version')
    target=Path(ask(tty,'新部署目录 / New deployment directory',
                    str(Path.home()/'electerm-captcha-deploy'))).expanduser().absolute()
    manager.require(not target.exists() and not target.is_symlink(),
                    'New deployment directory must not exist; no existing files are overwritten.')
    port=ask(tty,'本地监听端口 / Local port','8082')
    manager.require(port.isdecimal() and 1024<=int(port)<=65535,'Port must be 1024–65535.')
    origin=ask(tty,'HTTPS 反代域名（没有则留空） / HTTPS origin (optional)')
    if origin:
        from urllib.parse import urlsplit
        u=urlsplit(origin)
        manager.require(u.scheme=='https' and u.hostname and not u.path and not u.query and not u.fragment
                        and not u.username and not u.password and u.port!=443 and origin=='https://'+u.netloc
                        and not any(c.isspace() or c in '#$' for c in origin),
                        'Use an exact HTTPS origin without a path or trailing slash.')
    tty.write(f'Official image: zxdong262/electerm-web:{OFFICIAL_TAG}\n'
              f'Local address: http://127.0.0.1:{port}\n'
              'A random administrator password will be stored in a private .env file.\n')
    confirm(tty,'创建并启动新服务？ / Create and start this service?')
    target.mkdir(parents=True,mode=0o700,exist_ok=False)
    config=target/'compose.yml'
    # A new project must not accidentally reuse a stopped project's named volume.
    project='electerm-captcha-'+secrets.token_hex(6)
    config.write_text('name: '+project+'\n'+(manager.ROOT/'examples/docker-compose.yml').read_text())
    envfile=target/'.env'
    fd=os.open(envfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f:
        f.write('SERVER_PASS='+secrets.token_urlsafe(32)+'\n')
        f.write('PUBLIC_ORIGIN='+origin+'\n')
        f.write('ELECTERM_WEB_PORT='+port+'\n')
        f.write('ELECTERM_WEB_TAG='+OFFICIAL_TAG+'\n')
    # Caller shell variables must not override new deployment credentials.
    for key in ('SERVER_PASS','PUBLIC_ORIGIN','ELECTERM_WEB_PORT','ELECTERM_WEB_TAG',
                'COMPOSE_PROJECT_NAME','COMPOSE_FILE','COMPOSE_ENV_FILES','COMPOSE_DISABLE_ENV_FILE'):
        os.environ.pop(key,None)
    manager.run('bash',manager.ROOT/'install.sh','docker','install','--compose-file',config)
    tty.write(f'\n部署成功 / Deployed: {origin or f"http://127.0.0.1:{port}"}\n'
              f'管理员密码保存在 / Administrator password saved in: {envfile}\n'
              'Use a trusted HTTPS reverse proxy for remote access.\n')


def wizard(tty):
    sources=source_candidates()
    composes=compose_candidates()
    tty.write('\nElecterm Web CAPTCHA Plus · 一键安装 / Quick setup\n'
              '现有宿主必须已备份，保留主机恢复权限；不会自动提权或安装系统组件。\n'
              'Back up existing data. No automatic privilege escalation or system package installation.\n'
              '  1. 已有 Docker Compose / Existing Compose\n'
              '  2. 已有源码部署 / Existing source host\n'
              '  3. 全新 Docker 部署 / New Docker deployment\n'
              '  0. 退出 / Exit\n')
    default='1' if composes and not sources else '2' if sources and not composes else None
    mode=ask(tty,'选择 / Select',default)
    if mode=='0': return
    if mode=='3': return create_new(tty)
    manager.require(mode in ('1','2'),'Choose 1, 2, 3 or 0.')
    action=ask(tty,'操作 / Action (install/upgrade/status/uninstall)','install')
    manager.require(action in ('install','upgrade','status','uninstall'),'Invalid action.')
    args=[]
    if mode=='1':
        path=choose_path(tty,composes,'Compose file')
        args=['docker',action,'--compose-file',str(path)]
        project=compose_project(path)
        if project: args+=['--project-name',project]
        if action!='status':
            confirm(tty,'确认已备份，允许重建选定容器？ / Backed up and allow selected service recreation?')
    else:
        host=choose_path(tty,sources,'Electerm Web directory')
        args=['source',action,'--host',str(host)]
        if action!='status':
            unit=ask(tty,'systemd 服务名（手动停机则留空） / systemd unit (blank if stopped)')
            if unit:
                args+=['--systemd',unit]
                confirm(tty,'确认已备份，允许停止并重启该服务？ / Backed up and allow service restart?')
            else:
                confirm(tty,'确认已备份且宿主已经停止？ / Backed up and host is stopped?')
                args+=['--stopped']
    if action in ('install','upgrade') and ask(tty,'安装可选天爱 Java？ / Prepare optional Tianai Java? (y/N)','N').lower() in ('y','yes'):
        args+=['--tianai']
    manager.run('bash',manager.ROOT/'install.sh',*args)


def main():
    try:
        with open('/dev/tty','r',encoding='utf-8') as reader, open('/dev/tty','w',encoding='utf-8',buffering=1) as writer:
            class Terminal:
                readline=reader.readline
                write=writer.write
                flush=writer.flush
            wizard(Terminal())
    except (manager.InstallError,OSError,subprocess.CalledProcessError,ValueError) as exc:
        print('Quick setup:',exc,file=sys.stderr)
        print('Use explicit install.sh source/docker arguments for non-interactive deployment.',file=sys.stderr)
        return 1
    return 0


if __name__=='__main__':
    sys.exit(main())
