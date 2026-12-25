import React, { useEffect, useState } from './host.js'
import { CheckCircleOutlined, LoadingOutlined, ReloadOutlined, SafetyOutlined } from './icons.jsx'
import tianaiLogo from '../assets/tianai/tac/images/logo.png'

const brands = { slider: 'CAPTCHA Plus', image: 'CAPTCHA', altcha: 'ALTCHA', tianai: 'TIANAI', tencent: 'Tencent', geetest: 'GeeTest', turnstile: 'Turnstile', hcaptcha: 'hCaptcha', recaptcha: 'reCAPTCHA' }
// Loading that takes longer says so; every loading state ends by itself, with
// the widget or with an error (sdk-loader.js, request.js).
const slowMs = 8000
const texts = {
  waiting: ['Click to verify', '点击进行验证'],
  verified: ['Verification successful', '验证成功'],
  expired: ['Expired. Click to verify again', '验证已过期，点击重新验证'],
  failed: ['Retry this CAPTCHA', '重试此项'],
  loading: ['Loading verification…', '正在加载验证…'],
  verifying: ['Checking your answer…', '正在核验…']
}
const slowText = ['The network is slow. Still loading, please wait', '网络较慢，仍在加载，请稍候']

// True once `active` has lasted longer than a load should take.
function useSlow(active) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    setSlow(false)
    if (!active) return undefined
    const timer = setTimeout(() => setSlow(true), slowMs)
    return () => clearTimeout(timer)
  }, [active])
  return slow
}

// For a vendor's widget: nothing while it loads normally (it shows its own
// state), one line of text when that takes long. Never on top of the widget.
export function SlowNote({ active, lang }) {
  const slow = useSlow(active)
  return slow ? <small className="plus-captcha-note" role="status">{slowText[lang === 'zh' ? 1 : 0]}</small> : null
}

// How long a verified part still counts, by the server's deadline.
export function Remaining({ until, lang }) {
  const left = () => Math.max(0, Math.ceil((until - Date.now()) / 1000))
  const [seconds, setSeconds] = useState(left)
  useEffect(() => {
    setSeconds(left())
    const timer = setInterval(() => setSeconds(left()), 1000)
    return () => clearInterval(timer)
  }, [until])
  if (!until) return null
  // Not announced every second: the state itself is the message.
  return <small className="plus-captcha-remaining" aria-hidden="true">{lang === 'zh' ? seconds + ' 秒内有效' : 'valid for ' + seconds + ' s'}</small>
}

export default function CaptchaStatus({ type, lang, state = 'loading', onClick, disabled, detail, until }) {
  const slow = useSlow(state === 'loading')
  const zh = lang === 'zh'
  const note = detail || (slow ? slowText[zh ? 1 : 0] : '')
  const actionable = ['waiting', 'failed', 'expired'].includes(state)
  const Tag = actionable ? 'button' : 'div'
  return (
    <Tag {...(actionable ? { type: 'button', onClick, disabled } : { role: 'status' })} className={'plus-verification-card plus-verification-' + (state === 'expired' ? 'failed' : state === 'verifying' ? 'loading' : state)}>
      <span className="plus-verification-icon" aria-hidden="true">
        {state === 'waiting' ? <span className="plus-verification-checkbox" /> : state === 'verified' ? <CheckCircleOutlined /> : actionable ? <ReloadOutlined /> : <LoadingOutlined spin />}
      </span>
      <span className="plus-verification-copy"><span>{texts[state][zh ? 1 : 0]}</span>{note && <small>{note}</small>}{state === 'verified' && until ? <Remaining until={until} lang={lang} /> : null}</span>
      <span className="plus-verification-brand">
        {type === 'tianai' ? <img alt="" src={tianaiLogo} /> : <SafetyOutlined />}
        <small>{brands[type] || type}</small>
      </span>
    </Tag>
  )
}
