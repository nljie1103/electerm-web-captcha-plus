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
OPERATIONS = {
    'issue': ('签发验证', 'Challenge issuance'),
    'regenerate': ('刷新验证', 'Challenge refresh'),
    'verify': ('核验', 'Verification'),
    'login': ('登录', 'Sign-in'),
    'render': ('图片生成', 'Rendering'),
}
RESOURCES = {
    'native': ('原生图片', 'Native images'),
    'js': ('JS 图片', 'JS images'),
    'slider': ('本地滑块', 'Local slider'),
    'altcha': ('ALTCHA', 'ALTCHA'),
    'tianai': ('天爱', 'Tianai'),
}
PROVIDERS = {
    'turnstile': ('Cloudflare Turnstile', 'Cloudflare Turnstile'),
    'hcaptcha': ('hCaptcha', 'hCaptcha'),
    'recaptcha': ('Google reCAPTCHA', 'Google reCAPTCHA'),
    'tencent': ('腾讯云验证码', 'Tencent Cloud CAPTCHA'),
    'geetest': ('极验四代', 'GeeTest GT4'),
}
GATES = {
    'generation': ('生成', 'generation'),
    'verification': ('核验', 'verification'),
    'login': ('登录', 'sign-in'),
    'render': ('图片', 'rendering'),
}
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

# Who waits after failed sign-ins (login/visitor-budget.js): level, Chinese, English.
HOST_DELAY = {
    'per-visitor': (
        'ok',
        '登录失败等待：按访问者分别计算',
        'Sign-in delay: each visitor on its own',
    ),
    'per-address': (
        'ok',
        '登录失败等待：按连接地址分别计算',
        'Sign-in delay: each connection address on its own',
    ),
    'shared-unknown-visitors': (
        'info',
        '登录失败等待：未验证访问者 IP；经反向代理访问时所有访问者共用，修复代理 IP 后可分别计算',
        'Sign-in delay: visitor addresses are not verified; behind a reverse proxy all visitors share it until the proxy IP is repaired',
    ),
    'shared-host-not-known': (
        'warn',
        '登录失败等待：反向代理后的访问者共用，尚未核对此版本的 Electerm Web；请升级 CAPTCHA Plus',
        'Sign-in delay: shared by all visitors of a reverse proxy, because this Electerm Web version has not been checked; upgrade CAPTCHA Plus',
    ),
}

# Seen by the extension itself (runtime/instances.js).
SEVERAL = (
    '有多个 Electerm Web 进程正在使用同一份设置：会话、验证码与限流按进程保存，经负载均衡访问时登录会随机失败；'
    '每个站点请只运行一个进程（备用进程：PLUS_SINGLE_ACTIVE=1）',
    'Several Electerm Web processes use these settings: sessions, CAPTCHAs and limits are kept per process, so sign-ins '
    'fail at random behind a load balancer; run one process per site (a waiting second one: PLUS_SINGLE_ACTIVE=1)',
)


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


def _int(value):
    return int(value) if isinstance(value, (int, float)) and value == value else 0


