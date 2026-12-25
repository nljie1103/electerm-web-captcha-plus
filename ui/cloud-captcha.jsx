import React from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { useEffect, useMemo, useRef, useState } from './host.js'
import { frameUrl } from './tianai-frame.js'

// Tianai, in a sandboxed frame of its own (tianai-frame.js). Local, so this
// extension shows its loading state. When the challenge ends is the server's
// decision and the controller's to show (captcha-controller.js).
// A frame that has not shown its widget by then never will (blocked or lost).
const readyMs = 30_000
export default function CloudCaptcha({ challenge, lang, disabled, onProof, onError, onReady, onRefresh }) {
  const frame = useRef(null)
  const nonce = useMemo(() => Array.from(window.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join(''), [challenge.id])
  const [loading, setLoading] = useState(true)
  const handlers = useRef({})
  handlers.current = { onProof, onError, onReady, onRefresh }
  useEffect(() => {
    setLoading(true)
    const receive = (event) => {
      if (event.source !== frame.current?.contentWindow || event.origin !== 'null' || event.data?.nonce !== nonce) return
      if (event.data.kind === 'refresh') {
        handlers.current.onRefresh()
      } else if (event.data.kind === 'ready') {
        window.clearTimeout(ready)
        setLoading(false)
        handlers.current.onReady?.()
      } else if (event.data.kind === 'cancel') {
        handlers.current.onError()
      } else if (event.data.kind === 'error') {
        handlers.current.onError('widget-error')
      } else if (event.data.kind === 'proof' && event.data.proof && typeof event.data.proof === 'object') {
        handlers.current.onProof(event.data.proof)
      }
    }
    window.addEventListener('message', receive)
    const ready = window.setTimeout(() => handlers.current.onError('sdk-timeout'), readyMs)
    return () => {
      window.clearTimeout(ready)
      window.removeEventListener('message', receive)
    }
  }, [nonce])
  return (
    <div className="plus-tianai-widget">
      {loading && <CaptchaStatus type="tianai" lang={lang} state="loading" />}
      <iframe className="plus-tianai-inline" ref={frame} title={lang === 'zh' ? '天爱验证码' : 'Tianai CAPTCHA'} sandbox="allow-scripts" src={frameUrl(challenge)} onLoad={() => frame.current?.contentWindow?.postMessage({ kind: 'tianai-init', nonce, language: lang, challenge: challenge.challenge }, '*')} inert={disabled ? true : undefined} />
    </div>
  )
}
