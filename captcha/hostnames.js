// Login hostnames and commercial CAPTCHAs.
//
// Four different things: a domain that reaches this deployment, a domain in
// Nginx, an origin the host accepts, and a domain the vendor allows for the
// site key. The first three say nothing about the fourth, and no vendor API
// lists it completely. What this server knows is what the administrator
// configured (the hostnames below) and, for Turnstile and reCAPTCHA, the
// hostname the vendor itself reports for an accepted token.
//
// The visitor's hostname comes from the request's Origin, which the host has
// already checked. It can narrow what a visitor gets, never widen it: a
// hostname that is not listed gets no widget and no fallback, and a listed
// one still needs the vendor's own verification.
import { domainToASCII } from 'node:url'

export const maxHostnames = 16
const settings = Object.freeze({
  tencent: 'TENCENT_HOSTNAME',
  geetest: 'GEETEST_HOSTNAME',
  turnstile: 'TURNSTILE_HOSTNAME',
  hcaptcha: 'HCAPTCHA_HOSTNAME',
  recaptcha: 'RECAPTCHA_HOSTNAME'
})
export const hostnameFields = Object.freeze(Object.values(settings))
export const HOSTNAME_NOT_AUTHORIZED = 'hostname-not-authorized'

const label = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/
// Lower case, punycode, without a trailing dot; null when it is no hostname
// (a scheme, a port, a path, a wildcard, an IPv6 literal).
function normalize(value) {
  if (typeof value !== 'string' || value.length > 253 || /[^\p{L}\p{M}\p{N}.-]/u.test(value)) return null
  const name = domainToASCII(value).toLowerCase().replace(/\.$/, '')
  return name && name.length <= 253 && name.split('.').every(part => label.test(part)) ? name : null
}

/** 'a.example.com, b.example.com' -> ['a.example.com', 'b.example.com']; throws on anything else. */
export function parseHostnames(value) {
  if (typeof value !== 'string' || !value.trim()) return []
  const names = value.split(/[\s,]+/).filter(Boolean).map(normalize)
  if (names.includes(null) || names.length > maxHostnames) throw new TypeError('Invalid login hostname')
  return [...new Set(names)]
}

/** The same list, or [] when it is missing or invalid. */
export function validHostnames(value) {
  try {
    return parseHostnames(value)
  } catch { return [] }
}

/** The hostname of an Origin header value, or null. */
export function originHostname(origin) {
  if (typeof origin !== 'string' || !URL.canParse(origin)) return null
  const url = new URL(origin)
  return ['http:', 'https:'].includes(url.protocol) && url.origin === origin ? normalize(url.hostname) : null
}

/**
 * The hostnames on which the administrator expects a provider to work:
 * { names, source } with source 'setting', 'public-origin' (the host accepts
 * sign-in from that one origin only) or null (nothing configured).
 */
export function expectedHostnames(env, provider) {
  const names = parseHostnames(env[settings[provider]])
  if (names.length) return { names, source: 'setting' }
  const own = originHostname(env.PUBLIC_ORIGIN)
  return own ? { names: [own], source: 'public-origin' } : { names: [], source: null }
}

/**
 * 'expected', 'unauthorized' (not among the configured hostnames) or
 * 'unknown' (nothing configured, or no usable origin). Only 'expected' may
 * ever get a fallback CAPTCHA.
 */
export function hostnameState(env, provider, origin) {
  if (!Object.hasOwn(settings, provider)) return 'expected'
  const { names } = expectedHostnames(env, provider)
  const name = originHostname(origin)
  if (!names.length || !name) return 'unknown'
  return names.includes(name) ? 'expected' : 'unauthorized'
}

// The field that names the vendor's site key: a confirmation belongs to it.
const siteKeys = { turnstile: 'TURNSTILE_SITE_KEY', recaptcha: 'RECAPTCHA_SITE_KEY' }

/**
 * What this process has seen, for the console only; nothing reads it to
 * decide a sign-in. confirm: the vendor's own answer named a configured
 * hostname. refuse: a visitor on an unlisted hostname got no challenge.
 */
export function createHostnameLog(now = Date.now) {
  const confirmed = new Map()
  const refused = new Map()
  return {
    confirm(env, provider, hostname) {
      const siteKey = env[siteKeys[provider]]
      if (confirmed.get(provider)?.siteKey !== siteKey) confirmed.set(provider, { siteKey, names: new Map() })
      confirmed.get(provider).names.set(hostname, now())
    },
    refuse(provider, hostname) {
      refused.set(provider, { count: (refused.get(provider)?.count || 0) + 1, at: now(), hostname })
    },
    report(env, types, origin) {
      return {
        current: originHostname(origin),
        canonical: originHostname(env.PUBLIC_ORIGIN),
        providers: Object.fromEntries(types.filter(type => Object.hasOwn(settings, type)).map((provider) => {
          const { names, source } = expectedHostnames(env, provider)
          const seen = confirmed.get(provider)
          const known = seen && seen.siteKey === env[siteKeys[provider]] ? seen.names : new Map()
          return [provider, {
            expected: names.map(name => ({ name, confirmedAt: known.get(name) || null })),
            source,
            state: hostnameState(env, provider, origin),
            // Whether the vendor's verification names the hostname at all.
            reported: Object.hasOwn(siteKeys, provider),
            refused: refused.get(provider) || null
          }]
        }))
      }
    }
  }
}