def _use(item, gate=None):
    text = (
        f'{_int(item.get("lastSecond"))}/{_int(item.get("perSecond")) or "-"} · '
        f'{_int(item.get("lastMinute"))}/{_int(item.get("perMinute")) or "-"}'
    )
    if isinstance(gate, dict):
        text += f' · {_int(gate.get("active"))}/{_int(gate.get("limit"))}'
    return text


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
    if status.get('severalProcesses'):
        ui.write('  ' + ui.paint('31', ui.t(*SEVERAL)))
    delay = HOST_DELAY.get((status.get('hostDelay') or {}).get('mode'))
    if delay:
        ui.write('  ' + ui.t(delay[1], delay[2]))
    policy = status.get('policy') or {}
    use = status.get('utilization') or {}

    def name(table, key):
        zh, en = table.get(key, (key, key))
        return ui.t(zh, en)

    def off(value):
        return str(value) if value else ui.t('不限', 'none')

    per_ip = policy.get('ip') or {}
    if per_ip:
        ui.write(
            ui.t(
                '  单 IP 限制（每秒、每分钟、并发）：',
                '  Per-IP limits (per second, per minute, concurrent):',
            )
        )
        for key in ('issue', 'regenerate', 'verify', 'login'):
            rule = per_ip.get(key)
            if isinstance(rule, dict):
                ui.write(
                    f'    {name(OPERATIONS, key)}: {off(_int(rule.get("second")))} / '
                    f'{off(_int(rule.get("minute")))} / {off(_int(per_ip[key + "Concurrency"])) if key + "Concurrency" in per_ip else "-"}'
                )
    ui.write(
        ui.t(
            '  全局限制（已用 / 上限，每秒 · 每分钟）：',
            '  Global limits (used / limit, per second · per minute):',
        )
    )
    for key in OPERATIONS:
        item = use.get(key)
        if isinstance(item, dict):
            ui.write(f'    {name(OPERATIONS, key)}: ' + _use(item))
    gates = status.get('concurrency') or {}
    resources = use.get('resources') or {}
    if resources:
        ui.write(
            ui.t(
                '  资源消耗限制（每秒 · 每分钟 · 并发）：',
                '  Resource budgets (per second · per minute · running now):',
            )
        )
        for key, item in resources.items():
            if isinstance(item, dict):
                ui.write(f'    {name(RESOURCES, key)}: ' + _use(item, gates.get('resource:' + key)))
    vendors = use.get('commercialVerify') or {}
    if vendors or isinstance(use.get('tianaiVerify'), dict):
        ui.write(
            ui.t(
                '  各平台核验（每秒 · 每分钟 · 并发）：',
                '  Verification by provider (per second · per minute · running now):',
            )
        )
        if isinstance(use.get('tianaiVerify'), dict):
            ui.write(
                f'    {name(RESOURCES, "tianai")}: '
                + _use(use['tianaiVerify'], gates.get('tianai-verify'))
            )
        for key, item in vendors.items():
            if isinstance(item, dict) and key in PROVIDERS:
                ui.write(
                    f'    {name(PROVIDERS, key)}: ' + _use(item, gates.get('commercial:' + key))
                )
    if gates:
        ui.write(
            '  '
            + ui.t('并发（进行中 / 上限，排队）：', 'Concurrency (running / limit, queued): ')
            + ' · '.join(
                f'{name(GATES, key)} {_int(g.get("active"))}/{_int(g.get("limit"))}, {_int(g.get("queued"))}'
                for key, g in gates.items()
                if isinstance(g, dict) and key in GATES
            )
        )
    tracked = status.get('tracked') or {}
    capacity = tracked.get('capacity') or {}
    ui.write(
        '  '
        + ui.t('统计中的访问者：', 'Tracked visitors: ')
        + f'{_int(tracked.get("clients"))}/{_int(capacity.get("clients"))}'
    )
    bans = status.get('bans') or {}
    if bans:
        ban, pause = bans.get('ipBan') or {}, bans.get('globalPause') or {}
        ui.write(
            '  '
            + ui.t('登录失败临时封禁：', 'Temporary bans after failed sign-ins: ')
            + (
                ui.t(
                    f'已启用，当前 {_int(ban.get("active"))} 个来源',
                    f'on, {_int(ban.get("active"))} sources now',
                )
                if ban.get('enabled')
                else ui.t('未启用', 'off')
            )
        )
        ui.write(
            '  '
            + ui.t('全局登录暂停：', 'Global sign-in pause: ')
            + (
                (
                    ui.t(
                        f'生效中，剩余 {_int(pause.get("seconds"))} 秒',
                        f'active, {_int(pause.get("seconds"))}s left',
                    )
                    if _int(pause.get('seconds'))
                    else ui.t('已启用，未触发', 'on, not triggered')
                )
                if pause.get('enabled')
                else ui.t('未启用', 'off')
            )
        )
    account = status.get('account') or {}
    if _int(account.get('backoff')) > 0:
        ui.warn(ui.t('账户退避中：', 'Account backoff: ') + f'{_int(account["backoff"])}s')
    pressure = status.get('pressure') or {}
    ui.write(
        '  '
        + ui.t('过载保护：', 'Overload protection: ')
        + ui.t('事件循环延迟 ', 'event loop delay ')
        + f'{_int(pressure.get("eventLoopDelayMs"))}/{_int(pressure.get("eventLoopLimitMs"))} ms'
    )
    if pressure.get('saturated'):
        ui.warn(
            ui.t(
                '负载较高：签发接近或达到上限。',
                'Under pressure: issuance is near or at its limits.',
            )
        )
    stats = status.get('stats') or {}
    received = [v for v in (stats.get('received') or {}).values() if isinstance(v, dict)]
    if received:
        ui.write(
            '  '
            + ui.t('收到的请求（1 分钟 / 1 小时 / 24 小时）：', 'Received (1 min / 1 h / 24 h): ')
            + ' / '.join(
                str(sum(_int(v.get(span)) for v in received))
                for span in ('lastMinute', 'lastHour', 'last24h')
            )
        )
    rejected = stats.get('rejected') or {}
    rows = [(r, v) for r, v in sorted(rejected.items()) if isinstance(v, dict) and v.get('last24h')]
    ui.write('  ' + ui.t('已拒绝（1 分钟 / 1 小时 / 24 小时）：', 'Rejected (1 min / 1 h / 24 h):'))
    if not rows:
        ui.write('    ' + ui.t('无', 'none'))
    for reason, v in rows:
        zh, en = REASONS.get(reason, (reason, reason))
        ui.write(
            f'    {ui.t(zh, en)}: {int(v.get("lastMinute", 0))} / {int(v.get("lastHour", 0))} / {int(v.get("last24h", 0))}'
        )
