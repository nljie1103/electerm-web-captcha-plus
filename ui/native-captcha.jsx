import React from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { useEffect, useRef, useState } from './host.js'
import { Button } from './host.js'
import { turnstileSdkError } from './turnstile-errors.js'

// These three SDKs previously ran in a same-origin iframe (not a security
// boundary). Mount the vendor widgets in the real document so their challenge
// overlays are not clipped by an iframe. No server secrets are passed.
const loaders = new Map()
const specs = {
  turnstile: {
    url: 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
    api: () => window.turnstile
  },
  hcaptcha: {
    url: 'https://js.hcaptcha.com/1/api.js?render=explicit&recaptchacompat=off',
    api: () => window.hcaptcha
  },
  recaptcha: {
    url: 'https://www.google.com/recaptcha/enterprise.js?render=explicit',
    api: () => window.grecaptcha?.enterprise
  }
}

function sdk (provider, lang) {
  if (typeof specs[provider].api()?.render === 'function') return Promise.resolve(specs[provider].api())
  if (loaders.has(provider)) return loaders.get(provider)
  // Reload after successful sign-in so the public SDK does not persist
  // into the authenticated terminal application.
  window.__plusNativeCaptchaLoaded = true
  const name = 'plusNativeReady_' + provider
  const script = document.createElement('script')
  const promise = new Promise((resolve, reject) => {
    let settled = false
    const finish = (error) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      delete window[name]
      if (error) {
        script.remove()
        reject(error)
      } else resolve(specs[provider].api())
    }
    const ready = () => {
      if (typeof specs[provider].api()?.render === 'function') finish()
    }
    window[name] = ready
    const timer = setTimeout(() => finish(new Error('sdk-timeout')), 15000)
    script.async = true
    script.src = specs[provider].url + '&onload=' + name + (provider === 'recaptcha' ? '&hl=' + (lang === 'zh' ? 'zh-CN' : 'en') : '')
    script.onload = ready
    script.onerror = () => finish(new Error('sdk-unavailable'))
    document.head.appendChild(script)
  })
  loaders.set(provider, promise)
  promise.catch(() => loaders.delete(provider))
  return promise
}

export default function NativeCaptcha ({ challenge, lang, mode, disabled, onProof, onError, onReset, onRefresh, refreshLabel }) {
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
    const fail = code => {
      if (disposed || failed) return
      failed = true
      setState('failed')
      callbacks.current.onError(provider === 'recaptcha'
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
      if (disposed || failed) return
      if (!delivered && challenge.waiting && widget != null && typeof api.reset === 'function') {
        try { api.reset(widget); return } catch { /* report failure below */ }
      }
      fail(provider === 'turnstile' ? 'turnstile-expired' : undefined)
    }
    const proof = token => {
      if (disposed || failed) return
      if (typeof token !== 'string' || !token) return fail()
      delivered = true
      callbacks.current.onProof({ token })
    }
    callbacks.current.onReset()
    setState('loading')
    sdk(provider, lang).then(instance => {
      if (disposed || !host) return
      api = instance
      const options = {
        sitekey: challenge.sitekey,
        theme: mode === 'dark' ? 'dark' : 'light',
        callback: proof,
        'error-callback': fail,
        'expired-callback': expired
      }
      if (provider === 'turnstile') {
        Object.assign(options, {
          action: challenge.action,
          cData: challenge.cdata,
          language: lang === 'zh' ? 'zh-cn' : 'en',
          size: 'flexible',
          retry: 'never',
          'error-callback': code => { fail(turnstileSdkError(code)); return true },
          'timeout-callback': () => fail('turnstile-timeout'),
          'unsupported-callback': () => fail('turnstile-unsupported')
        })
      }
      if (provider === 'hcaptcha') {
        Object.assign(options, {
          hl: lang === 'zh' ? 'zh-CN' : 'en',
          size: (parent?.parentElement?.clientWidth || 330) < 310 ? 'compact' : 'normal',
          'chalexpired-callback': fail
        })
      }
      if (provider === 'recaptcha') {
        Object.assign(options, {
          size: (parent?.parentElement?.clientWidth || 330) < 310 ? 'compact' : 'normal',
          action: 'LOGIN'
        })
      }
      setState('ready')
      widget = api.render(host, options)
    }).catch(error => fail(provider === 'turnstile'
      ? (['sdk-timeout', 'sdk-unavailable'].includes(error.message) ? 'turnstile-' + error.message : 'turnstile-widget-error')
      : undefined))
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
      {state === 'loading' && <CaptchaStatus type={challenge.type} lang={lang} state='loading' />}
      <div ref={root} hidden={state === 'failed'} className='plus-native-captcha-widget' />
      {state === 'failed' && <div className='plus-captcha-retry'><Button size='small' disabled={disabled} onClick={onRefresh}>{refreshLabel}</Button></div>}
    </div>
  )
}
