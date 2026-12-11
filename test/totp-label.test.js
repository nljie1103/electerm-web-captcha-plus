import test from 'node:test'
import assert from 'node:assert/strict'
import { Secret, TOTP, URI } from 'otpauth'
import { totpEnrollment, newTotpSuffix, enrollmentHostname } from '../settings/totp-label.js'

test('domain issuer and random account label round-trip without changing TOTP codes', () => {
  const secret = new Secret({ size: 20 })
  const suffix = newTotpSuffix()
  const a = totpEnrollment(secret, 'electerm.example.org', suffix)
  const b = totpEnrollment(secret, 'electerm.example.org')
  const c = totpEnrollment(secret, 'electerm.example.com')
  assert.match(a.name, /^electerm\.example\.org:Administrator-[a-f0-9]{16}$/)
  assert.notEqual(a.name, b.name)
  assert.notEqual(a.name, c.name)
  assert.deepEqual(totpEnrollment(secret, 'electerm.example.org', suffix), a)
  const decoded = URI.parse(a.uri)
  assert.equal(decoded.issuer, 'electerm.example.org')
  assert.equal(decoded.label, 'Administrator-' + suffix)
  assert.equal(decoded.secret.base32, secret.base32)
  assert.equal(decoded.algorithm, 'SHA1')
  assert.equal(decoded.digits, 6)
  assert.equal(decoded.period, 30)
  const timestamp = 1800000000000
  assert.equal(decoded.generate({ timestamp }), new TOTP({ secret }).generate({ timestamp }))
})

test('server hostname uses configured public origin, direct host otherwise; IPv6 stays URI-compatible', () => {
  assert.equal(enrollmentHostname('https://electerm.example.org', 'localhost:5577'), 'electerm.example.org')
  assert.equal(enrollmentHostname('', 'electerm.example.com:8080'), 'electerm.example.com')
  assert.equal(enrollmentHostname('', 'user@wrong.example'), 'localhost')
  const v6 = totpEnrollment(new Secret({ size: 20 }), '[::1]')
  assert.equal(URI.parse(v6.uri).issuer, 'ipv6-__1')
})
