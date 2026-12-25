import React from 'react'

const paths = {
  deployment: <><rect x="3" y="4" width="18" height="7" rx="2" /><rect x="3" y="14" width="18" height="7" rx="2" /><path d="M7 7.5h.01M7 17.5h.01M11 7.5h6M11 17.5h6" /></>,
  overview: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
  captcha: <><path d="M12 22s8-4 8-11V5l-8-3-8 3v6c0 7 8 11 8 11Z" /><path d="m9 12 2 2 4-4" /></>,
  mfa: <><rect x="5" y="10" width="14" height="11" rx="2" /><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 4v3" /></>,
  limits: <><path d="M4 18a8 8 0 1 1 16 0" /><path d="m12 18 4-6" /><path d="M8 18h.01M16 18h.01" /></>,
  network: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3a15 15 0 0 1 0 18 15 15 0 0 1 0-18Z" /></>,
  audit: <><rect x="5" y="3" width="14" height="18" rx="2" /><path d="M9 8h6M9 12h6M9 16h4" /></>,
  arrow: <><path d="M5 12h14m-6-6 6 6-6 6" /></>,
  back: <path d="M19 12H5m6-6-6 6 6 6" />,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19" /></>,
  moon: <path d="M21 13a9 9 0 1 1-10-10 7 7 0 0 0 10 10Z" />,
  refresh: <><path d="M20 7v5h-5M20 12a8 8 0 1 0-2 5" /></>,
  update: <><path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5" /></>,
  key: <><circle cx="8" cy="9" r="4" /><path d="m11 12 9 9m-3-3 2-2m-5-1 2-2" /></>
}
export function Glyph({ name, size = 19 }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>
}
export const sections = [
  ['overview', 'Overview', '安全概览', ''],
  ['captcha', 'CAPTCHA', '人机验证', 'Configure and test verification providers', '配置并测试验证码平台'],
  ['mfa', 'Two-factor authentication', '二次验证', 'Manage email, authenticator and recovery codes', '管理邮箱、身份验证器与恢复码'],
  ['network', 'Access protection', '访问防护', 'Manage trusted IP addresses and login limits', '管理可信 IP 与登录失败限制'],
  ['limits', 'Rate Limiting & Resource Protection', '限流与资源保护', 'Limit request rates and protect server resources', '限制请求频率，保护服务器资源'],
  ['audit', 'Audit & recovery', '审计与恢复', 'Review security events and restore previous settings', '查看安全事件与恢复历史配置'],
  ['deployment', 'Deployment', '部署环境', 'Inspect host settings and runtime status', '查看主机配置与运行状态'],
  ['update', 'Online update', '在线更新', 'Check official extension releases', '检查扩展正式版本']
]
export function Overview({ data, t, navigate }) {
  const policy = data.policy
  const count = (policy.CAPTCHA_TYPE || 'none').split(',').filter(x => x && x !== 'none').length
  const factors = Number(policy.ENABLE_EMAIL_2FA === '1') + Number(policy.ENABLE_TOTP === '1')
  const limits = Number(policy.ENABLE_LOGIN_IP_BAN === '1') + Number(policy.ENABLE_LOGIN_GLOBAL_PAUSE === '1')
  const cards = [
    ['captcha', t('CAPTCHA providers', '验证码平台'), count, t('Enabled providers', '已启用的平台'), t('Manage providers', '管理验证码')],
    ['mfa', t('Second factors', '二次验证方式'), factors, t('Enabled methods', '已启用的验证方式'), t('Manage methods', '管理二次验证')],
    ['network', t('Access protection', '访问防护'), limits, t('Enabled login limits', '已启用的登录限制'), t('Manage access', '管理访问策略')],
    ['audit', t('Configuration revision', '配置版本'), data.runningRevision, t('Running revision', '当前运行版本'), t('View audit', '查看审计')]
  ]
  return (
    <div className="console-overview">
      <div className="console-summary-label">{t('CURRENT SAVED POLICY', '当前已保存策略')}</div>
      <div className="console-metrics">{cards.map(([id, label, value, detail, action]) => <button type="button" className="console-metric" key={id} onClick={() => navigate(id)}><span className="metric-icon"><Glyph name={id} /></span><span className="metric-label">{label}</span><strong>{value}</strong><span className="metric-detail">{detail}</span><span className="metric-action">{action}<Glyph name="arrow" size={15} /></span></button>)}</div>
      <section className="plus-security-section console-policy-summary"><div className="plus-security-heading"><h3>{t('Policy details', '安全策略详情')}</h3></div>
        {[
          [t('IP whitelist', 'IP 白名单'), policy.ENABLE_IP_WHITELIST === '1'],
          [t('Email verification', '邮箱验证'), policy.ENABLE_EMAIL_2FA === '1'],
          [t('Authenticator (TOTP)', '身份验证器（TOTP）'), policy.ENABLE_TOTP === '1'],
          [t('IP temporary ban', '单 IP 临时封禁'), policy.ENABLE_LOGIN_IP_BAN === '1'],
          [t('Global login pause', '全局暂停登录'), policy.ENABLE_LOGIN_GLOBAL_PAUSE === '1'],
          [t('Rate limiting', '限流'), policy.RATE_LIMIT_ENABLED !== '0'],
          [t('Password on entering this console', '进入安全控制台时验证密码'), policy.ENABLE_CONSOLE_PASSWORD !== '0']
        ].map(([label, on]) => <div className="console-policy-row" key={label}><span>{label}</span><span className={'console-status ' + (on ? 'on' : '')}>{on ? t('Enabled', '已启用') : t('Off', '未启用')}</span></div>)}
        <div className="console-policy-row"><span>{t('Unused recovery codes', '未使用恢复码')}</span><strong>{data.recoveryCount}</strong></div>
      </section>
    </div>
  )
}
