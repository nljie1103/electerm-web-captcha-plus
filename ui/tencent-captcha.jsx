import WaitingCard from './waiting-card.jsx'
import React from './host.js'
import { useEffect, useRef, useState } from './host.js'
import { Spin } from './host.js'

let loadingSdk
let loadedRegion
function loadSdk (region) {
  window.__plusNativeCaptchaLoaded = true
  if (!['cn', 'intl'].includes(region)) return Promise.reject(new Error('Invalid Tencent region'))
  if (loadedRegion && loadedRegion !== region) return Promise.reject(new Error('tencent-region-reload'))
  if (loadedRegion === region && typeof window.TencentCaptcha === 'function') return Promise.resolve(window.TencentCaptcha)
  if (loadingSdk) return loadingSdk
  loadedRegion = region
  loadingSdk = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    const fail = () => {
      clearTimeout(timer)
      script.remove()
      reject(new Error('Tencent SDK unavailable'))
    }
    const timer = setTimeout(fail, 15000)
    script.async = true
    script.src = region === 'intl' ? 'https://ca.turing.captcha.qcloud.com/TJNCaptcha-global.js' : 'https://turing.captcha.qcloud.com/TJCaptcha.js'
    script.onerror = fail
    script.onload = () => {
      if (typeof window.TencentCaptcha !== 'function') return fail()
      clearTimeout(timer)
      resolve(window.TencentCaptcha)
    }
    document.head.appendChild(script)
  }).catch(err => { loadingSdk = null; loadedRegion = null; throw err })
  return loadingSdk
}
export default function TencentCaptcha ({ challenge, lang, disabled, onProof, onError }) {
  const [busy, setBusy] = useState(true)
  const root = useRef(null)
  const callbacks = useRef({ onProof, onError })
  callbacks.current = { onProof, onError }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    const fail = code => {
      if (disposed || settled) return
      settled = true
      setBusy(false)
      // Preserve the genuine provider error category without logging tickets.
      console.warn('[Tencent CAPTCHA]', code)
      callbacks.current.onError(code)
    }
    setBusy(true)
    loadSdk(challenge.tencentRegion ?? 'cn').then(SDK => {
      if (disposed || !root.current) return
      widget = new SDK(root.current, challenge.captchaAppId, result => {
        if (disposed || settled) return
        const errorCode = Number(result?.errorCode)
        if (result?.ret !== 0 || result.errorCode || typeof result.ticket !== 'string' || result.ticket.startsWith('trerror') || typeof result.randstr !== 'string') {
          return fail(errorCode >= 1001 && errorCode <= 1099 && Number.isInteger(errorCode) ? 'tencent-' + errorCode : 'tencent-provider-error')
        }
        settled = true
        setBusy(false)
        callbacks.current.onProof({ ticket: result.ticket, randstr: result.randstr })
      }, {
        type: 'embed',
        enableAutoCheck: false,
        userLanguage: lang === 'zh' ? 'zh-cn' : 'en'
      })
      // SDK loading and a rendered challenge are different states. Once
      // show() is invoked, the native SDK owns its waiting UI and errors.
      // Never destroy an interactive widget because ready() has not fired.
      widget.show()
      if (!disposed && !settled) setBusy(false)
    }).catch(err => fail(err.message === 'tencent-region-reload' ? err.message : 'tencent-1001'))
    return () => {
      disposed = true
      try { widget?.destroy?.() } catch { /* provider already disposed */ }
    }
  }, [challenge, lang])
  return (
    <div className='plus-tencent-native' inert={disabled ? true : undefined}>
      {busy && <WaitingCard type={'tencent'} lang={lang} state='loading'/>}
      <div className='plus-tencent-embed' ref={root} />
    </div>
  )
}
