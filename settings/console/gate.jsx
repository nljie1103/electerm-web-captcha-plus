// The console's door: the password once per Electerm session (when the
// setting asks for it), and the way back when the session is over. The
// server keeps the state (settings/console-session.js); nothing here is
// stored in the browser or trusted by the server.
import React, { useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal } from 'antd'
import { Glyph } from '../console-ui.jsx'
import { verifyPassword } from './client.js'

const errors = {
  'incorrect-password': ['Incorrect password. Try again.', '密码不正确，请重新输入。'],
  'password-rate-limited': ['Too many wrong passwords. Wait before trying again.', '密码错误次数过多，请稍后再试。'],
  'administrator-required': ['Administrator authorization is required.', '需要管理员权限。'],
  'request-failed': ['Request failed. Check the connection.', '请求失败，请检查网络连接。']
}

function PasswordForm({ t, label, submitText, onVerified, onSessionEnd }) {
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [until, setUntil] = useState(0)
  const [seconds, setSeconds] = useState(0)
  const [busy, setBusy] = useState(false)
  const input = useRef(null)
  useEffect(() => {
    const tick = () => setSeconds(Math.max(0, Math.ceil((until - Date.now()) / 1000)))
    tick()
    if (!until) return undefined
    const timer = setInterval(tick, 500)
    return () => clearInterval(timer)
  }, [until])
  const submit = async () => {
    if (busy || !password || seconds > 0) return
    setBusy(true)
    setError(null)
    const result = await verifyPassword(password)
    setBusy(false)
    setPassword('')
    if (result.access) return onVerified(result.access)
    if (result.error === 'session-ended') return onSessionEnd()
    if (result.retryAfter) setUntil(Date.now() + result.retryAfter * 1000)
    setError(result.error)
    input.current?.focus()
  }
  return (
    <form
      className="console-gate-form"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <label htmlFor="console-password">{label}</label>
      <Input.Password id="console-password" ref={input} autoFocus autoComplete="current-password" maxLength={4096} value={password} disabled={busy} onChange={e => setPassword(e.target.value)} />
      {error && <Alert type="error" showIcon message={t(...(errors[error] || errors['request-failed'])) + (seconds > 0 ? ' (' + seconds + ' s)' : '')} />}
      <Button type="primary" htmlType="submit" loading={busy} disabled={!password || seconds > 0}>{submitText}</Button>
    </form>
  )
}

export function ConsoleGate({ t, onVerified, onSessionEnd }) {
  return (
    <main className="console-gate">
      <section className="console-gate-card">
        <Glyph name="key" size={28} />
        <h2>{t('Verify your Electerm password', '请验证 Electerm 登录密码')}</h2>
        <p className="plus-security-muted">{t('Needed once in this Electerm session. Afterwards you can change every setting without entering it again.', '当前 Electerm 登录会话内只需验证一次，之后修改各项配置无需重复输入。')}</p>
        <PasswordForm t={t} label={t('Electerm password', 'Electerm 登录密码')} submitText={t('Open the security console', '进入安全控制台')} onVerified={onVerified} onSessionEnd={onSessionEnd} />
        <p className="plus-security-muted">{t('You can turn this step off under Access protection.', '可在“访问防护”中关闭此步骤。')}</p>
      </section>
    </main>
  )
}

export function SessionEnded({ t, home }) {
  return (
    <main className="console-gate">
      <section className="console-gate-card" role="alert">
        <Glyph name="mfa" size={28} />
        <h2>{t('Your Electerm session has ended', 'Electerm 登录会话已失效')}</h2>
        <p className="plus-security-muted">{t('The security console needs a valid Electerm sign-in. Unsaved changes were not applied.', '安全控制台必须在有效的 Electerm 登录会话中使用，未保存的修改没有生效。')}</p>
        <Button type="primary" href={home}>{t('Sign in to Electerm', '重新登录 Electerm')}</Button>
      </section>
    </main>
  )
}

// Before a stored secret is shown or a task starts on the host, also where
// the console opens without the password. Once per session.
export function PasswordDialog({ t, open, onVerified, onCancel, onSessionEnd }) {
  return (
    <Modal open={open} footer={null} centered maskClosable={false} destroyOnHidden onCancel={onCancel} title={t('Verify your Electerm password', '请验证 Electerm 登录密码')}>
      <p className="plus-security-muted">{t('Showing a stored secret or starting a task on the host needs the password once in this session.', '显示已保存的密钥或启动宿主任务前，当前会话需验证一次密码。')}</p>
      {open && <PasswordForm t={t} label={t('Electerm password', 'Electerm 登录密码')} submitText={t('Verify', '验证')} onVerified={onVerified} onSessionEnd={onSessionEnd} />}
    </Modal>
  )
}
