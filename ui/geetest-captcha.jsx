import WaitingCard from './waiting-card.jsx'
import React from './host.js'
import { useEffect, useRef, useState } from './host.js'
import { Spin } from './host.js'

let loadingSdk
function loadSdk () {
  window.__plusNativeCaptchaLoaded = true
  if (typeof window.initGeetest4 === 'function') return Promise.resolve(window.initGeetest4)
  if (loadingSdk) return loadingSdk
  loadingSdk = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    const fail = () => {
      clearTimeout(timer)
      script.remove()
      reject(new Error('GeeTest SDK unavailable'))
    }
    const timer = setTimeout(fail, 15000)
    script.async = true
    script.src = 'https://static.geetest.com/v4/gt4.js'
    script.onerror = fail
    script.onload = () => {
      if (typeof window.initGeetest4 !== 'function') return fail()
      clearTimeout(timer)
      resolve(window.initGeetest4)
    }
    document.head.appendChild(script)
  }).catch(err => { loadingSdk = null; throw err })
  return loadingSdk
}

export default function GeeTestCaptcha ({ challenge, lang, disabled, onProof, onError }) {
  const root = useRef(null)
  const callbacks = useRef({ onProof, onError })
  callbacks.current = { onProof, onError }
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    const fail = () => {
      if (disposed || settled) return
      settled = true
      clearTimeout(timer)
      setLoading(false)
      callbacks.current.onError('challenge-error')
    }
    const timer = setTimeout(fail, 20000)
    loadSdk().then(init => {
      if (disposed || settled || !root.current) return
      init({ captchaId: challenge.captchaId, product: 'popup', protocol: 'https://', language: lang === 'zh' ? 'zho' : 'eng' }, captcha => {
        if (disposed || settled) {
          captcha.destroy?.()
          return
        }
        widget = captcha
        captcha.onError(fail)
        captcha.onSuccess(() => {
          if (disposed || settled) return
          const value = captcha.getValidate()
          const proof = {}
          for (const key of ['lot_number', 'captcha_output', 'pass_token', 'gen_time']) {
            if (typeof value?.[key] !== 'string' || !value[key]) return fail()
            proof[key] = value[key]
          }
          settled = true
          clearTimeout(timer)
          callbacks.current.onProof(proof)
        })
        captcha.onReady(() => {
          if (disposed || settled) return
          clearTimeout(timer)
          setLoading(false)
        })
        captcha.appendTo(root.current)
      })
    }).catch(fail)
    return () => {
      disposed = true
      clearTimeout(timer)
      try { widget?.destroy?.() } catch { /* already disposed */ }
    }
  }, [challenge, lang])
  return (
    <div className='plus-geetest-native' inert={disabled ? true : undefined}>
      {loading && <WaitingCard type={'geetest'} lang={lang} state='loading'/>}
      <div ref={root} />
    </div>
  )
}
