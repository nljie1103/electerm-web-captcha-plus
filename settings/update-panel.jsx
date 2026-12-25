import React, { useEffect, useState } from 'react'
import { jobErrorText } from './job-errors.js'
import { Alert, Button, Checkbox, Input, Space, Tag } from 'antd'

export default function UpdatePanel({ lang, disabled, password, onPasswordRequired, onAccepted }) {
  const zh = lang === 'zh'
  const t = (en, cn) => zh ? cn : en
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const [copied, setCopied] = useState(false)
  const [agent, setAgent] = useState(null)
  const [confirmed, setConfirmed] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [startError, setStartError] = useState('')
  const check = async () => {
    setBusy(true)
    setError(false)
    setCopied(false)
    try {
      const response = await fetch('api/update', { credentials: 'same-origin', cache: 'no-store' })
      const data = await response.json()
      setResult(data)
      if (data.agent)setAgent(data.agent)
      if (!response.ok)setError(true)
    } catch { setError(true) } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    check()
  }, [])
  useEffect(() => {
    let alive = true
    const poll = async () => {
      try {
        const response = await fetch('api/update/status', { credentials: 'same-origin', cache: 'no-store' })
        if (response.ok && alive) setAgent(await response.json())
      } catch { /* The host can be offline briefly during a restart. */ }
    }
    const timer = setInterval(poll, 3000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [])
  const launch = async () => {
    if (!password) {
      onPasswordRequired?.()
      return
    }
    if (disabled || !confirmed || !result?.updateAvailable || !canUpdate) return
    setSubmitting(true)
    setStartError('')
    try {
      const response = await fetch('api/update/start', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tag: result.latest.tag, backupConfirmed: true, password }) })
      const data = await response.json()
      if (!response.ok) {
        setStartError(data.error === 'incorrect-password' ? 'password' : 'unavailable')
        return
      }
      setAgent({ available: true, state: 'queued', tag: data.tag })
      setConfirmed(false)
      onAccepted?.()
    } catch { setStartError('unavailable') } finally {
      setSubmitting(false)
    }
  }
  const latest = result?.latest
  const command = latest && /^v\d+\.\d+\.\d+$/.test(latest.tag)
    ? 'curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/' + latest.tag + '/bootstrap.sh | bash'
    : ''
  const active = ['queued', 'running'].includes(agent?.state)
  const repair = agent?.operation === 'repair-ip'
  // The host service may run for another purpose (the persistence guard, the
  // console repair); updating needs its own permission. A worker from before
  // v0.14.2 reports no permissions and was only ever installed for updates.
  const docker = agent?.deployment === 'docker'
  const canUpdate = agent?.available && (agent.capabilities ? agent.capabilities.update : !docker)
  const phaseText = { checking: t('Checking release', '校验正式版本'), backup: t('Backing up settings', '备份安全配置'), download: t('Downloading release', '下载正式版本'), install: t('Building, installing and restarting', '构建、安装并重启服务'), health: t('Checking service health', '检查服务健康状态') }
  return (
    <section className="plus-security-section">
      <div className="plus-security-heading"><h3>{t('Extension updates', '扩展更新')}</h3><Button loading={busy} disabled={disabled || busy} onClick={check}>{t('Check for updates', '检查更新')}</Button></div>
      <div className="console-policy-row"><span>{t('Installed version', '当前版本')}</span><strong>{result?.currentVersion ? 'v' + result.currentVersion : '—'}</strong></div>
      <div className="console-policy-row"><span>{t('Latest stable release', '最新正式版')}</span><strong>{latest?.tag || '—'}</strong></div>
      {error ? <Alert type="error" showIcon message={t('Unable to check releases. Try again later.', '无法检查正式版本，请稍后重试。')} /> : result && !latest ? <Alert type="info" showIcon message={t('No stable release is currently published.', '目前尚无可用的正式发布版本。')} /> : result && <Tag color={result.updateAvailable ? 'blue' : 'green'}>{result.updateAvailable ? t('Update available', '发现新版本') : t('No newer stable version', '没有更新的正式版本')}</Tag>}
      <div className="console-policy-row"><span>{t('Host update agent', '宿主更新服务')}</span><Tag color={canUpdate ? 'green' : 'default'}>{canUpdate ? t('Connected', '已连接') : agent?.available ? t('Not enabled', '未启用') : t('Not connected', '未连接')}</Tag></div>
      {docker && agent?.capabilities?.guard && <div className="console-policy-row"><span>{t('Persistence guard', '持久化保护')}</span><Tag color={agent?.available ? 'green' : 'default'}>{agent?.available ? t('Active', '运行中') : t('No heartbeat', '无心跳')}</Tag></div>}
      {active && !agent?.available && <Alert type="warning" showIcon message={t('Updater heartbeat unavailable. Check the host before retrying.', '更新服务心跳中断，请先在宿主检查任务状态。')} />}
      {active && repair && <Alert type="info" showIcon message={t('Host proxy repair in progress', '宿主正在修复反向代理 IP')} />}
      {active && !repair && <Alert type="info" showIcon message={phaseText[agent?.phase] || t('Update queued or running', '更新已提交，等待执行')} description={t('The service may restart briefly.', '服务可能短暂重启。')} />}
      {agent?.state === 'succeeded' && !repair && <Alert type="success" showIcon message={t('Host update completed. Reload the page to load the new version.', '宿主更新完成，请刷新页面加载新版。')} action={<Button onClick={() => location.reload()}>{t('Reload page', '刷新页面')}</Button>} />}
      {agent?.state === 'failed' && !repair && <Alert type="error" showIcon message={t('Host update failed', '宿主更新失败')} description={[phaseText[agent?.phase], jobErrorText(agent?.errorCode, lang) || t('Check host updater logs and recovery status before retrying.', '请查看宿主更新日志及回滚状态后重试。')].filter(Boolean).join(' · ')} />}
      {startError && <Alert type="error" showIcon message={startError === 'password' ? t('Incorrect administrator password. Please try again.', '管理员密码不正确，请重新输入。') : t('Update unavailable, busy or release changed. Check again.', '更新不可用、正在执行或版本已变化，请重新检查。')} />}
      {result?.updateAvailable && canUpdate && !active && (
        <>
          <Checkbox checked={confirmed} disabled={disabled || submitting} onChange={e => setConfirmed(e.target.checked)}>{t('I have backed up the host data and allow a restart.', '我已备份宿主数据，允许重启服务。')}</Checkbox>
          <Button type="primary" loading={submitting} disabled={disabled || !confirmed || submitting} onClick={launch}>{t('Update now', '立即更新')}</Button>
        </>
      )}
      {result?.updateAvailable && command && !canUpdate && !active && (
        <>
          <p className="plus-security-muted">{t('Back up host data and run this fixed-version command on the host, not inside the container. The installer detects source and Compose deployments.', '请先备份宿主数据，再在宿主终端执行以下固定版本命令（不是在容器内执行）。安装器会自动检测源码或 Compose 部署。')}</p>
          <Input.TextArea readOnly value={command} autoSize={{ minRows: 2, maxRows: 4 }} aria-label={t('Update command', '更新命令')} />
          <Space wrap>
            <Button
              disabled={disabled}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(command)
                  setCopied(true)
                } catch { setCopied(false) }
              }}
            >{copied ? t('Copied', '已复制') : t('Copy update command', '复制更新命令')}
            </Button>
            <a href={latest.url} target="_blank" rel="noreferrer">{t('Release notes', '发布说明')}</a>
          </Space>
        </>
      )}
      <p className="plus-security-muted">{t('Only stable releases are shown. Online update has its own host permission: run electerm-captcha on the host and open Component Management → Online Update to enable or repair it.', '仅检查本项目正式发布版本。在线更新使用独立的宿主授权：在宿主运行 electerm-captcha，进入“组件管理 → 在线更新”启用或修复。')}</p>
    </section>
  )
}
