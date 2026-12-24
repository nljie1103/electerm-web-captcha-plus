import React from './host.js'
import { useEffect, useRef, useState } from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { loadSdk } from './sdk-loader.js'

// How long a loaded SDK may take to show its widget (it fetches its own
// resources first). Loading the SDK has its own deadline (sdk-loader.js).
const readyMs = 20_000

export default function GeeTestCaptcha({ challenge, lang, disabled, onProof, onError }) {
  const root = useRef(null)
  const [loading, setLoading] = useState(true)
  const callbacks = useRef({ onProof, onError })
  callbacks.current = { onProof, onError }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    let timer
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      clearTimeout(timer)
      callbacks.current.onError(['sdk-timeout', 'sdk-unavailable'].includes(code) ? code : 'challenge-error')
    }
    setLoading(true)
    loadSdk('geetest').then((init) => {
      if (disposed || settled || !root.current) return
      timer = setTimeout(fail, readyMs)
      init({ captchaId: challenge.captchaId, product: 'popup', protocol: 'https://', language: lang === 'zh' ? 'zho' : 'eng' }, (captcha) => {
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
    }).catch(err => fail(err.message))
    return () => {
      disposed = true
      clearTimeout(timer)
      try {
        widget?.destroy?.()
      } catch { /* already disposed */ }
    }
  }, [challenge, lang])
  return (
    <div className="plus-geetest-native" inert={disabled ? true : undefined}>
      {loading && <CaptchaStatus type="geetest" lang={lang} state="loading" />}
      <div ref={root} />
    </div>
  )
}
