import React, { useEffect, useRef, useState } from 'react'
import { jobErrorText } from './job-errors.js'
import { Alert, Button, Checkbox, Input, Space, Tag } from 'antd'

export default function ProxyRepairPanel({ lang, disabled, call, ip, peer, reason, command, state, docker, onAccepted, onRefresh }) {
  const t = (en, cn) => lang === 'zh' ? cn : en
  const [agent, setAgent] = useState(null)
  const [confirm, setConfirm] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [show, setShow] = useState(false)
  const [connection, setConnection] = useState('')
  const submitted = useRef(false)
  const refreshed = useRef(false)
  useEffect(() => {
    let alive = true, inFlight = false
    async function poll() {
      if (inFlight) return
      inFlight = true
      try {
        const response = await call('api/update/status')
        if (!alive) return
        if (!response.ok) {
          setConnection(response.status === 401 || response.status === 403 ? 'session' : 'offline')
          return
        }
        const status = await response.json()
        if (!alive) return
        setConnection('')
        setAgent(status)
        if (status.operation === 'repair-ip' && status.state === 'succeeded' && !refreshed.current) {
          refreshed.current = true
          try {
            await onRefresh()
          } catch { if (alive)setConnection('session') }
        }
      } catch { if (alive)setConnection('offline') } finally {
        inFlight = false
      }
    }
    poll()
    const timer = setInterval(poll, 3000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [])
  const covered = agent?.repairDomains || []
  const authorized = agent?.available && window.location.protocol === 'https:' && covered.includes(window.location.hostname)
  const active = ['queued', 'running'].includes(agent?.state)
  const repair = agent?.operation === 'repair-ip'
  const phase = { checking: t('Checking authorized route', '核对授权路由'), backup: t('Backing up configuration', '备份配置'), install: t('Repairing Nginx and restarting Electerm', '修复 Nginx 并重启 Electerm'), health: t('Verifying HTTPS client IP', '验证 HTTPS 真实 IP') }[agent?.phase]
  const launch = async () => {
    if (!authorized || disabled || active || sending || !confirm) return
    setSending(true)
    setError('')
    try {
      const response = await call('api/proxy-repair/start', { method: 'POST', body: { backupConfirmed: true, directProxyConfirmed: true } })
      const data = await response.json()
      if (!response.ok) {
        setError(data.error === 'password-verification-required' ? 'password' : 'unavailable')
        return
      }
      submitted.current = true
      refreshed.current = false
      setAgent(prev => ({ ...prev, state: 'queued', operation: 'repair-ip', phase: null }))
      setConfirm(false)
      onAccepted?.()
    } catch { setError('unavailable') } finally {
      setSending(false)
    }
  }
  const states = {
    'not-configured': ['default', t('Not configured', '未配置')],
    'configuration-required': ['orange', t('Configuration required', '需要配置')],
    'configured-unverified': ['blue', t('Configured, not verified for this connection', '已配置，当前连接未验证')],
    'degraded': ['orange', t('Degraded: the proxy no longer sends its proof', '降级：代理不再发送私有证明')],
    'verified': ['green', t('Verified', '已验证')],
    'repair-failed': ['red', t('Repair failed (rolled back)', '修复失败（已回滚）')]
  }
  const shown = agent?.operation === 'repair-ip' && agent.state === 'failed' ? 'repair-failed' : state
  // A repair that worked before and does not now (settings/ip-whitelist.js).
  const why = {
    'untrusted-peer': t('This connection did not come from the trusted proxy. If you opened this page through the site\'s domain, the proxy\'s address has changed, for example because the Docker network was recreated: repair again.', '当前连接不是来自受信任的代理。如果您是通过站点域名打开本页，说明代理地址已变化（例如 Docker 网络被重建），请重新修复。'),
    'proxy-proof-missing': t('The site in front of this console no longer sends the private proof. Its Nginx configuration was probably regenerated, or this domain is not covered: repair again.', '当前站点不再发送私有证明：其 Nginx 配置可能已被重新生成，或该域名不在修复范围内，请重新修复。')
  }[state === 'degraded' || state === 'configured-unverified' ? reason : null]
  const [stateColor, stateText] = states[shown] || states['not-configured']
  const grant = agent?.capabilities?.repair
  const header = <Space wrap><strong>{t('Reverse proxy IP repair', '反向代理 IP 一键修复')}</strong><Tag color={stateColor}>{stateText}</Tag><Tag color={authorized ? 'green' : 'default'}>{authorized ? t('Host authorized', '宿主已授权') : t('Host authorization required', '需要宿主授权')}</Tag></Space>
  // The privileged helper is not replaced by an online update.
  const helper = {
    outdated: ['info', t('The repair helper on the host is from an earlier release', '宿主上的修复器来自旧版本'), t('It keeps working, without the fixes of this release. Run the authorization command once on the host to upgrade it; the authorization itself stays valid.', '它仍可使用，但不包含本版本的修正。请在宿主运行一次授权命令完成升级，原有授权继续有效。')],
    incompatible: ['warning', t('The repair helper on the host must be upgraded', '必须升级宿主上的修复器'), jobErrorText('helper-upgrade-required', lang)],
    modified: ['error', t('The repair helper on the host matches no release', '宿主上的修复器与任何发布版本都不一致'), t('It was changed or damaged, so it is not used. Remove it with revoke-repair and authorize again.', '它已被修改或损坏，因此不会使用。请用 revoke-repair 移除后重新授权。')],
    missing: ['error', t('The repair helper is missing from the host', '宿主上缺少修复器'), t('Authorize again to install it.', '请重新授权以安装。')]
  }[agent?.available ? agent.helper : null]
  const helperAlert = helper && !active ? <Alert type={helper[0]} showIcon message={helper[1]} description={helper[2]} /> : null
  const commandBox = command && (
    <>
      <Button size="small" onClick={() => setShow(v => !v)}>{t('One-time authorization command', '查看一次性授权命令')}</Button>
      {show && (
        <>
          <Input.TextArea value={command} readOnly autoSize onFocus={e => e.target.select()} />
          <Button
            size="small"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(command)
              } catch { /* Clipboard access denied: the command stays selectable. */ }
            }}
          >{t('Copy command', '复制命令')}
          </Button>
        </>
      )}
    </>
  )
  if (ip && !repair && !submitted.current) return <section className="console-limit-card">{header}{helperAlert}{helperAlert && commandBox}</section>
  return (
    <section className="console-limit-card">
      {header}
      <p className="plus-security-muted">{t('Connection peer: ', '当前连接来源：')}{peer || '—'}{covered.length ? ' · ' + covered.join(', ') : ''}</p>
      {shown === state && !active && why && <Alert type="warning" showIcon message={why} />}
      {repair && active && <Alert type="info" showIcon message={phase || t('Repair queued', '修复任务已提交')} description={t('Electerm may briefly disconnect. Do not submit another repair.', 'Electerm 可能短暂断开，请勿重复提交。')} />}
      {active && !repair && <Alert type="info" showIcon message={t('Another host operation is running.', '其他宿主任务正在执行。')} />}
      {repair && agent?.state === 'succeeded' && <Alert type={ip ? 'success' : 'warning'} showIcon message={ip ? t('Repair completed. Verified IP: ', '修复完成，当前可信 IP：') + ip : t('Host repair completed; reconnect and verify your IP.', '宿主修复完成，请重新连接并确认当前可信 IP。')} action={<Button size="small" onClick={() => location.reload()}>{t('Refresh', '刷新')}</Button>} />}
      {repair && agent?.state === 'succeeded' && agent.notRepaired?.length > 0 && <Alert type="warning" showIcon message={t('Not repaired, left as it was: ', '未修复，保持原样：') + agent.notRepaired.map(item => item.domain).join(', ')} description={agent.notRepaired.map(item => <div key={item.domain}>{item.domain}: {jobErrorText(item.code, lang)}</div>)} />}
      {repair && agent?.state === 'failed' && <Alert type="error" showIcon message={t('Proxy repair failed', '代理修复失败')} description={[phase ? t('Failed at: ', '失败阶段：') + phase : '', agent?.failedDomain ? t('Domain: ', '域名：') + agent.failedDomain : '', jobErrorText(agent?.errorCode, lang) || t('Check host logs and rollback status before retrying.', '请检查宿主日志和回滚状态后再试。'), agent?.notice === 'repair-recovered' ? t('Recovered: the Nginx site and .env were restored automatically; you can repair again.', '已自动恢复：Nginx 站点与 .env 已还原，可重新修复。') : ''].filter(Boolean).join(' · ')} />}
      {helperAlert || (!active && agent?.notice === 'helper-upgrade-required' && <Alert type="warning" showIcon message={t('Host re-authorization required', '需要在宿主重新授权')} description={jobErrorText('helper-upgrade-required', lang)} />)}
      {connection && <Alert type="warning" showIcon message={connection === 'session' ? t('Sign in again after the restart to see the final result.', '服务重启后请重新登录查看最终结果。') : t('Host connection interrupted. The task may still be running.', '宿主连接暂时中断，任务可能仍在执行。')} action={<Button size="small" onClick={() => location.reload()}>{t('Reconnect', '重新连接')}</Button>} />}
      {error && <Alert type="error" showIcon message={error === 'password' ? t('Not started: the password was not verified.', '未启动：尚未验证密码。') : t('Repair is unavailable or another task is running.', '修复暂不可用或存在其他任务。')} />}
      {authorized && !active && !ip && (
        <>
          <Checkbox checked={confirm} disabled={disabled || sending} onChange={e => setConfirm(e.target.checked)}>{t('Visitors reach this Nginx directly, or its real-IP settings restore their address (CDN or load balancer in front); data is backed up and restart is allowed.', '访客直接连接此 Nginx，或已在 Nginx 中配置真实 IP 还原（前面有 CDN 或负载均衡时）；我已备份数据并允许重启。')}</Checkbox>
          <Button type="primary" loading={sending} disabled={disabled || !confirm || sending} onClick={launch}>{t('Repair now', '立即修复')}</Button>
          <p className="plus-security-muted">{t('The fixed host helper backs up and repairs the authorized site, verifies HTTPS forwarding and attempts rollback on failure. It never enables the whitelist automatically.', '宿主专用修复器自动备份并修复已授权站点，验证 HTTPS 转发，失败尝试回滚，不自动启用白名单。')}</p>
        </>
      )}
      {!authorized && !active && !ip && (
        <>
          {(grant === 'expired' || grant === 'consumed') && <Alert type="info" showIcon message={jobErrorText(grant === 'expired' ? 'repair-expired' : 'repair-consumed', lang)} />}
          <p>{docker
            ? t('Run the one-time authorization as root on the Docker host. It grants one repair of this site for a limited time, nothing else. After that, use Repair now here.', '请在 Docker 宿主上以 root 运行一次性授权：只授权在限定时间内修复本站点一次，不授予其他权限。之后即可在此点击立即修复。')
            : t('Complete one-time authorization in the host installer. After that, use Repair now here.', '请在宿主安装器完成一次限定授权，之后即可直接点击立即修复。')}
          </p>
        </>
      )}
      {!active && !(ip && !helperAlert) && (!authorized || helperAlert || agent?.state === 'failed') && commandBox}
    </section>
  )
}
