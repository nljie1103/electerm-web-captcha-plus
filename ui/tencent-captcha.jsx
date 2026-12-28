import React from './host.js'
import { useEffect, useRef } from './host.js'
import { loadSdk } from './sdk-loader.js'
import { painted, whenPainted } from './widget-painted.js'

// Tencent's embedded widget, with its own loading and waiting states. It says
// nothing when a passed verification gets old; the server's deadline applies
// to it like to every other provider (login/validity.js).
export default function TencentCaptcha({ challenge, lang, disabled, onProof, onError, onReady, onLoaded }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady, onLoaded }
  useEffect(() => {
    let disposed = false
    let settled = false
    let widget
    let stopLooking = () => {}
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      stopLooking()
      // Preserve the genuine provider error category without logging tickets.
      console.warn('[Tencent CAPTCHA]', code)
      callbacks.current.onError(code)
    }
    loadSdk('tencent', { region: challenge.tencentRegion }).then((SDK) => {
      if (disposed || !root.current) return
      callbacks.current.onLoaded?.()
      widget = new SDK(root.current, challenge.captchaAppId, (result) => {
        if (disposed || settled) return
        const errorCode = Number(result?.errorCode)
        if (result?.ret !== 0 || result.errorCode || typeof result.ticket !== 'string' || result.ticket.startsWith('trerror') || typeof result.randstr !== 'string') {
          return fail(errorCode >= 1001 && errorCode <= 1099 && Number.isInteger(errorCode) ? 'tencent-' + errorCode : 'tencent-provider-error')
        }
        if (!result.ticket || !result.randstr) return fail('widget-no-answer')
        settled = true
        stopLooking()
        callbacks.current.onProof({ ticket: result.ticket, randstr: result.randstr })
      }, {
        type: 'embed',
        enableAutoCheck: false,
        userLanguage: lang === 'zh' ? 'zh-cn' : 'en'
      })
      // SDK loading and a rendered challenge are different states: show()
      // only asks for one, and Tencent answers with a widget or an error.
      widget.show()
      if (settled) return
      stopLooking = whenPainted(() => painted(root.current, 'tencent'), seen => callbacks.current.onReady?.(seen), () => fail('widget-missing'))
    }).catch(err => fail(['tencent-region-reload', 'sdk-timeout', 'sdk-unavailable'].includes(err.message) ? err.message : 'tencent-1001'))
    return () => {
      disposed = true
      stopLooking()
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
