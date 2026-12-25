import React from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { useEffect, useRef, useState } from './host.js'
import { loadAltcha } from './altcha-widget.js'

export default function AltchaCaptcha({ challenge, lang, disabled, onProof, onError, onReady }) {
  const root = useRef(null)
  const [loading, setLoading] = useState(true)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady }
  useEffect(() => {
    setLoading(true)
    let disposed = false
    let widget
    let hadProof = false
    const state = (event) => {
      const detail = event.detail
      if (detail?.state === 'verified' && typeof detail.payload === 'string') {
        hadProof = true
        callbacks.current.onProof({ payload: detail.payload })
      } else if (['error', 'expired'].includes(detail?.state) || (hadProof && detail?.state === 'unverified')) {
        hadProof = false
        callbacks.current.onError(detail?.state === 'expired' ? 'captcha-expired' : undefined)
      }
    }
    async function mount() {
      await loadAltcha(lang)
      if (disposed || !root.current) return
      widget = document.createElement('altcha-widget')
      widget.setAttribute('configuration', JSON.stringify({ challenge: challenge.challenge, auto: 'off', workers: 2, language: lang === 'zh' ? 'zh-cn' : 'en', humanInteractionSignature: false }))
      widget.addEventListener('statechange', state)
      root.current.appendChild(widget)
      setLoading(false)
      callbacks.current.onReady?.()
    }
    mount().catch((error) => {
      if (!disposed) callbacks.current.onError(error.message === 'sdk-timeout' ? 'sdk-timeout' : 'sdk-unavailable')
    })
    return () => {
      disposed = true
      widget?.removeEventListener('statechange', state)
      widget?.remove()
    }
  }, [challenge, lang])
  return <div className="plus-altcha-native" inert={disabled ? true : undefined}>{loading && <CaptchaStatus type="altcha" lang={lang} state="loading" />}<div ref={root} /></div>
}
