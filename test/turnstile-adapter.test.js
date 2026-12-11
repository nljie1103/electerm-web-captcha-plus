import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createTurnstile } from '../captcha/turnstile.js'

const cf = { TURNSTILE_SITE_KEY: 'fixture-public-key', TURNSTILE_SECRET_KEY: 'fixture-private-key', TURNSTILE_HOSTNAME: 'example.com' }
const challengeId = 'a'.repeat(64)
const proof = { token: 'fixture-token' }

test('Turnstile verifies only official Siteverify success for expected hostname action and challenge', async () => {
  const good = { success: true, hostname: 'example.com', action: 'login', cdata: challengeId }
  const adapter = createTurnstile(cf, async (url, options) => {
    assert.equal(url, 'https://challenges.cloudflare.com/turnstile/v0/siteverify')
    assert.equal(options.body.get('secret'), cf.TURNSTILE_SECRET_KEY)
    assert.equal(options.body.get('response'), proof.token)
    assert.equal(options.body.get('remoteip'), '192.0.2.1')
    assert.equal(options.redirect, 'error')
    assert.equal(options.method, 'POST')
    return { ok: true, json: async () => good }
  })
  assert.equal(adapter.publicConfig.secret, undefined)
  assert.equal(await adapter.verify(proof, '192.0.2.1', challengeId), true)
  assert.equal(await adapter.verify({ ...proof, success: true }, '192.0.2.1', challengeId), false)
  for (const result of [{ ...good, hostname: 'other.example' }, { ...good, action: 'other' }, { ...good, cdata: 'wrong' }, { ...good, success: false }, { success: true }]) {
    assert.equal(await createTurnstile(cf, async () => ({ ok: true, json: async () => result })).verify(proof, '192.0.2.1', challengeId), false)
  }
  assert.equal(await createTurnstile(cf, async () => {
    throw new Error('offline')
  }).verify(proof, '192.0.2.1', challengeId), false)
  assert.throws(() => createTurnstile({ ...cf, TURNSTILE_SITE_KEY: '1x00000000000000000000AA' }), /Invalid/)
  assert.throws(() => createTurnstile({ ...cf, TURNSTILE_HOSTNAME: 'example.com/path' }), /Invalid/)
})
