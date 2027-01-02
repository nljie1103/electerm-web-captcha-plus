// What the limits do right now, from the same figures as `electerm-captcha
// limits` in the host terminal (index.js limitView): use against every limit
// a second and a minute, work running at once, bans and pauses, and what was
// received and refused. Counts only; nothing here names a visitor.
import React from 'react'
import { Alert, Tag } from 'antd'

export const operations = [
  ['issue', 'CAPTCHA issuance', '验证码签发', 'generation'],
  ['regenerate', 'Regeneration of one part', '单个部件重新生成', null],
  ['verify', 'CAPTCHA verification', '验证码核验', 'verification'],
  ['login', 'Sign-in submissions', '登录提交', 'login'],
  ['render', 'Local CAPTCHA rendering (weighted)', '本地验证码生成（加权）', 'render']
]
const resources = [
  ['native', 'Character image (native)', '字符图形（原生）'],
  ['js', 'Character image (JavaScript)', '字符图形（纯 JavaScript）'],
  ['slider', 'Slider', '滑块'],
  ['altcha', 'ALTCHA', 'ALTCHA'],
  ['tianai', 'Tianai generation', '天爱生成']
]
const commercial = [
  ['turnstile', 'Cloudflare Turnstile', 'Cloudflare Turnstile'],
  ['hcaptcha', 'hCaptcha', 'hCaptcha'],
  ['recaptcha', 'Google reCAPTCHA', 'Google reCAPTCHA'],
  ['tencent', 'Tencent Cloud CAPTCHA', '腾讯云验证码'],
  ['geetest', 'GeeTest GT4', '极验四代验证码']
]
const requests = [
  ['issue', 'CAPTCHA issuance', '验证码签发'],
  ['regenerate', 'Regeneration of one part', '单个部件重新生成'],
  ['verify', 'CAPTCHA verification', '验证码核验'],
  ['login', 'Sign-in submissions', '登录提交'],
  ['mfa', 'Second-factor codes', '二次验证码'],
  ['email', 'Emails', '邮件'],
  ['health', 'Health checks', '健康检查']
]
const reasons = {
  'ip': ['Per-IP limit', '单 IP 限制'],
  'session': ['Per-session limit', '单会话限制'],
  'account': ['Account backoff', '账户退避'],
  'global': ['Global limit', '全局限制'],
  'provider': ['Provider budget', '平台预算'],
  'concurrency': ['Concurrency limit', '并发限制'],
  'render-budget': ['Rendering budget', '生成预算'],
  'queue': ['Queue full', '队列已满'],
  'overload': ['Server overload', '服务器过载'],
  'login-backoff': ['Login pause', '登录暂停'],
  'ip-ban': ['IP ban', 'IP 封禁']
}
// Who waits after failed sign-ins (login/visitor-budget.js).
const hostDelay = {
  'per-visitor': ['green', 'Sign-in delay: each visitor on its own', '登录失败等待：按访问者分别计算'],
  'shared-unknown-visitors': ['orange', 'Sign-in delay: shared by all visitors of a reverse proxy; repair the proxy IP to separate them', '登录失败等待：反向代理后的访问者共用，修复代理 IP 后可分别计算'],
  'shared-host-not-known': ['orange', 'Sign-in delay: shared by all visitors of a reverse proxy; not yet checked with this Electerm Web version', '登录失败等待：反向代理后的访问者共用，尚未核对此版本的 Electerm Web']
}
const spans = ['lastMinute', 'lastHour', 'last24h']

/** Totals of a statistics group for the three spans. */
export const totals = group => spans.map(span => Object.values(group || {}).reduce((sum, item) => sum + (item[span] || 0), 0))

