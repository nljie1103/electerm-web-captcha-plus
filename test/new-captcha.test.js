import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHCaptcha } from '../captcha/hcaptcha.js'
import { createAltcha } from '../captcha/altcha.js'
import { solveChallenge } from 'altcha-lib'
import { deriveKey } from 'altcha-lib/algorithms/pbkdf2'

const config = { HCAPTCHA_SITE_KEY: 'abcdef12-3456-7890-abcd-1234567890ab', HCAPTCHA_SECRET_KEY: 'fixture-hcaptcha-secret-not-real' }
test('hCaptcha posts expected sitekey and secret to official verification, fails closed', async () => {
  let calls = 0
  const adapter = createHCaptcha(config, async (url, options) => {
    calls++
    assert.equal(url, 'https://api.hcaptcha.com/siteverify')
    assert.equal(options.body.get('sitekey'), config.HCAPTCHA_SITE_KEY)
    assert.equal(options.body.get('secret'), config.HCAPTCHA_SECRET_KEY)
    assert.equal(options.body.get('response'), 'fixture')
    assert.equal(options.body.get('remoteip'), '192.0.2.1')
    assert.equal(options.redirect, 'error')
    return { ok: true, json: async () => ({ success: calls === 1 }) }
  })
  assert.equal(adapter.publicConfig.secret, undefined)
  assert.equal(await adapter.verify({ token: 'fixture', success: true }), false)
  assert.equal(await adapter.verify({ token: 'fixture' }, '192.0.2.1'), true)
  assert.equal(await adapter.verify({ token: 'fixture' }, '192.0.2.1'), false)
  assert.equal(await createHCaptcha(config, async () => {
    throw Error('offline')
  }).verify({ token: 'fixture' }), false)
  assert.throws(() => createHCaptcha({ ...config, HCAPTCHA_SITE_KEY: '10000000-ffff-ffff-ffff-000000000001' }), /Invalid/)
  assert.throws(() => createHCaptcha({ ...config, HCAPTCHA_SECRET_KEY: '0x' + '0'.repeat(40) }), /Invalid/)
})

test('ALTCHA rejects malformed, forged and different signed challenge proofs', async () => {
  const adapter = createAltcha()
  const challenge = await adapter.generate()
  const solution = await solveChallenge({ challenge, deriveKey })
  assert.ok(solution)
  const payload = (c, s) => ({ payload: Buffer.from(JSON.stringify({ challenge: c, solution: s })).toString('base64') })
  assert.equal(await adapter.verify(challenge, payload(challenge, solution)), true)
  assert.equal(await adapter.verify(challenge, payload(challenge, { ...solution, derivedKey: '0'.repeat(64) })), false)
  assert.equal(await adapter.verify(challenge, payload({ ...challenge, signature: undefined }, solution)), false)
  assert.equal(await adapter.verify(await adapter.generate(), payload(challenge, solution)), false)
  assert.equal(await adapter.verify(challenge, { payload: 'malformed' }), false)
})
