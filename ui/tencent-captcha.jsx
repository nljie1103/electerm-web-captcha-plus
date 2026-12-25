import React from './host.js'
import { useEffect, useRef } from './host.js'
import { loadSdk } from './sdk-loader.js'

// Tencent's embedded widget, with its own loading and waiting states. It says
// nothing when a passed verification gets old; the server's deadline applies
// to it like to every other provider (login/validity.js).
export default function TencentCaptcha({ challenge, lang, disabled, onProof, onError, onReady }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      // Preserve the genuine provider error category without logging tickets.
      console.warn('[Tencent CAPTCHA]', code)
      callbacks.current.onError(code)
    }
    loadSdk('tencent', { region: challenge.tencentRegion }).then((SDK) => {
      if (disposed || !root.current) return
      widget = new SDK(root.current, challenge.captchaAppId, (result) => {
        if (disposed || settled) return
        const errorCode = Number(result?.errorCode)
        if (result?.ret !== 0 || result.errorCode || typeof result.ticket !== 'string' || result.ticket.startsWith('trerror') || typeof result.randstr !== 'string') {
          return fail(errorCode >= 1001 && errorCode <= 1099 && Number.isInteger(errorCode) ? 'tencent-' + errorCode : 'tencent-provider-error')
        }
        settled = true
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
      callbacks.current.onReady?.()
    }).catch(err => fail(['tencent-region-reload', 'sdk-timeout', 'sdk-unavailable'].includes(err.message) ? err.message : 'tencent-1001'))
    return () => {
      disposed = true
      try {
        widget?.destroy?.()
      } catch { /* provider already disposed */ }
    }
  }, [challenge, lang])
  return (
    <div className="plus-tencent-native" inert={disabled ? true : undefined}>
      <div className="plus-tencent-embed" ref={root} />
    </div>
  )
}
