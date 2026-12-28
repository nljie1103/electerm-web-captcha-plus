import React from './host.js'
import { useEffect, useRef } from './host.js'
import { turnstileRetries, turnstileSdkError } from './turnstile-errors.js'
import { loadSdk } from './sdk-loader.js'
import { painted, whenPainted } from './widget-painted.js'

// Turnstile retries by itself after most errors. This many in a row, and the
// visitor is told instead of watching it try.
const maxNativeErrors = 3
// hCaptcha reports these through its error callback although the checkbox
// is there again and only has to be clicked.
const hcaptchaUsable = ['challenge-closed', 'challenge-expired']

// Turnstile, hCaptcha and reCAPTCHA, in the page itself so that their
// challenge overlays are not clipped by a frame. The vendor's widget shows
// its own loading, waiting and success states; this component adds none. It
// reports what the vendor's callbacks say, exactly once per challenge, and
// nothing after it was replaced. No server secrets are passed.
//
// Every challenge gets a new widget in a new element: the documented way to
// start over with any of the three, and the only one that leaves no callback
// of the previous challenge behind (Google keeps a registration per element
// for the life of the document).
export default function NativeCaptcha({ challenge, lang, mode, disabled, onProof, onError, onReady, onLoaded, onExpired }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady, onLoaded, onExpired }
  useEffect(() => {
    let disposed = false
    let failed = false
    let delivered = false
    let errors = 0
    let api
    let widget
    let stopLooking = () => {}
    const parent = root.current
    const host = document.createElement('div')
    parent?.appendChild(host)
    const provider = challenge.type
    const remove = () => {
      if (widget === undefined || widget === null) return
      try {
        if (typeof api.remove === 'function') api.remove(widget)
        else api.reset(widget)
      } catch { /* Already removed. */ }
      widget = undefined
    }
    const fail = (code) => {
      if (disposed || failed || delivered) return
      failed = true
      stopLooking()
      callbacks.current.onError(code)
      // Defer cleanup until render has returned its widget ID (some SDKs
      // invoke an error callback synchronously during render).
      queueMicrotask(() => {
        if (disposed) return
        remove()
        host.replaceChildren()
      })
    }
    // The vendor's token ends by the vendor's own clock. It was handed over
    // at once, so this only matters for what the widget shows from now on.
    const expired = () => {
      if (!disposed && delivered) callbacks.current.onExpired?.()
    }
    const proof = (token) => {
      if (disposed || failed || delivered) return
      if (typeof token !== 'string' || !token) return fail('widget-no-answer')
      delivered = true
      stopLooking()
      callbacks.current.onProof({ token })
    }
    loadSdk(provider, { lang }).then((instance) => {
      if (disposed) return
      api = instance
      callbacks.current.onLoaded?.()
      const compact = (parent?.parentElement?.clientWidth || 330) < 310
      const options = {
        'sitekey': challenge.sitekey,
        'theme': mode === 'dark' ? 'dark' : 'light',
        'callback': proof,
        'expired-callback': expired
      }
      if (provider === 'turnstile') {
        Object.assign(options, {
          'action': challenge.action,
          'cData': challenge.cdata,
          'language': lang === 'zh' ? 'zh-cn' : 'en',
          'size': 'flexible',
          // retry, refresh-expired and refresh-timeout stay on their
          // defaults: Turnstile repeats and refreshes itself.
          'error-callback': (code) => {
            errors++
            if (!turnstileRetries(code) || errors >= maxNativeErrors) fail(turnstileSdkError(code))
            return true
          },
          'unsupported-callback': () => fail('turnstile-unsupported')
        })
      }
      if (provider === 'hcaptcha') {
        Object.assign(options, {
          'hl': lang === 'zh' ? 'zh-CN' : 'en',
          'size': compact ? 'compact' : 'normal',
          'error-callback': (code) => {
            if (hcaptchaUsable.includes(code)) return
            fail(code === 'network-error' ? 'captcha-unavailable' : code === 'rate-limited' ? 'captcha-rate-limited' : 'widget-error')
          }
        })
      }
      if (provider === 'recaptcha') {
        Object.assign(options, {
          'size': compact ? 'compact' : 'normal',
          'error-callback': () => fail('recaptcha-widget-error')
        })
      }
      widget = api.render(host, options)
      if (!failed && !delivered) stopLooking = whenPainted(() => painted(host, provider), seen => callbacks.current.onReady?.(seen), () => fail('widget-missing'))
    }).catch((error) => {
      const code = ['sdk-timeout', 'sdk-unavailable'].includes(error.message) ? error.message : 'widget-error'
      fail(provider === 'turnstile' ? 'turnstile-' + code : provider === 'recaptcha' && code === 'widget-error' ? 'recaptcha-widget-error' : code)
    })
    return () => {
      disposed = true
      stopLooking()
      remove()
      host.remove()
    }
  }, [challenge, lang, mode])
  return (
    <div className={'plus-native-captcha plus-native-' + challenge.type} inert={disabled ? true : undefined}>
      <div ref={root} className="plus-native-captcha-widget" />
    </div>
  )
}
