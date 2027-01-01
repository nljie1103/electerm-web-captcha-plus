import React from './host.js'
import { useEffect, useRef } from './host.js'
import { loadSdk } from './sdk-loader.js'
import { endAttempt } from './tencent-attempts.js'
import { painted, whenPainted } from './widget-painted.js'

// Tencent's embedded widget, with its own loading and waiting states. It says
// nothing when a passed verification gets old; the server's deadline applies
// to it like to every other provider (login/validity.js).
//
// Every attempt has an element of its own, which goes with it: a widget that
// was still loading when its challenge was replaced or failed can no longer
// appear beside the next one, where nobody would listen to it.
export default function TencentCaptcha({ challenge, lang, disabled, onProof, onError, onReady, onLoaded }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReady, onLoaded }
  useEffect(() => {
    let disposed = false
    let settled = false
    let answered = false
    let widget
    let stopLooking = () => {}
    const area = document.createElement('div')
    root.current?.appendChild(area)
    // The attempt is over: its element goes, and whatever the SDK still
    // draws for it (tencent-attempts.js).
    const end = () => {
      stopLooking()
      area.remove()
      endAttempt(widget, answered)
      widget = undefined
    }
    const fail = (code) => {
      if (disposed || settled) return
      settled = true
      stopLooking()
      // Preserve the genuine provider error category without logging tickets.
      console.warn('[Tencent CAPTCHA]', code)
      callbacks.current.onError(code)
      // The SDK may report an error while it is still being called.
      queueMicrotask(end)
    }
    loadSdk('tencent', { region: challenge.tencentRegion }).then((SDK) => {
      if (disposed || !root.current) return
      callbacks.current.onLoaded?.()
      widget = new SDK(area, challenge.captchaAppId, (result) => {
        if (disposed || settled) return
        const errorCode = Number(result?.errorCode)
        // An error comes with ret 0 and a ticket "trerror_…" that proves
        // nothing. It ends this attempt, also when the SDK goes on loading.
        if (result?.ret !== 0 || result.errorCode || typeof result.ticket !== 'string' || result.ticket.startsWith('trerror') || typeof result.randstr !== 'string') {
          return fail(errorCode >= 1001 && errorCode <= 1099 && Number.isInteger(errorCode) ? 'tencent-' + errorCode : 'tencent-provider-error')
        }
        if (!result.ticket || !result.randstr) return fail('widget-no-answer')
        settled = answered = true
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
      stopLooking = whenPainted(() => painted(area, 'tencent'), seen => callbacks.current.onReady?.(seen), () => fail('widget-missing'))
    }).catch(err => fail(['tencent-region-reload', 'sdk-timeout', 'sdk-unavailable'].includes(err.message) ? err.message : 'tencent-1001'))
    return () => {
      disposed = true
      end()
    }
  }, [challenge, lang])
  return (
    <div className="plus-tencent-native" inert={disabled ? true : undefined}>
      <div className="plus-tencent-embed" ref={root} />
    </div>
  )
}
