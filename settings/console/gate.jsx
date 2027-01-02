// The console's door: the password once per Electerm session (when the
// setting asks for it), and the way back when the session is over. The
// server keeps the state (settings/console-session.js); nothing here is
// stored in the browser or trusted by the server.
import React, { useEffect, useRef, useState } from 'react'
import { Alert, Button, Input, Modal } from 'antd'
import { Glyph } from '../console-ui.jsx'
import { verifyPassword } from './client.js'
import { returnHash } from '../../ui/console-return.js'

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

// cause: 'repair' or 'update' when this page last heard of a task on the host
// that restarts Electerm, 'policy' when what was saved here ended this session
// too (login/sessions.js); anything else is an ordinary end of the session.
// The sign-in page leads back here (form.jsx); what the task did is shown
// only after signing in.
export function SessionEnded({ t, home, cause, dirty }) {
  const task = {
    repair: {
      title: t('Electerm restarted for the proxy repair', 'Electerm 已为代理修复而重启'),
      text: t('You were signed out because the repair needs a restart. The repair was not lost: it goes on and finishes on the host.', '修复需要重启服务，因此您被退出登录。修复没有中断，会在宿主上继续完成。'),
      advice: t('Wait about a minute before signing in: if the final check fails, the change is undone and Electerm restarts once more. After signing in, the console opens with the result for each domain.', '建议等待约一分钟再登录：如果最后的验证未通过，会自动撤销修改并再重启一次。登录后控制台会直接显示每个域名的结果。'),
      button: t('Sign in and see the result', '重新登录并查看结果')
    },
    update: {
      title: t('Electerm restarted for the update', 'Electerm 已为更新而重启'),
      text: t('You were signed out because the update needs a restart. The update was not lost: it goes on and finishes on the host.', '更新需要重启服务，因此您被退出登录。更新没有中断，会在宿主上继续完成。'),
      advice: t('After signing in, open Online update for the result.', '登录后可在“在线更新”中查看结果。'),
      button: t('Sign in to Electerm', '重新登录 Electerm')
    },
    policy: {
      title: t('Saved. Sign in again with the new requirements', '设置已保存，请按新要求重新登录'),
      text: t('This sign-in did not meet the requirements you just saved, so it was ended like the others.', '当前登录不符合刚保存的要求，已与其他不符合的登录一并退出。'),
      advice: t('If you cannot sign in: a recovery code replaces the authenticator; “electerm-captcha recover-captcha” on the host replaces a CAPTCHA that nobody can pass; its menu can restore a backup of the earlier settings.', '如果无法登录：身份验证器不可用时使用恢复码；验证码无法通过时，在宿主终端运行 electerm-captcha recover-captcha；也可在其菜单中恢复之前的设置备份。'),
      button: t('Sign in to Electerm', '重新登录 Electerm')
    }
  }[cause]
  return (
    <main className="console-gate">
      <section className="console-gate-card" role="alert" data-cause={cause || 'session'}>
        <Glyph name={task ? 'refresh' : 'mfa'} size={28} />
        <h2>{task ? task.title : t('Your Electerm session has ended', 'Electerm 登录会话已失效')}</h2>
        {task && <p>{task.text}</p>}
        {task && <p>{task.advice}</p>}
        {!task && <p className="plus-security-muted">{t('The security console needs a valid Electerm sign-in. Unsaved changes were not applied.', '安全控制台必须在有效的 Electerm 登录会话中使用，未保存的修改没有生效。')}</p>}
        {task && dirty && <p className="plus-security-muted">{t('Unsaved changes on this page were not applied.', '本页未保存的修改没有生效。')}</p>}
        <Button type="primary" href={home + returnHash}>{task ? task.button : t('Sign in to Electerm', '重新登录 Electerm')}</Button>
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
