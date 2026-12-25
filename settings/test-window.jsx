// The window in which commercial CAPTCHAs are tested: a page of its own, so
// that the vendors' widgets have the real origin and hostname they check,
// and no part of the console, so that their scripts find nothing to read.
// Its Content-Security-Policy lets it reach api/test/ and nothing else
// (settings/routes/pages.js).
import React, { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Alert, Button, ConfigProvider, Input, Spin, theme } from 'antd'
import { setHost } from '../ui/host.js'
import { createClient } from './console/client.js'
import { hostnameAdminText } from './hostname-text.js'
import NativeTest from './native-test.jsx'

const base = location.pathname.replace(/\/captcha-settings\/.*$/, '')
setHost({ React, Button, Input, url: path => base + path })
const preference = (key, allowed, fallback) => {
  try {
    const value = localStorage.getItem('captcha-plus.ui.' + key)
    return allowed.includes(value) ? value : fallback
  } catch { return fallback }
}
const lang = preference('language', ['zh', 'en'], /^zh/i.test(navigator.language) ? 'zh' : 'en')
const mode = preference('theme', ['dark', 'light'], matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
document.documentElement.dataset.theme = mode
document.documentElement.lang = lang
const t = (en, cn) => lang === 'zh' ? cn : en
document.title = t('CAPTCHA test', '验证码测试')
const provider = new URLSearchParams(location.hash.slice(1)).get('provider') || ''

const errors = {
  'test-rate-limited': ['Too many tests. Wait a few seconds and start again.', '测试过于频繁，请稍候再试。'],
  'test-no-provider': ['No CAPTCHA is selected for sign-in.', '当前登录未选用验证码。'],
  'hostname-not-authorized': hostnameAdminText,
  'invalid-configuration': ['The saved configuration of this provider is not valid. Check its fields.', '该平台已保存的配置不合法，请检查对应字段。'],
  'invalid-or-unavailable-configuration': ['The saved configuration of this provider is incomplete or not valid. Check its fields.', '该平台已保存的配置不完整或不合法，请检查对应字段。'],
  'test-provider-unavailable': ['The server could not initialize the provider.', '服务端无法初始化该验证平台。']
}

function App() {
  const [ended, setEnded] = useState(false)
  const [run, setRun] = useState(0)
  const [challenge, setChallenge] = useState(null)
  const [error, setError] = useState('')
  const [finished, setFinished] = useState(false)
  const [call] = useState(() => createClient({ onSessionEnd: () => setEnded(true), onGate: () => setEnded(true), askPassword: async () => false }))
  useEffect(() => {
    let alive = true
    setChallenge(null)
    setError('')
    setFinished(false)
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')
    call('api/test/start', { method: 'POST', body: { provider, requestId } }).then(async (response) => {
      const data = await response.json().catch(() => null)
      if (!alive) return
      if (response.ok) setChallenge({ ...data, requestId })
      else setError(data?.error || 'test-provider-unavailable')
    }).catch(() => alive && setError('test-provider-unavailable'))
    return () => {
      alive = false
    }
  }, [run])
  return (
    <ConfigProvider theme={{ algorithm: mode === 'dark' ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { motion: false, borderRadius: 9 } }}>
      <main className="console-test-window">
        <h1>{t('CAPTCHA test', '验证码测试')}</h1>
        <p className="plus-security-muted">{t('Complete the verification below. It is checked by this server exactly as at sign-in, but signs nobody in and changes no setting.', '请完成下方验证。服务端会按登录时的方式进行核验，但不会登录，也不会修改任何设置。')}</p>
        {ended
          ? <Alert type="error" showIcon message={t('Your Electerm session or the console authorization has ended. Open the security console again.', 'Electerm 登录会话或控制台授权已失效，请重新打开安全控制台。')} />
          : error
            ? <Alert type="error" showIcon message={t(...(errors[error] || errors['test-provider-unavailable']))} />
            : challenge
              ? <NativeTest key={challenge.requestId} challenge={challenge} lang={lang} call={call} onFinished={() => setFinished(true)} />
              : <div className="console-loading" role="status"><Spin /></div>}
        {!ended && (challenge || error) && <Button onClick={() => setRun(n => n + 1)}>{t('Start again', '重新测试')}</Button>}
        {finished && <p className="plus-security-muted">{t('Done. You can close this window.', '测试完成，可以关闭此窗口。')}</p>}
      </main>
    </ConfigProvider>
  )
}
createRoot(document.getElementById('root')).render(<App />)
