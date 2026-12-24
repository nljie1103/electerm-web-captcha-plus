import React from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { useEffect, useMemo, useRef, useState } from './host.js'
import { CheckCircleOutlined } from './icons.jsx'
import { frameUrl } from './tianai-frame.js'

// Tianai uses a fixed local asset frame; commercial SDKs use native components.
// A frame that has not shown its widget by then never will (blocked or lost).
const readyMs = 30_000
export default function CloudCaptcha({ challenge, lang, disabled, onProof, onError, verified, onRefresh }) {
  const frame = useRef(null)
  const nonce = useMemo(() => Array.from(window.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join(''), [challenge.id])
  const [failed, setFailed] = useState(false)
  const [opened, setOpened] = useState(false)
  const local = challenge.type === 'tianai'
  const [loading, setLoading] = useState(local)
  const handlers = useRef({ onProof, onError, onRefresh })
  handlers.current = { onProof, onError, onRefresh }
  useEffect(() => {
    setFailed(false)
    setLoading(local)
    setOpened(false)
    const receive = (event) => {
      if (event.source !== frame.current?.contentWindow || event.origin !== 'null' || event.data?.nonce !== nonce) return
      if (event.data.kind === 'refresh' && local) {
        handlers.current.onRefresh()
      } else if (event.data.kind === 'ready') {
        window.clearTimeout(ready)
        setLoading(false)
      } else if (event.data.kind === 'cancel') {
        setOpened(false)
        if (local) handlers.current.onError()
      } else if (event.data.kind === 'error') {
        setOpened(false)
        setFailed(true)
        handlers.current.onError(event.data.proof)
      } else if (event.data.kind === 'proof' && event.data.proof && typeof event.data.proof === 'object') {
        setOpened(false)
        handlers.current.onProof(event.data.proof)
      }
    }
    window.addEventListener('message', receive)
    const ready = window.setTimeout(() => {
      setFailed(true)
      handlers.current.onError('sdk-timeout')
    }, readyMs)
    const expiry = window.setTimeout(() => {
      setOpened(false)
      setFailed(true)
      handlers.current.onError()
    }, 120000)
    return () => {
      window.clearTimeout(ready)
      window.clearTimeout(expiry)
      window.removeEventListener('message', receive)
    }
  }, [nonce, local])
  useEffect(() => {
    if (!opened) return
    const close = (event) => {
      if (event.key === 'Escape') setOpened(false)
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [opened])
  if (failed) return <CaptchaStatus type={challenge.type} lang={lang} state="failed" disabled={disabled} onClick={onRefresh} />
  if (verified) return <span className="plus-captcha-complete" role="status"><CheckCircleOutlined /> {lang === 'zh' ? '验证数据已提交' : 'Verification data submitted'}</span>
  if (local) return <div className="plus-tianai-widget">{loading && <CaptchaStatus type="tianai" lang={lang} state="loading" />}<iframe className="plus-tianai-inline" ref={frame} title={lang === 'zh' ? '天爱验证码' : 'Tianai CAPTCHA'} sandbox="allow-scripts" src={frameUrl(challenge)} onLoad={() => frame.current?.contentWindow?.postMessage({ kind: 'tianai-init', nonce, language: lang, challenge: challenge.challenge }, '*')} inert={disabled ? true : undefined} /></div>
  return null // Other providers use their native components.
}
