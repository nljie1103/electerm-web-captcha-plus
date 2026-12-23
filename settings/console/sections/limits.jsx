// Rate limiting and resource protection: the limits (basic and advanced),
// a draft-only "Restore recommended defaults", validation that matches the
// server, warnings for multi-CAPTCHA policies, and the live dashboard
// (GET api/limits). See docs/rate-limiting.md.
import React, { useEffect, useState } from 'react'
import { Alert, Button, Input, Space, Switch, Tag } from 'antd'
import { limitDefaults, limitFields } from '../../../limits/catalog.js'
import { invalidLimitField, limitWarnings } from '../../../limits/policy.js'
import { useConsole } from '../context.js'

// Rows of a limits table: label, then the per-second, per-minute and
// concurrency fields (null where a row has none).
const basicRows = [
  ['Per IP', '单 IP', [
    ['CAPTCHA issuance', '验证码签发', 'RL_IP_ISSUE_PER_SECOND', 'RL_IP_ISSUE_PER_MINUTE', 'RL_IP_ISSUE_CONCURRENCY'],
    ['CAPTCHA verification', '验证码核验', 'RL_IP_VERIFY_PER_SECOND', 'RL_IP_VERIFY_PER_MINUTE', 'RL_IP_VERIFY_CONCURRENCY'],
    ['Sign-in submissions', '登录提交', 'RL_IP_LOGIN_PER_SECOND', 'RL_IP_LOGIN_PER_MINUTE', 'RL_IP_LOGIN_CONCURRENCY']
  ]],
  ['Per browser session', '单浏览器会话', [
    ['CAPTCHA issuance', '验证码签发', 'RL_SESSION_ISSUE_PER_SECOND', 'RL_SESSION_ISSUE_PER_MINUTE', null],
    ['CAPTCHA verification', '验证码核验', null, 'RL_SESSION_VERIFY_PER_MINUTE', null]
  ]],
  ['All visitors (global)', '全局（所有访问者）', [
    ['CAPTCHA issuance', '验证码签发', 'RL_GLOBAL_ISSUE_PER_SECOND', 'RL_GLOBAL_ISSUE_PER_MINUTE', 'RL_GENERATION_CONCURRENCY'],
    ['CAPTCHA verification', '验证码核验', 'RL_GLOBAL_VERIFY_PER_SECOND', 'RL_GLOBAL_VERIFY_PER_MINUTE', 'RL_VERIFICATION_CONCURRENCY'],
    ['Sign-in submissions', '登录提交', 'RL_GLOBAL_LOGIN_PER_SECOND', 'RL_GLOBAL_LOGIN_PER_MINUTE', 'RL_LOGIN_CONCURRENCY'],
    ['Local CAPTCHA rendering (weighted)', '本地验证码生成（加权）', 'RL_RENDER_PER_SECOND', 'RL_RENDER_PER_MINUTE', 'RL_RENDER_CONCURRENCY']
  ]]
]
const advancedRows = [
  ['Regeneration of one CAPTCHA part', '单个验证码部件重新生成', [
    ['Per IP', '单 IP', 'RL_IP_REGENERATE_PER_SECOND', 'RL_IP_REGENERATE_PER_MINUTE', null],
    ['All visitors (global)', '全局', 'RL_GLOBAL_REGENERATE_PER_SECOND', 'RL_GLOBAL_REGENERATE_PER_MINUTE', null]
  ]],
  ['Providers (global)', '验证码平台（全局）', [
    ['Character image (native)', '字符图形（原生）', 'RL_NATIVE_PER_SECOND', 'RL_NATIVE_PER_MINUTE', 'RL_NATIVE_CONCURRENCY'],
    ['Character image (JavaScript)', '字符图形（纯 JavaScript）', 'RL_JS_PER_SECOND', 'RL_JS_PER_MINUTE', 'RL_JS_CONCURRENCY'],
    ['Slider', '滑块', 'RL_SLIDER_PER_SECOND', 'RL_SLIDER_PER_MINUTE', 'RL_SLIDER_CONCURRENCY'],
    ['ALTCHA', 'ALTCHA', 'RL_ALTCHA_PER_SECOND', 'RL_ALTCHA_PER_MINUTE', 'RL_ALTCHA_CONCURRENCY'],
    ['Tianai generation', '天爱生成', 'RL_TIANAI_GENERATE_PER_SECOND', 'RL_TIANAI_GENERATE_PER_MINUTE', 'RL_TIANAI_GENERATE_CONCURRENCY'],
    ['Tianai verification', '天爱核验', 'RL_TIANAI_VERIFY_PER_SECOND', 'RL_TIANAI_VERIFY_PER_MINUTE', 'RL_TIANAI_VERIFY_CONCURRENCY'],
    ['Commercial verification (each provider)', '商业平台核验（每个平台）', 'RL_COMMERCIAL_VERIFY_PER_SECOND', 'RL_COMMERCIAL_VERIFY_PER_MINUTE', 'RL_COMMERCIAL_VERIFY_CONCURRENCY']
  ]]
]
const singles = [
  ['Weights of local CAPTCHA work', '本地验证码资源权重', [
    ['RL_WEIGHT_NATIVE', 'Character image (native)', '字符图形（原生）'],
    ['RL_WEIGHT_JS', 'Character image (JavaScript)', '字符图形（纯 JavaScript）'],
    ['RL_WEIGHT_SLIDER', 'Slider', '滑块'],
    ['RL_WEIGHT_ALTCHA', 'ALTCHA', 'ALTCHA'],
    ['RL_WEIGHT_TIANAI', 'Tianai', '天爱']
  ]],
  ['Queue and server load', '排队与服务器负载', [
    ['RL_QUEUE_LENGTH', 'Waiting requests (0 = none)', '排队请求数（0 = 不排队）'],
    ['RL_QUEUE_WAIT_SECONDS', 'Longest wait (seconds)', '最长等待（秒）'],
    ['RL_EVENT_LOOP_LIMIT_MS', 'Event loop delay limit (ms)', '事件循环延迟上限（毫秒）']
  ]],
  ['Two-factor and email', '二次验证与邮件', [
    ['RL_MFA_IP_PER_MINUTE', 'Codes per IP a minute', '单 IP 每分钟验证码次数'],
    ['RL_MFA_GLOBAL_PER_MINUTE', 'Codes a minute (global)', '全局每分钟验证码次数'],
    ['RL_RECOVERY_GLOBAL_PER_MINUTE', 'Recovery codes a minute (global)', '全局每分钟恢复码次数'],
    ['RL_EMAIL_IP_PER_HOUR', 'Emails per IP an hour', '单 IP 每小时邮件数'],
    ['RL_EMAIL_GLOBAL_PER_HOUR', 'Emails an hour (global)', '全局每小时邮件数']
  ]],
  ['Health checks', '健康检查', [
    ['RL_HEALTH_PER_MINUTE', 'Probes a minute', '每分钟探测次数'],
    ['RL_HEALTH_CONCURRENCY', 'Concurrent probes', '并发探测数']
  ]]
]
const accountFields = [
  ['RL_ACCOUNT_FAILURES', 'Failures before backoff', '开始退避前的失败次数'],
  ['RL_ACCOUNT_WINDOW_SECONDS', 'Window (seconds)', '统计周期（秒）'],
  ['RL_ACCOUNT_MAX_DELAY_SECONDS', 'Longest backoff (seconds)', '最长退避（秒）']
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
const warningText = {
  'render-budget-too-small': ['The rendering budget is smaller than one sign-in with the selected CAPTCHAs needs.', '本地生成预算小于一次登录所选验证码需要的量。'],
  'provider-budget-too-small': ['A provider budget is smaller than one sign-in with the selected CAPTCHAs needs.', '某个平台的预算小于一次登录所需的量。'],
  'verify-per-second-too-small': ['Per-IP verifications a second are fewer than the selected CAPTCHA parts; a quick visitor may be refused.', '单 IP 每秒核验次数少于所选验证码部件数，操作较快的访问者可能被拒绝。'],
  'verify-per-minute-too-small': ['Per-IP verifications a minute leave no room for a retry with the selected CAPTCHAs.', '单 IP 每分钟核验次数不足以在所选验证码下重试一次。'],
  'issue-per-minute-too-small': ['Per-IP issuance a minute is too small for the parts that load on demand.', '单 IP 每分钟签发次数不足以加载按需生成的部件。'],
  'regenerate-per-minute-too-small': ['Per-IP regeneration a minute is smaller than the parts that load on demand.', '单 IP 每分钟重新生成次数少于按需生成的部件数。'],
  'session-verify-too-small': ['Per-session verifications a minute leave no room for a retry.', '单会话每分钟核验次数不足以重试。'],
  'policy-disabled': ['Optional limits are off: per-client limits do not apply; global, provider and concurrency ceilings still do.', '可选限流已关闭：不再按访问者限流，但全局、平台与并发的强制上限仍然生效。']
}

export default function LimitsSection() {
  const { activeSection, busy, data, policy, t, update } = useConsole()
  const [advanced, setAdvanced] = useState(false)
  const [status, setStatus] = useState(null)
  const [statusError, setStatusError] = useState(false)
  const active = activeSection === 'limits'
  const refresh = async () => {
    try {
      const response = await fetch('api/limits', { credentials: 'same-origin', cache: 'no-store' })
      if (!response.ok) throw new Error('limits')
      setStatus(await response.json())
      setStatusError(false)
    } catch { setStatusError(true) }
  }
  useEffect(() => {
    if (!active) return
    refresh()
    const timer = setInterval(refresh, 10_000)
    return () => clearInterval(timer)
  }, [active])
  if (!active || !data) return null
  const value = key => String(policy[key] ?? limitDefaults[key])
  const invalid = invalidLimitField(policy)
  const warnings = invalid ? [] : limitWarnings(policy)
  const hint = (key) => {
    const spec = limitFields[key]
    return spec.range[0] + '–' + spec.range[1] + (spec.zero === 'off' ? t(', 0 = off', '，0 = 不限制') : spec.zero === 'none' ? t(', 0 = none', '，0 = 无') : '')
  }
  const number = (key, label) => (
    <Input
      key={key}
      aria-label={label}
      status={invalid === key ? 'error' : undefined}
      type="number"
      min={limitFields[key].range[0]}
      max={limitFields[key].range[1]}
      value={value(key)}
      disabled={busy}
      title={hint(key)}
      onChange={e => update(key, e.target.value)}
    />
  )
  const table = ([title, zh, rows]) => (
    <div className="console-limit-card" key={title}>
      <strong>{t(title, zh)}</strong>
      <table className="console-rate-table">
        <thead><tr><th>{t('Operation', '操作')}</th><th>{t('Per second', '每秒')}</th><th>{t('Per minute', '每分钟')}</th><th>{t('Concurrent', '并发')}</th></tr></thead>
        <tbody>
          {rows.map(([en, cn, ...keys]) => (
            <tr key={en}>
              <td>{t(en, cn)}</td>
              {keys.map((key, i) => <td key={i}>{key ? number(key, t(title, zh) + ' · ' + t(en, cn) + ' · ' + [t('Per second', '每秒'), t('Per minute', '每分钟'), t('Concurrent', '并发')][i]) : <span className="plus-security-muted">—</span>}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
  const grid = ([title, zh, fields]) => (
    <div className="console-limit-card" key={title}>
      <strong>{t(title, zh)}</strong>
      <div className="console-limit-grid">{fields.map(([key, en, cn]) => <label key={key}>{t(en, cn)} <span className="plus-security-muted">({hint(key)})</span>{number(key, t(title, zh) + ' · ' + t(en, cn))}</label>)}</div>
    </div>
  )
  const restoreDefaults = () => {
    for (const key of Object.keys(limitFields)) if (value(key) !== limitDefaults[key]) update(key, limitDefaults[key])
  }
  const stats = status?.stats
  const received = span => Object.values(stats?.received || {}).reduce((sum, v) => sum + (v[span] || 0), 0)
  const use = (label, item) => item && <Tag key={label}>{label}: {item.lastMinute}/{item.perMinute || '∞'} {t('a minute', '每分钟')}</Tag>
  return (
    <>
      <section className="plus-security-section">
        <div className="plus-security-heading">
          <h3>{t('Rate limiting', '限流')}</h3>
          <Switch aria-label={t('Enable rate limiting', '启用限流')} checked={value('RATE_LIMIT_ENABLED') === '1'} disabled={busy} onChange={v => update('RATE_LIMIT_ENABLED', v ? '1' : '0')} />
        </div>
        <p className="plus-security-muted">{t('Limits how often each visitor and all visitors together can request, verify and submit CAPTCHAs, and how much server work runs at once. Turning it off removes only per-visitor limits; the mandatory global, provider and concurrency ceilings always apply.', '限制单个访问者及所有访问者请求、核验和提交验证码的频率，以及同时运行的服务器工作量。关闭后只取消按访问者的限制；全局、平台和并发的强制上限始终生效。')}</p>
        <Space wrap>
          <Space><Switch aria-label={t('Record rate limiting in the audit log', '在审计日志中记录限流')} checked={value('RATE_LIMIT_AUDIT') === '1'} disabled={busy} onChange={v => update('RATE_LIMIT_AUDIT', v ? '1' : '0')} />{t('Audit log entries (at most one every five minutes)', '审计记录（最多每五分钟一条）')}</Space>
          <Button size="small" disabled={busy} onClick={restoreDefaults}>{t('Restore recommended defaults', '恢复推荐默认值')}</Button>
        </Space>
        {invalid && <Alert type="error" showIcon message={t('Check this limit: it is out of range or contradicts another one (a per-second limit above its per-minute limit, or a per-IP concurrency above the global one).', '请检查此项：超出范围或与其他项矛盾（每秒限制大于每分钟限制，或单 IP 并发大于全局并发）。') + ' ' + invalid} />}
        {warnings.map(w => <Alert key={w.code + (w.resource || '')} type="warning" showIcon message={t(...(warningText[w.code] || [w.code, w.code]))} />)}
        {basicRows.map(table)}
        <div className="console-limit-card">
          <Space><Switch aria-label={t('Account protection', '账户保护')} checked={value('RL_ACCOUNT_PROTECTION') === '1'} disabled={busy} onChange={v => update('RL_ACCOUNT_PROTECTION', v ? '1' : '0')} />{t('Account protection: increasing wait after failed sign-ins that passed the CAPTCHA (allowlisted addresses are exempt)', '账户保护：通过验证码后仍登录失败时逐步延长等待（白名单地址除外）')}</Space>
          <div className="console-limit-grid">{accountFields.map(([key, en, cn]) => <label key={key}>{t(en, cn)} <span className="plus-security-muted">({hint(key)})</span>{number(key, t(en, cn))}</label>)}</div>
        </div>
        <div className="console-limit-card">
          <label>{t('IPv6 addresses counted together (prefix length)', 'IPv6 地址合并统计（前缀长度）')} <span className="plus-security-muted">({hint('RL_IPV6_PREFIX')})</span>{number('RL_IPV6_PREFIX', t('IPv6 prefix length', 'IPv6 前缀长度'))}</label>
        </div>
        <Button size="small" type="link" onClick={() => setAdvanced(!advanced)}>{advanced ? t('Hide advanced settings', '收起高级设置') : t('Show advanced settings', '显示高级设置')}</Button>
        {advanced && <>{advancedRows.map(table)}{singles.map(grid)}</>}
      </section>
      <section className="plus-security-section">
        <div className="plus-security-heading">
          <h3>{t('Protection status', '防护状态')}</h3>
          <Button size="small" onClick={refresh}>{t('Refresh', '刷新')}</Button>
        </div>
        <p className="plus-security-muted">{t('Counts for this process since it started. They are kept in memory and start again after a restart; several instances each count separately.', '当前进程自启动以来的统计，保存在内存中，重启后重新计数；多个实例分别计数。')}</p>
        {statusError && <Alert type="warning" showIcon message={t('Unable to read the protection status.', '无法读取防护状态。')} />}
        {status && (
          <>
            <Space wrap>
              <Tag color={status.enabled ? 'green' : 'orange'}>{status.enabled ? t('Rate limiting on', '限流已启用') : t('Only mandatory ceilings', '仅强制上限')}</Tag>
              {status.pressure?.saturated && <Tag color="red">{t('Under pressure', '负载较高')}</Tag>}
              {status.account?.backoff > 0 && <Tag color="orange">{t('Account backoff', '账户退避')}: {status.account.backoff}s</Tag>}
              <Tag>{t('Tracked visitors', '统计中的访问者')}: {status.tracked?.clients}/{status.tracked?.capacity?.clients}</Tag>
            </Space>
            <Space wrap>
              {use(t('Issuance', '签发'), status.utilization?.issue)}
              {use(t('Verification', '核验'), status.utilization?.verify)}
              {use(t('Sign-in', '登录'), status.utilization?.login)}
              {use(t('Rendering', '生成'), status.utilization?.render)}
            </Space>
            {stats && (
              <table className="console-rate-table">
                <thead><tr><th>{t('Rejected', '已拒绝')}</th><th>{t('Last minute', '近1分钟')}</th><th>{t('Last hour', '近1小时')}</th><th>{t('Last 24 hours', '近24小时')}</th></tr></thead>
                <tbody>
                  <tr><td>{t('All requests received', '收到的全部请求')}</td><td>{received('lastMinute')}</td><td>{received('lastHour')}</td><td>{received('last24h')}</td></tr>
                  {Object.entries(stats.rejected || {}).filter(([, v]) => v.last24h > 0).map(([reason, v]) => <tr key={reason}><td>{t(...(reasons[reason] || [reason, reason]))}</td><td>{v.lastMinute}</td><td>{v.lastHour}</td><td>{v.last24h}</td></tr>)}
                </tbody>
              </table>
            )}
          </>
        )}
      </section>
    </>
  )
}
