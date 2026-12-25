import React from './host.js'
import { useEffect, useRef } from './host.js'
import { loadSdk } from './sdk-loader.js'

// How long a loaded SDK may take to show its widget (it fetches its own
// resources first). Loading the SDK has its own deadline (sdk-loader.js).
const readyMs = 20_000

export default function GeeTestCaptcha({ challenge, lang, disabled, onProof, onError, onReady }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    let timer
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      clearTimeout(timer)
      callbacks.current.onError(['sdk-timeout', 'sdk-unavailable'].includes(code) ? code : 'widget-error')
    }
    loadSdk('geetest').then((init) => {
      if (disposed || settled || !root.current) return
      timer = setTimeout(fail, readyMs, 'sdk-timeout')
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
          callbacks.current.onReady?.()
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
      <div ref={root} />
    </div>
  )
}