export default function LimitStatus({ status, t }) {
  const use = status.utilization || {}
  const gates = status.concurrency || {}
  const bans = status.bans || {}
  const { ipBan = {}, globalPause = {} } = bans
  const pressure = status.pressure || {}
  const used = (item, count, limit) => item ? item[count] + ' / ' + (item[limit] || t('no limit', '不限')) : '—'
  const running = gate => gate ? gate.active + ' / ' + gate.limit + (gate.queued ? t(', ' + gate.queued + ' waiting', '，排队 ' + gate.queued) : '') : '—'
  const useRow = ([name, en, cn], item, gate) => item && (
    <tr key={name} data-limit={name}>
      <td>{t(en, cn)}</td>
      <td>{used(item, 'lastSecond', 'perSecond')}</td>
      <td>{used(item, 'lastMinute', 'perMinute')}</td>
      <td>{running(gate)}</td>
    </tr>
  )
  const useTable = (title, rows, note) => rows.some(Boolean) && (
    <div className="console-limit-card console-scroll">
      <strong>{title}</strong>
      {note && <span className="plus-security-muted">{note}</span>}
      <table className="console-rate-table">
        <thead><tr><th>{t('Used / limit', '已用 / 上限')}</th><th>{t('Last second', '近 1 秒')}</th><th>{t('Last 60 seconds', '近 60 秒')}</th><th>{t('Running now / limit', '进行中 / 上限')}</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  )
  const countTable = (id, heading, rows) => (
    <div className="console-limit-card console-scroll" data-counts={id}>
      <strong>{heading}</strong>
      <table className="console-rate-table">
        <thead><tr><th>{t('Count', '次数')}</th><th>{t('Last 60 seconds', '近 60 秒')}</th><th>{t('Last hour', '近 1 小时')}</th><th>{t('Last 24 hours', '近 24 小时')}</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  )
  const countRow = (key, label, values, strong) => <tr key={key} data-count={key}><td>{strong ? <strong>{label}</strong> : label}</td>{values.map((value, i) => <td key={spans[i]}>{value}</td>)}</tr>
  const seen = item => item && item.last24h > 0
  const rejected = Object.entries(status.stats?.rejected || {}).filter(([, item]) => seen(item))
  const onOff = on => on ? t('on', '已启用') : t('off', '未启用')
  return (
    <>
      {status.severalProcesses && <Alert type="error" showIcon data-several-processes message={t('Several Electerm Web processes use these settings', '有多个 Electerm Web 进程正在使用同一份设置')} description={t('Sessions, CAPTCHAs and limits are kept per process, so sign-ins fail at random behind a load balancer and limits are multiplied. Run one process per site; a second one can wait with PLUS_SINGLE_ACTIVE=1.', '会话、验证码与限流都按进程保存：经负载均衡访问时登录会随机失败，限流额度也会成倍增加。每个站点请只运行一个进程；需要备用进程时，请设置 PLUS_SINGLE_ACTIVE=1。')} />}
      <div className="console-status-tags">
        <Tag color={status.enabled ? 'green' : 'orange'}>{status.enabled ? t('Rate limiting on', '限流已启用') : t('Only mandatory ceilings', '仅强制上限')}</Tag>
        {pressure.saturated && <Tag color="red">{t('Under pressure', '负载较高')}</Tag>}
        {status.account?.backoff > 0 && <Tag color="orange">{t('Account backoff', '账户退避')}: {status.account.backoff} {t('s', '秒')}</Tag>}
        {hostDelay[status.hostDelay?.mode] && <Tag color={hostDelay[status.hostDelay.mode][0]}>{t(...hostDelay[status.hostDelay.mode].slice(1))}</Tag>}
      </div>
      <dl className="plus-runtime-status" data-limit-facts>
        <dt>{t('Temporary IP bans', '单 IP 临时封禁')}</dt>
        <dd>{onOff(ipBan.enabled)}{ipBan.enabled && ' · ' + t('banned now: ' + ipBan.active, '当前封禁 ' + ipBan.active + ' 个来源')}</dd>
        <dt>{t('Global sign-in pause', '全局暂停登录')}</dt>
        <dd>{onOff(globalPause.enabled)}{globalPause.enabled && ' · ' + (globalPause.seconds ? t(globalPause.seconds + ' s left', '剩余 ' + globalPause.seconds + ' 秒') : t('not triggered', '未触发'))}</dd>
        <dt>{t('Failed sign-ins counted for the account', '账户退避统计中的失败次数')}</dt>
        <dd>{status.account?.recentFailures ?? 0}</dd>
        <dt>{t('Tracked visitors', '统计中的访问者')}</dt>
        <dd>{status.tracked?.clients ?? 0} / {status.tracked?.capacity?.clients ?? '—'}</dd>
        <dt>{t('Event loop delay', '事件循环延迟')}</dt>
        <dd>{pressure.eventLoopDelayMs ?? 0} / {pressure.eventLoopLimitMs ?? '—'} ms</dd>
      </dl>
      {useTable(t('All visitors together', '全部访问者合计'), operations.map(row => useRow(row, use[row[0]], gates[row[3]])))}
      {useTable(t('Local CAPTCHA resources', '本地验证码资源'), resources.map(row => useRow(row, use.resources?.[row[0]], gates['resource:' + row[0]])))}
      {useTable(t('Verification by provider', '各平台核验'), [
        useRow(['tianai-verify', 'Tianai', '天爱'], use.tianaiVerify, gates['tianai-verify']),
        ...commercial.map(row => useRow(row, use.commercialVerify?.[row[0]], gates['commercial:' + row[0]]))
      ], t('Each provider has its own budget.', '每个平台分别计算。'))}
      {countTable('received', t('Requests received', '收到的请求'), [
        ...requests.filter(([name]) => seen(status.stats?.received?.[name])).map(([name, en, cn]) => countRow(name, t(en, cn), spans.map(span => status.stats.received[name][span]))),
        countRow('total', t('All requests', '全部请求'), totals(status.stats?.received), true)
      ])}
      {countTable('rejected', t('Requests refused', '已拒绝的请求'), [
        ...rejected.map(([reason, item]) => countRow(reason, t(...(reasons[reason] || ['Other reason', '其他原因'])), spans.map(span => item[span]))),
        countRow('total', t('All refusals', '全部拒绝'), totals(status.stats?.rejected), true)
      ])}
      {!rejected.length && <Alert type="success" showIcon message={t('Nothing was refused in the last 24 hours.', '近 24 小时内没有拒绝任何请求。')} />}
    </>
  )
}
