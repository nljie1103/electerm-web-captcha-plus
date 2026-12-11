import test from 'node:test'
import assert from 'node:assert/strict'
import { Secret, TOTP, URI } from 'otpauth'
import { totpEnrollment, newTotpSuffix, enrollmentHostname } from '../settings/totp-label.js'

test('domain issuer and random account label round-trip without changing TOTP codes', () => {
  const secret = new Secret({ size: 20 })
  const suffix = newTotpSuffix()
  const a = totpEnrollment(secret, 'electerm.96.contact', suffix)
  const b = totpEnrollment(secret, 'electerm.96.contact')
  const c = totpEnrollment(secret, 'electerm2.jiuliu.org')
  assert.match(a.name, /^electerm\.96\.contact:Administrator-[a-f0-9]{16}$/)
  assert.notEqual(a.name, b.name)
  assert.notEqual(a.name, c.name)
  assert.deepEqual(totpEnrollment(secret, 'electerm.96.contact', suffix), a)
  const decoded = URI.parse(a.uri)
  assert.equal(decoded.issuer, 'electerm.96.contact')
  assert.equal(decoded.label, 'Administrator-' + suffix)
  assert.equal(decoded.secret.base32, secret.base32)
  assert.equal(decoded.algorithm, 'SHA1')
  assert.equal(decoded.digits, 6)
  assert.equal(decoded.period, 30)
  const timestamp = 1800000000000
  assert.equal(decoded.generate({ timestamp }), new TOTP({ secret }).generate({ timestamp }))
})

test('server hostname uses configured public origin, direct host otherwise; IPv6 stays URI-compatible', () => {
  assert.equal(enrollmentHostname('https://electerm.96.contact', 'localhost:5577'), 'electerm.96.contact')
  assert.equal(enrollmentHostname('', 'electerm2.jiuliu.org:8080'), 'electerm2.jiuliu.org')
  assert.equal(enrollmentHostname('', 'user@wrong.example'), 'localhost')
  const v6 = totpEnrollment(new Secret({ size: 20 }), '[::1]')
  assert.equal(URI.parse(v6.uri).issuer, 'ipv6-__1')
})
