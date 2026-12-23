"""Rate limiting status for `electerm-captcha limits` (read-only).

The running extension writes a snapshot of its protection engine to
limits-status.json in its settings directory every 30 seconds
(limits/status-file.js). This module finds and reads that file and renders
it; it never changes anything and never contacts the web service. The file
holds limits, counts and fixed rejection reasons only, never an address, a
session or a secret.
"""

import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from manager import common

FILE = 'limits-status.json'
STALE_SECONDS = 90
# Reads the file inside a container, from the container's own settings
# directory; exit code 3 when there is none.
READ_IN_CONTAINER = (
    "const fs=require('node:fs'),p=require('node:path');"
    "const d=process.env.CAPTCHA_SETTINGS_DIR||(process.env.DB_PATH||'data')+'/captcha-plus';"
    "try{process.stdout.write(fs.readFileSync(p.join(d,'"
    + FILE
    + "'),'utf8'))}catch{process.exit(3)}"
)
DOTENV = (
    "const fs=require('node:fs'),u=require('node:util');let e={};"
    'if(fs.existsSync(process.argv[1]))e=u.parseEnv(fs.readFileSync(process.argv[1],"utf8"));'
    'console.log(JSON.stringify({DB_PATH:e.DB_PATH,CAPTCHA_SETTINGS_DIR:e.CAPTCHA_SETTINGS_DIR}));'
)
REASONS = {
    'ip': ('单 IP 限制', 'per-IP limit'),
    'session': ('单会话限制', 'per-session limit'),
    'account': ('账户退避', 'account backoff'),
    'global': ('全局限制', 'global limit'),
    'provider': ('平台预算', 'provider budget'),
    'concurrency': ('并发限制', 'concurrency limit'),
    'render-budget': ('生成预算', 'rendering budget'),
    'queue': ('队列已满', 'queue full'),
    'overload': ('服务器过载', 'server overload'),
    'login-backoff': ('登录暂停', 'login pause'),
    'ip-ban': ('IP 封禁', 'IP ban'),
}


def settings_dir(host):
    """The settings directory of a source deployment, from its .env."""
    raw = json.loads(common.run('node', '-e', DOTENV, str(Path(host) / '.env'), capture=True))
    settings = raw.get('CAPTCHA_SETTINGS_DIR')
    if settings:
        return Path(settings)
    return (Path(host) / (raw.get('DB_PATH') or 'data') / 'captcha-plus').absolute()


def read(target):
    """The parsed status file of a deployment, or None when there is none."""
    if target.kind == 'docker':
        if not target.service:
            return None
        result = subprocess.run(
            [*target.compose_cmd(), 'exec', '-T', target.service, 'node', '-e', READ_IN_CONTAINER],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            return None
        return json.loads(result.stdout)
    path = settings_dir(target.path) / FILE
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding='utf-8'))


def age(status, now=None):
    """Seconds since the file was written, or None when unknown."""
    try:
        written = datetime.fromisoformat(str(status.get('writtenAt', '')).replace('Z', '+00:00'))
    except ValueError:
        return None
    current = time.time() if now is None else now
    return max(0, int(current - written.replace(tzinfo=written.tzinfo or timezone.utc).timestamp()))


def render(ui, status, now=None):
    """Write the status. Only fixed labels and numbers are shown."""
    seconds = age(status, now)
    ui.write(
        '  '
        + ui.t('状态写入：', 'Written: ')
        + (
            ui.t('未知', 'unknown')
            if seconds is None
            else ui.t(f'{seconds} 秒前', f'{seconds}s ago')
        )
    )
    if seconds is None or seconds > STALE_SECONDS:
        ui.warn(
            ui.t(
                '状态可能已过期：服务未运行、刚重启或未启用管理模式。',
                'The status may be stale: the service is not running, has just restarted, or is not in managed mode.',
            )
        )
    ui.write(
        '  '
        + ui.t('限流：', 'Rate limiting: ')
        + (
            ui.t('已启用', 'on')
            if status.get('enabled')
            else ui.t('仅强制上限', 'mandatory ceilings only')
        )
        + ui.t('（每个进程分别统计）', ' (counted per process)')
    )
    use = status.get('utilization') or {}
    for key, zh, en in (
        ('issue', '签发', 'Issuance'),
        ('verify', '核验', 'Verification'),
        ('login', '登录', 'Sign-in'),
        ('render', '生成', 'Rendering'),
    ):
        item = use.get(key) or {}
        ui.write(
            f'  {ui.t(zh, en)}: {int(item.get("lastMinute", 0))}/{int(item.get("perMinute", 0)) or "-"} '
            + ui.t('每分钟', 'a minute')
        )
    tracked = status.get('tracked') or {}
    capacity = tracked.get('capacity') or {}
    ui.write(
        '  '
        + ui.t('统计中的访问者：', 'Tracked visitors: ')
        + f'{int(tracked.get("clients", 0))}/{int(capacity.get("clients", 0))}'
    )
    account = status.get('account') or {}
    if int(account.get('backoff', 0)) > 0:
        ui.warn(ui.t('账户退避中：', 'Account backoff: ') + f'{int(account["backoff"])}s')
    if (status.get('pressure') or {}).get('saturated'):
        ui.warn(
            ui.t(
                '负载较高：签发接近或达到上限。',
                'Under pressure: issuance is near or at its limits.',
            )
        )
    rejected = (status.get('stats') or {}).get('rejected') or {}
    rows = [(r, v) for r, v in sorted(rejected.items()) if isinstance(v, dict) and v.get('last24h')]
    ui.write('  ' + ui.t('已拒绝（1 分钟 / 1 小时 / 24 小时）：', 'Rejected (1 min / 1 h / 24 h):'))
    if not rows:
        ui.write('    ' + ui.t('无', 'none'))
    for reason, v in rows:
        zh, en = REASONS.get(reason, (reason, reason))
        ui.write(
            f'    {ui.t(zh, en)}: {int(v.get("lastMinute", 0))} / {int(v.get("lastHour", 0))} / {int(v.get("last24h", 0))}'
        )
