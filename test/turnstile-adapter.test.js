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

// As the genuine service answers a secret it does not know: HTTP 400, with
// the reason in the body of an ordinary answer.
test('the reason in an HTTP 400 answer decides, for the health probe and for a visitor\'s answer', async () => {
  const answer = (status, body) => async () => ({ ok: status === 200, status, json: async () => typeof body === 'string' ? JSON.parse(body) : body })
  const refused = (...codes) => ({ 'success': false, 'error-codes': codes, 'messages': [] })
  const cases = [
    // status, body, health result, code of a refused visitor
    [400, refused('invalid-input-secret'), ['config', 'secret'], 'turnstile-config'],
    [400, refused('missing-input-secret'), ['config', 'secret'], 'turnstile-config'],
    [200, refused('invalid-input-secret'), ['config', 'secret'], 'turnstile-config'],
    [400, refused('invalid-input-response'), ['ok', undefined], 'turnstile-rejected'],
    [200, refused('invalid-input-response'), ['ok', undefined], 'turnstile-rejected'],
    [200, refused('timeout-or-duplicate'), ['inconclusive', 'unexpected-answer'], 'turnstile-expired'],
    [400, refused('something-new'), ['inconclusive', 'unexpected-answer'], 'turnstile-rejected'],
    [400, '<html>blocked</html>', ['inconclusive', 'http-400'], 'turnstile-service-unavailable'],
    [400, { success: false }, ['inconclusive', 'http-400'], 'turnstile-service-unavailable'],
    [400, { 'success': true, 'error-codes': ['x'] }, ['inconclusive', 'http-400'], 'turnstile-service-unavailable'],
    [403, refused('invalid-input-secret'), ['inconclusive', 'http-403'], 'turnstile-service-unavailable'],
    [429, refused('invalid-input-secret'), ['rate-limited', 'http-429'], 'captcha-rate-limited'],
    [503, refused('invalid-input-secret'), ['unavailable', 'http-503'], 'turnstile-service-unavailable'],
    [200, refused('internal-error'), ['unavailable', 'internal-error'], 'turnstile-service-unavailable']
  ]
  for (const [status, body, [result, code], category] of cases) {
    const adapter = createTurnstile(cf, answer(status, body))
    const probed = await adapter.probe()
    assert.deepEqual([probed.result, probed.code], [result, code], status + ' ' + JSON.stringify(body))
    const seen = []
    assert.equal(await adapter.verify(proof, '192.0.2.1', challengeId, reason => seen.push(reason)), false)
    assert.deepEqual(seen, [category], status + ' ' + JSON.stringify(body))
  }
  const slow = async () => {
    throw Object.assign(new Error('late'), { name: 'TimeoutError' })
  }
  assert.deepEqual(await createTurnstile(cf, slow).probe(), { result: 'unavailable', code: 'timeout' })
  // A success never follows from anything but an ordinary HTTP 200 answer.
  const good = { success: true, hostname: 'example.com', action: 'login', cdata: challengeId }
  assert.equal(await createTurnstile(cf, answer(200, good)).verify(proof, '192.0.2.1', challengeId), true)
  for (const status of [201, 400, 500]) assert.equal(await createTurnstile(cf, answer(status, good)).verify(proof, '192.0.2.1', challengeId), false)
})
