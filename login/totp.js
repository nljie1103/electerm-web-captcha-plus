import { Secret, TOTP } from 'otpauth'
import { canonicalSecret } from './totp-secret.js'

export function createTotp(value = '') {
  const clean = canonicalSecret(value)
  if (!/^[A-Z2-7]+$/.test(clean)) throw new Error('TOTP_SECRET must be Base32')
  const secret = Secret.fromBase32(clean)
  if (secret.buffer.byteLength < 20 || secret.base32 !== clean) {
    throw new Error('TOTP_SECRET must encode at least 20 random bytes in canonical Base32')
  }
  return new TOTP({ secret, algorithm: 'SHA1', digits: 6, period: 30 })
}
