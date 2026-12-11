import { TOTP } from 'otpauth'

// The issuer must not contain a colon (reserved as the issuer/label separator).
// Browser hostname excludes ports; IPv6 literals are rendered without colons.
export function totpIssuer(hostname) {
  const host = typeof hostname === 'string' ? hostname.trim().toLowerCase() : ''
  if (/^\[[0-9a-f:.]+\]$/.test(host)) return 'ipv6-' + host.slice(1, -1).replaceAll(':', '_')
  return /^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9.])?$/.test(host) ? host : 'localhost'
}

// getRandomValues is also available on local HTTP pages, unlike randomUUID.
export function newTotpSuffix() {
  return Array.from(globalThis.crypto.getRandomValues(new Uint8Array(8)), byte => byte.toString(16).padStart(2, '0')).join('')
}

export function totpEnrollment(secret, hostname, suffix = newTotpSuffix()) {
  if (!/^[a-f0-9]{16}$/.test(suffix)) throw new TypeError('Invalid enrollment suffix')
  const issuer = totpIssuer(hostname)
  const label = 'Administrator-' + suffix
  const uri = new TOTP({ issuer, label, secret, algorithm: 'SHA1', digits: 6, period: 30 }).toString()
  return { name: issuer + ':' + label, uri }
}

export function enrollmentHostname(publicOrigin, hostHeader) {
  try {
    const url = new URL(publicOrigin || 'http://' + hostHeader)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password || url.pathname !== '/' || url.search || url.hash) return 'localhost'
    return url.hostname
  } catch { return 'localhost' }
}
