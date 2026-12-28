// Access protection: who may open this console, login IP whitelist, trusted
// IP source and proxy repair.
import React from 'react'
import { Alert, Button, Input, Space, Switch, Tag } from 'antd'
import ProxyRepairPanel from '../../proxy-repair-panel.jsx'
import { proxyRepairState } from '../../proxy-repair-state.js'
import { useConsole } from '../context.js'

export default function NetworkSection() {
  const { activeSection, busy, call, data, dirty, hideRevealed, hostJob, ipSourceReady, lang, load, policy, repairCommand, t, update, whitelistEnabled, whitelistEntries } = useConsole()
  return (
    <>
      <section className="plus-security-section" hidden={activeSection !== 'network'}>
        <div className="plus-security-heading"><h3>{t('Security console access', '安全控制台访问')}</h3></div>
        <div className="console-policy-row">
          <span>{t('Electerm sign-in, with every CAPTCHA and factor it requires', 'Electerm 登录（含其要求的全部验证码与二次验证）')}</span>
          <Tag color="green">{t('Always required', '始终必需')}</Tag>
        </div>
        <div className="plus-security-toggle">
          <span>{t('Require Password Verification When Entering the Security Console', '进入安全控制台时验证密码')} <Tag>{t('Optional', '可选')}</Tag></span>
          <Switch aria-label={t('Require Password Verification When Entering the Security Console', '进入安全控制台时验证密码')} checked={policy.ENABLE_CONSOLE_PASSWORD !== '0'} disabled={busy} onChange={v => update('ENABLE_CONSOLE_PASSWORD', v ? '1' : '0')} />
        </div>
        <p className="plus-security-muted">{t('When enabled, administrators must verify their original Electerm password once when entering the security console during a new authenticated Electerm session. After successful verification, individual configuration operations will not require repeated password entry.', '开启后，管理员在新的 Electerm 登录会话中首次进入安全控制台时，需要验证一次 Electerm 原始登录密码。验证成功后，在当前有效登录会话内修改各项配置时，无需重复输入密码。')}</p>
        <p className="plus-security-muted">{t('Switching it on asks every open console for the password. Showing a stored secret and starting a task on the host need the password once per session in either case.', '开启后，所有已打开的控制台都需验证密码。无论是否开启，显示已保存的密钥或启动宿主任务前，每个会话仍需验证一次密码。')}</p>
      </section>
      <section className="plus-security-section" hidden={activeSection !== 'network'}>
        <div className="plus-security-heading">
          <h3>{t('Login IP whitelist', '登录 IP 白名单')}</h3>
          <Switch aria-label={t('Enable IP whitelist', '启用 IP 白名单')} checked={whitelistEnabled} disabled={busy || (!ipSourceReady && !whitelistEnabled)} onChange={v => update('ENABLE_IP_WHITELIST', v ? '1' : '0')} />
        </div>
        <p className="plus-security-muted">{t('Applies to the administrator login of this host. Matching IP addresses skip CAPTCHA and two-factor verification; account credentials are still required.', '适用于当前宿主管理员登录。命中时免除人机验证及二次验证，但仍须输入各自的登录凭据；其他 IP 仍按原策略验证。')}</p>
        <Space wrap>
          <Tag>{t('Current verified IP', '当前可信 IP')}: {data.ipWhitelist?.currentIp || t('Unavailable', '无法确认')}</Tag>
          {data.ipWhitelist?.matched && <Tag color="green">{t('Matched', '已命中白名单')}</Tag>}
          <Button size="small" disabled={busy || !data.ipWhitelist?.currentIp || whitelistEntries.includes(data.ipWhitelist.currentIp)} onClick={() => update('IP_WHITELIST', [...whitelistEntries, data.ipWhitelist.currentIp].join(','))}>{t('Add current IP', '添加当前 IP')}</Button>
        </Space>
        {data.ipWhitelist?.authenticatedProxy && data.ipWhitelist?.currentIp && <p className="plus-security-muted">{t('Confirm this is your own client egress IP, not a shared CDN or upstream proxy, before adding it.', '添加前请确认这是自己的客户端出口 IP，而不是 CDN 或其他用户共用的上游代理地址。')}</p>}
        {['cloudflare', 'private'].includes(data.ipWhitelist?.kind) && (
          <Alert
            type="warning"
            showIcon
            message={data.ipWhitelist.kind === 'cloudflare'
              ? t('This address belongs to Cloudflare, not to a visitor', '该地址属于 Cloudflare，不是访客地址')
              : t('This is a private address', '这是内网地址')}
            description={data.ipWhitelist.kind === 'cloudflare'
              ? t('The proxy is trusted, but every visitor through Cloudflare shares its addresses: limits, bans and the whitelist would apply to all of them together. In Nginx, add set_real_ip_from for Cloudflare\'s published ranges and real_ip_header CF-Connecting-IP to this site.', '代理已受信任，但经 Cloudflare 的所有访客会共用其地址，限流、封禁和白名单会作用于全部访客。请在该站点的 Nginx 配置中，为 Cloudflare 公布的地址段添加 set_real_ip_from，并设置 real_ip_header CF-Connecting-IP。')
              : t('Expected only if you are on the same private network as the server. Otherwise another proxy in front of Nginx hides the visitors\' addresses.', '仅当您与服务器处于同一内网时才属正常；否则说明 Nginx 前面还有其他代理隐藏了访客地址。')}
          />
        )}
        {!ipSourceReady && <Alert type="warning" showIcon message={t('Trusted IP source is not configured', '服务器尚未配置可信 IP 来源')} description={t('The whitelist can be saved but cannot be enabled until direct access or a trusted reverse proxy is configured on the host.', '可以先保存名单，但启用前必须在主机配置直连或可信反向代理。不能直接信任端口穿透传入的 IP 请求头。')} />}
        {activeSection === 'network' && (
          <ProxyRepairPanel
            lang={lang}
            disabled={busy || dirty}
            call={call}
            job={hostJob}
            ip={data.ipWhitelist?.currentIp}
            peer={data.ipWhitelist?.peer}
            reason={data.ipWhitelist?.reason}
            command={repairCommand}
            state={proxyRepairState({ ipStatus: data.ipWhitelist, whitelistEnabled })}
            docker={data.host?.mode === 'docker'}
            onAccepted={hideRevealed}
            onRefresh={load}
          />
        )}
        <div className="plus-security-field">
          <label htmlFor="plus-ip-whitelist">{t('Allowed IP addresses or networks', '白名单 IP 地址或网段')}</label>
          <Input.TextArea id="plus-ip-whitelist" aria-label={t('Allowed IP addresses or networks', '白名单 IP 地址或网段')} autoSize={{ minRows: 3, maxRows: 8 }} maxLength={4096} disabled={busy} value={policy.IP_WHITELIST || ''} onChange={e => update('IP_WHITELIST', e.target.value.replace(/[\r\n]+/g, ','))} placeholder={t('203.0.113.10, 2001:db8::10, 198.51.100.0/24', '例如：203.0.113.10, 2001:db8::10, 198.51.100.0/24')} />
          <div className="plus-security-muted">{t('Separate IPv4, IPv6 and CIDR entries with commas. Prefer individual addresses. Whole-internet ranges are not allowed.', '支持 IPv4、IPv6 和 CIDR；多个地址用逗号分隔。建议仅添加固定单个 IP，不支持全网范围。')}</div>
        </div>
      </section>
      <section className="plus-security-section" hidden={activeSection !== 'network'}>
        <div className="plus-security-heading"><h3>{t('Login failure protection', '登录失败防护')}</h3></div>
        <p className="plus-security-muted">{t('Counts failed login submissions that reach the extension, including password or MFA errors. Existing sessions are unaffected. Unverified proxy addresses share a peer bucket.', '统计到达扩展的实际失败登录提交（密码、验证码或二次验证错误）；不影响现有会话。无法确认真实 IP 时按连接来源合并统计。')}</p>
        {[
          ['ENABLE_LOGIN_IP_BAN', 'IP temporary ban', '单 IP 临时封禁', 'LOGIN_IP', 'BAN'],
          ['ENABLE_LOGIN_GLOBAL_PAUSE', 'Global login pause', '全局暂停登录', 'LOGIN_GLOBAL', 'PAUSE']
        ].map(([flag, en, cn, prefix, action]) => (
          <div className="console-limit-card" key={flag}>
            <Space><Switch aria-label={t(en, cn)} checked={policy[flag] === '1'} disabled={busy} onChange={v => update(flag, v ? '1' : '0')} />{t(en, cn)}</Space>
            <div className="console-limit-grid">{[[prefix + '_FAILURE_LIMIT', 'Failure limit', '错误次数'], [prefix + '_WINDOW_SECONDS', 'Window (seconds)', '统计周期（秒）'], [prefix + '_' + action + '_SECONDS', 'Cooldown (seconds)', '暂停时长（秒）']].map(([key, label, name]) => (
              <label key={key}>{t(label, name)}<Input aria-label={t(en, cn) + ' · ' + t(label, name)} type="number" min={1} value={policy[key] || ''} disabled={busy} onChange={e => update(key, e.target.value)} /></label>
            ))}
            </div>
          </div>
        ))}
        <Alert type="warning" showIcon message={t('The global pause also blocks legitimate new sign-ins, except from allowlisted addresses; only failures after a solved CAPTCHA count toward it. Keep host recovery access.', '全局暂停也会阻止正常用户的新登录（白名单地址除外），且只统计已完成验证码之后的失败。请保留主机恢复权限。')} />
      </section>
    </>
  )
}
