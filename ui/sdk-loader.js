// The one loader of the commercial CAPTCHA SDKs. The visitor's browser gets
// each SDK unmodified from its vendor, only for a configured provider and at
// most once per document: every caller shares the same script element and the
// loaded SDK. Independent SDKs load in parallel. A script that fails is
// requested once more after a short pause; one that is only slow is never
// requested twice: after the deadline the caller gets an error, and a later
// call goes on waiting for the same script.
//
// Only the SDK is shared. Every challenge renders its own widget and gets
// its own token (native-captcha.jsx, tencent-captcha.jsx, geetest-captcha.jsx).
export const sdkDeadlineMs = 30_000
export const sdkRetryMs = 1000

// A vendor that is there but never said so is used after this long.
export const sdkAnnounceMs = 3000

const callable = value => typeof value === 'function'
// url: the vendor's documented script; api: the loaded SDK, or a falsy value.
// callback: the vendor announces readiness through ?onload=, after the
// script's own load event; until then its widgets must not be rendered.
const specs = {
  turnstile: {
    url: () => 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
    api: () => callable(window.turnstile?.render) && window.turnstile,
    callback: true
  },
  hcaptcha: {
    url: () => 'https://js.hcaptcha.com/1/api.js?render=explicit&recaptchacompat=off',
    api: () => callable(window.hcaptcha?.render) && window.hcaptcha,
    callback: true
  },
  recaptcha: {
    url: ({ lang }) => 'https://www.google.com/recaptcha/enterprise.js?render=explicit&hl=' + (lang === 'zh' ? 'zh-CN' : 'en'),
    api: () => callable(window.grecaptcha?.enterprise?.render) && window.grecaptcha.enterprise,
    callback: true
  },
  tencent: {
    url: ({ region }) => region === 'intl' ? 'https://ca.turing.captcha.qcloud.com/TJNCaptcha-global.js' : 'https://turing.captcha.qcloud.com/TJCaptcha.js',
    api: () => callable(window.TencentCaptcha) && window.TencentCaptcha
  },
  geetest: {
    url: () => 'https://static.geetest.com/v4/gt4.js',
    api: () => callable(window.initGeetest4) && window.initGeetest4
  }
}

export const sdkProviders = Object.freeze(Object.keys(specs))
export const sdkUrl = (provider, options = {}) => specs[provider].url(options)

// provider -> { region, promise } while its script is loading or loaded.
const loads = new Map()

// One script element: resolves once the SDK is usable, rejects when the
// script cannot be fetched or does not provide its SDK. Never times out.
function load(provider, options) {
  const { api, callback } = specs[provider]
  return new Promise((resolve, reject) => {
    const name = 'plusNativeReady_' + provider
    const script = document.createElement('script')
    const settle = (sdk) => {
      if (callback) delete window[name]
      if (sdk) return resolve(sdk)
      script.remove()
      reject(new Error('sdk-unavailable'))
    }
    if (callback) window[name] = () => api() && settle(api())
    script.async = true
    script.src = sdkUrl(provider, options) + (callback ? '&onload=' + name : '')
    script.onload = () => {
      if (!callback) return settle(api())
      setTimeout(() => api() && settle(api()), sdkAnnounceMs)
    }
    script.onerror = () => settle(null)
    document.head.appendChild(script)
  })
}

const pause = ms => new Promise(resolve => setTimeout(resolve, ms))

/**
 * The SDK of a commercial provider. Rejects with Error('sdk-unavailable')
 * (twice not fetched: network or a content blocker), Error('sdk-timeout')
 * or, for Tencent, Error('tencent-region-reload') when the document already
 * loaded the other region's SDK.
 */
export function loadSdk(provider, { lang, region = 'cn' } = {}) {
  if (!Object.hasOwn(specs, provider)) return Promise.reject(new Error('sdk-unavailable'))
  if (provider === 'tencent' && !['cn', 'intl'].includes(region)) return Promise.reject(new Error('sdk-unavailable'))
  // Reload after successful sign-in so the public SDK does not persist
  // into the authenticated terminal application.
  window.__plusNativeCaptchaLoaded = true
  let entry = loads.get(provider)
  if (entry && provider === 'tencent' && entry.region !== region) return Promise.reject(new Error('tencent-region-reload'))
  if (!entry) {
    const ready = specs[provider].api()
    entry = { region, promise: ready ? Promise.resolve(ready) : load(provider, { lang, region }).catch(() => pause(sdkRetryMs).then(() => load(provider, { lang, region }))) }
    loads.set(provider, entry)
    // A failed load is forgotten, so the visitor's own retry starts afresh.
    entry.promise.catch(() => loads.delete(provider))
  }
  let timer
  const deadline = new Promise((_resolve, reject) => {
    timer = setTimeout(() => reject(new Error('sdk-timeout')), sdkDeadlineMs)
  })
  return Promise.race([entry.promise, deadline]).finally(() => clearTimeout(timer))
}

/** Start loading the SDKs a challenge needs, before its widgets are mounted. */
export function prefetchSdks(parts, lang) {
  for (const part of parts) {
    if (!part.fallback && Object.hasOwn(specs, part.type)) loadSdk(part.type, { lang, region: part.tencentRegion }).catch(() => {})
  }
}
