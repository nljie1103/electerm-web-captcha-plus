import React, { useEffect, useState } from './host.js'
import { CheckCircleOutlined, LoadingOutlined, ReloadOutlined, SafetyOutlined } from './icons.jsx'
import tianaiLogo from '../assets/tianai/tac/images/logo.png'

const brands = { slider: 'CAPTCHA Plus', image: 'CAPTCHA', altcha: 'ALTCHA', tianai: 'TIANAI', tencent: 'Tencent', geetest: 'GeeTest', turnstile: 'Turnstile', hcaptcha: 'hCaptcha', recaptcha: 'reCAPTCHA' }
// Loading that takes longer says so; every loading state ends by itself, with
// the widget or with an error (sdk-loader.js, request.js).
const slowMs = 8000

export default function CaptchaStatus({ type, lang, state = 'loading', onClick, disabled, detail }) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    setSlow(false)
    if (state !== 'loading') return undefined
    const timer = setTimeout(() => setSlow(true), slowMs)
    return () => clearTimeout(timer)
  }, [state])
  const zh = lang === 'zh'
  const text = state === 'waiting'
    ? (zh ? '点击进行验证' : 'Click to verify')
    : state === 'verified'
      ? (zh ? '验证成功' : 'Verification successful')
      : state === 'failed'
        ? (zh ? '重试此项' : 'Retry this CAPTCHA')
        : (zh ? '正在加载验证…' : 'Loading verification…')
  const note = detail || (slow && state === 'loading' ? (zh ? '网络较慢，仍在加载，请稍候' : 'The network is slow. Still loading, please wait') : '')
  const actionable = state === 'waiting' || state === 'failed'
  const Tag = actionable ? 'button' : 'div'
  return (
    <Tag {...(actionable ? { type: 'button', onClick, disabled } : { role: 'status' })} className={'plus-verification-card plus-verification-' + state}>
      <span className="plus-verification-icon" aria-hidden="true">
        {state === 'waiting' ? <span className="plus-verification-checkbox" /> : state === 'verified' ? <CheckCircleOutlined /> : state === 'failed' ? <ReloadOutlined /> : <LoadingOutlined spin />}
      </span>
      <span className="plus-verification-copy"><span>{text}</span>{note && <small>{note}</small>}</span>
      <span className="plus-verification-brand">
        {type === 'tianai' ? <img alt="" src={tianaiLogo} /> : <SafetyOutlined />}
        <small>{brands[type] || type}</small>
      </span>
    </Tag>
  )
}
