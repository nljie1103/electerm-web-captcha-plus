import React from './host.js'
import { useEffect, useRef } from './host.js'
import { loadSdk } from './sdk-loader.js'
import { painted, whenPainted } from './widget-painted.js'

const known = ['sdk-timeout', 'sdk-unavailable', 'geetest-offline', 'widget-missing', 'widget-no-answer']

export default function GeeTestCaptcha({ challenge, lang, disabled, onProof, onError, onReady, onLoaded }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady, onLoaded }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    let announced = false
    let stopLooking = () => {}
    const clean = () => {
      stopLooking()
      try {
        widget?.destroy?.()
      } catch { /* already disposed */ }
      widget = undefined
    }
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      stopLooking()
      // Nothing of a failed instance stays; a retry starts a new one.
      queueMicrotask(clean)
      callbacks.current.onError(known.includes(code) ? code : 'widget-error')
    }
    // GeeTest's servers refuse this ID or cannot be reached: the SDK then
    // draws an offline widget that calls itself ready and "succeeds" on a
    // click without a challenge. Its answer is worth nothing.
    const offline = captcha => captcha.isOffline?.() === true || !!root.current?.querySelector('.geetest_captcha_offline')
    loadSdk('geetest').then((init) => {
      if (disposed || settled || !root.current) return
      callbacks.current.onLoaded?.()
      // One wait for the SDK's start and for its button, whenever and however
      // often the SDK calls itself ready.
      stopLooking = whenPainted(() => announced ? painted(root.current, 'geetest') : null, (seen) => {
        if (offline(widget)) return fail('geetest-offline')
        callbacks.current.onReady?.(seen)
      }, () => fail('widget-missing'))
      init({ captchaId: challenge.captchaId, product: 'popup', protocol: 'https://', language: lang === 'zh' ? 'zho' : 'eng', onError: fail }, (captcha) => {
        if (disposed || settled) {
          captcha.destroy?.()
          return
        }
        widget = captcha
        if (offline(captcha)) return fail('geetest-offline')
        captcha.onError(fail)
        captcha.onSuccess(() => {
          if (disposed || settled) return
          if (offline(captcha)) return fail('geetest-offline')
          const value = captcha.getValidate()
          const proof = {}
          for (const key of ['lot_number', 'captcha_output', 'pass_token', 'gen_time']) {
            if (typeof value?.[key] !== 'string' || !value[key]) return fail('widget-no-answer')
            proof[key] = value[key]
          }
          settled = true
          stopLooking()
          callbacks.current.onProof(proof)
        })
        captcha.onReady(() => {
          if (disposed || settled) return
          if (offline(captcha)) return fail('geetest-offline')
          announced = true
        })
        captcha.appendTo(root.current)
      })
    }).catch(err => fail(err.message))
    return () => {
      disposed = true
      clean()
    }
  }, [challenge, lang])
  return (
    <div className="plus-geetest-native" inert={disabled ? true : undefined}>
      <div ref={root} />
    </div>
  )
}
