import React from './host.js'
import { useEffect, useRef, useState } from './host.js'
import { Button } from './host.js'
import { turnstileSdkError } from './turnstile-errors.js'
import { loadSdk } from './sdk-loader.js'
import CaptchaStatus from './captcha-status.jsx'

// Turnstile, hCaptcha and reCAPTCHA. These three SDKs previously ran in a
// same-origin iframe (not a security boundary). Mount the vendor widgets in
// the real document so their challenge overlays are not clipped by an
// iframe. No server secrets are passed.
export default function NativeCaptcha({ challenge, lang, mode, disabled, onProof, onError, onReset, onRefresh, refreshLabel }) {
  const root = useRef(null)
  const callbacks = useRef({})
  callbacks.current = { onProof, onError, onReset }
  const [state, setState] = useState('loading')
  useEffect(() => {
    let disposed = false
    let failed = false
    let api
    let delivered = false
    let widget
    const parent = root.current
    // Google retains widget registrations for the lifetime of a document.
    // Each render gets a genuinely new element, never a previously used host.
    const host = document.createElement('div')
    parent?.appendChild(host)
    const provider = challenge.type
    const fail = (code) => {
      if (disposed || failed || delivered) return
      failed = true
      setState('failed')
      callbacks.current.onError(typeof code === 'string' && code.startsWith('sdk-')
        ? code
        : provider === 'recaptcha'
          ? 'recaptcha-widget-error'
          : typeof code === 'string' ? code : undefined)
      // Defer cleanup until render has returned its widget ID (some SDKs
      // invoke an error callback synchronously during render).
      queueMicrotask(() => {
        if (disposed || widget === undefined || widget === null) return
        try {
          if (typeof api.remove === 'function') api.remove(widget)
          else api.reset(widget)
        } catch { /* Already removed. */ }
        widget = undefined
        host?.replaceChildren()
      })
    }
    const expired = () => {
      if (disposed || failed || delivered) return
      if (challenge.waiting && widget != null && typeof api.reset === 'function') {
        try {
          api.reset(widget)
          return
        } catch { /* report failure below */ }
      }
      fail(provider === 'turnstile' ? 'turnstile-expired' : undefined)
    }
    const proof = (token) => {
      if (disposed || failed || delivered) return
      if (typeof token !== 'string' || !token) return fail()
      delivered = true
      callbacks.current.onProof({ token })
    }
    callbacks.current.onReset()
    setState('loading')
    loadSdk(provider, { lang }).then((instance) => {
      if (disposed || !host) return
      api = instance
      const options = {
        'sitekey': challenge.sitekey,
        'theme': mode === 'dark' ? 'dark' : 'light',
        'callback': proof,
        'error-callback': fail,
        'expired-callback': expired
      }
      if (provider === 'turnstile') {
        Object.assign(options, {
          'action': challenge.action,
          'cData': challenge.cdata,
          'language': lang === 'zh' ? 'zh-cn' : 'en',
          'size': 'flexible',
          'retry': 'never',
          'error-callback': (code) => {
            fail(turnstileSdkError(code))
            return true
          },
          'timeout-callback': () => fail('turnstile-timeout'),
          'unsupported-callback': () => fail('turnstile-unsupported')
        })
      }
      if (provider === 'hcaptcha') {
        Object.assign(options, {
          'hl': lang === 'zh' ? 'zh-CN' : 'en',
          'size': (parent?.parentElement?.clientWidth || 330) < 310 ? 'compact' : 'normal',
          'chalexpired-callback': fail
        })
      }
      if (provider === 'recaptcha') {
        Object.assign(options, {
          size: (parent?.parentElement?.clientWidth || 330) < 310 ? 'compact' : 'normal'
        })
      }
      setState('ready')
      widget = api.render(host, options)
    }).catch(error => fail(['sdk-timeout', 'sdk-unavailable'].includes(error.message)
      ? (provider === 'turnstile' ? 'turnstile-' + error.message : error.message)
      : provider === 'turnstile' ? 'turnstile-widget-error' : undefined))
    return () => {
      disposed = true
      if (widget !== undefined && widget !== null) {
        try {
          if (typeof api.remove === 'function') api.remove(widget)
          else api.reset(widget)
        } catch { /* SDK already disposed. */ }
      }
      host.remove()
    }
  }, [challenge, lang, mode])
  return (
    <div className={'plus-native-captcha plus-native-' + challenge.type} inert={disabled ? true : undefined}>
      <div ref={root} hidden={state === 'failed'} className="plus-native-captcha-widget" />
      {/* Below the widget, so its removal never moves the widget. */}
      {state === 'loading' && <CaptchaStatus type={challenge.type} lang={lang} state="loading" />}
      {state === 'failed' && <div className="plus-captcha-retry"><Button size="small" disabled={disabled} onClick={onRefresh}>{refreshLabel}</Button></div>}
    </div>
  )
}
