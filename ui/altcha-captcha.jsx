import React from './host.js'
import WaitingCard from './waiting-card.jsx'
import { useEffect, useRef, useState } from './host.js'

export default function AltchaCaptcha ({ challenge, lang, disabled, onProof, onError }) {
  const root = useRef(null)
  const [loading,setLoading]=useState(true)
  const callbacks = useRef({ onProof, onError })
  callbacks.current = { onProof, onError }
  useEffect(() => {
    setLoading(true)
    let disposed = false
    let widget
    let hadProof = false
    const state = event => {
      const detail = event.detail
      if (detail?.state === 'verified' && typeof detail.payload === 'string') {
        hadProof = true
        callbacks.current.onProof({ payload: detail.payload })
      } else if (['error', 'expired'].includes(detail?.state) || (hadProof && detail?.state === 'unverified')) {
        hadProof = false
        callbacks.current.onError()
      }
    }
    async function mount () {
      await import('altcha')
      if (lang === 'zh') await import('altcha/i18n/zh-cn')
      if (disposed || !root.current) return
      widget = document.createElement('altcha-widget')
      widget.style.cssText='display:block;width:100%;--altcha-max-width:330px;--altcha-border-radius:6px;--altcha-padding:12px'
      widget.setAttribute('configuration', JSON.stringify({ challenge: challenge.challenge, auto: 'off', workers: 2, language: lang === 'zh' ? 'zh-cn' : 'en', humanInteractionSignature: false }))
      widget.addEventListener('statechange', state)
      root.current.appendChild(widget)
      setLoading(false)
    }
    mount().catch(() => { if (!disposed) callbacks.current.onError() })
    return () => {
      disposed = true
      widget?.removeEventListener('statechange', state)
      widget?.remove()
    }
  }, [challenge, lang])
  return <div style={{width:'100%',maxWidth:330,justifySelf:'center'}} inert={disabled ? true : undefined}>{loading&&<WaitingCard type='altcha' lang={lang} state='loading'/>}<div ref={root}/></div>
}
