"""Words for captcha/diagnosis.js in the host terminal.

The running service puts five separate facts about each commercial CAPTCHA
into its status file: whether a browser brought back an answer, whether this
server reaches the vendor, whether the verification interface answers, whether
a person really passed, and what the fallback would do. One code says what to
do next. The console has its own texts in settings/captcha-diagnosis.js.
"""

from datetime import datetime

# fact: (Chinese, English)
FACTS = {
    'browser': ('浏览器组件', 'widget in a browser'),
    'server': ('服务器连接平台', 'vendor reached by this server'),
    'interface': ('核验接口', 'verification interface'),
    'verified': ('真实通过', 'passed by a person'),
    'fallback': ('备用验证', 'fallback'),
}
STATES = {
    'browser': {
        'answered': ('已加载并交回结果', 'loaded and answered'),
        'no-answer-yet': ('已下发，尚无结果', 'shown, no answer yet'),
        'not-seen': ('未观察到', 'not seen'),
    },
    'server': {
        'reached': ('可连接', 'reached'),
        'unreachable': ('无响应', 'no answer'),
        'service-error': ('平台返回服务错误', 'server error'),
        'rate-limited': ('被平台限流', 'rate limited'),
        'unclear': ('响应无法识别', 'unclear answer'),
        'not-checked': ('未探测', 'not checked'),
    },
    'interface': {
        'answers': ('有响应', 'answers'),
        'service-error': ('返回服务错误', 'server error'),
        'unconfirmed': ('无法确认', 'cannot tell'),
        'not-checked': ('未探测', 'not checked'),
    },
    'verified': {
        'yes': ('有', 'yes'),
        'not-seen': ('启动以来没有', 'not since the start'),
    },
    'fallback': {
        'off': ('未开启', 'off'),
        'not-included': ('未包含此平台', 'not included'),
        'no-hostname': ('不可用：未设置登录域名', 'no: login hostname not set'),
        'waiting': ('已就绪，确认故障后启用', 'ready for an outage'),
        'active': ('使用中', 'in use'),
        'no-renderer': (
            '需要但无可用渲染器，已拒绝登录',
            'needed, but no renderer works: sign-in refused',
        ),
    },
}
# advice: (level for doctor, Chinese, English)
ADVICE = {
    'none': ('ok', '无需处理', 'nothing to do'),
    'test': (
        'ok',
        '尚无证据，请在安全控制台运行一次测试',
        'no evidence yet, run a test in the security console',
    ),
    'keys': (
        'error',
        '平台拒绝了密钥、账号或本服务器，请核对后重新测试',
        'the vendor refuses the key, the account or this server; check them and test',
    ),
    'hostname': (
        'warn',
        '收到来自未列出域名的结果，请核对控制台与平台后台的域名设置',
        'an answer came from a hostname that is not listed; check the hostnames here and at the vendor',
    ),
    'network': (
        'error',
        '本服务器无法得到平台响应，请检查出站网络、DNS 与防火墙；无法登录时运行 electerm-captcha recover-captcha',
        'this server gets no answer; check its outgoing network, DNS and firewall; if nobody can sign in, run electerm-captcha recover-captcha',
    ),
    'vendor': (
        'error',
        '平台返回服务错误，请稍候并查看平台公告；无法登录时运行 electerm-captcha recover-captcha',
        'the vendor answers with a server error; wait and see its status page; if nobody can sign in, run electerm-captcha recover-captcha',
    ),
    'quota': (
        'warn',
        '平台限制了请求频率，请检查配额与账单',
        'the vendor limits the requests; check the quota and the bill',
    ),
    'bypass': (
        'warn',
        '极验处于容灾放行状态，没有真正核验，相关结果不予通过，请稍后重试',
        'GeeTest is in its emergency mode and verifies nobody; such answers are refused; retry later',
    ),
    'browser': (
        'warn',
        '多次下发但没有浏览器交回结果，请在控制台的测试窗口查看加载错误',
        'shown several times but never answered; look at the loading error in the test window of the console',
    ),
    'retry': (
        'ok',
        '平台有响应，但尚无人通过，请重试或运行测试',
        'it answered, but nobody passed yet; try again or run a test',
    ),
}


def _time(at):
    if not isinstance(at, (int, float)) or at <= 0:
        return ''
    return datetime.fromtimestamp(at / 1000).strftime('%m-%d %H:%M')


def level(found):
    return ADVICE.get((found or {}).get('advice'), ('ok',))[0]


def facts(ui, found):
    """'browser: loaded (01-02 10:00); …' of one provider, or ''."""
    parts = []
    for fact, (zh, en) in FACTS.items():
        item = (found or {}).get(fact) or {}
        text = STATES[fact].get(item.get('state'))
        if text:
            at = _time(item.get('at'))
            parts.append(ui.t(f'{zh}：{text[0]}', f'{en}: {text[1]}') + (f' ({at})' if at else ''))
    return ui.t('；', '; ').join(parts)


def advice(ui, found):
    text = ADVICE.get((found or {}).get('advice'))
    return ui.t(text[1], text[2]) if text else ''
