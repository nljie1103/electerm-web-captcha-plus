import { test } from 'node:test'
import assert from 'node:assert/strict'
import { generateCharacterCaptcha, verifyCharacterCaptcha } from '../captcha/character.js'
import { createLoginMfa } from '../login/engine.js'
import { functionalLimits } from './limits-env.js'

test('character CAPTCHA uses real pinned PNG renderer and only exposes image data', async () => {
  for (let i = 0; i < 20; i++) {
    const { answer, publicData } = await generateCharacterCaptcha()
    assert.match(answer, /^[A-HJ-NP-Z2-9]{5}$/)
    assert.deepEqual(Object.keys(publicData), ['type', 'image'])
    assert.equal(publicData.type, 'image')
    const png = Buffer.from(publicData.image.split(',')[1], 'base64')
    assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a')
    assert.equal(png.readUInt32BE(16), 200)
    assert.equal(png.readUInt32BE(20), 64)
    assert.equal(verifyCharacterCaptcha(answer, answer.toLowerCase()), true)
    assert.equal(verifyCharacterCaptcha(answer, '00000'), false)
    assert.equal(verifyCharacterCaptcha(answer, { answer }), false)
    assert.equal(verifyCharacterCaptcha(answer, answer + '\n'), false)
  }
})

test('character CAPTCHA challenges expire, bind peer and origin, and are consumed on any attempt', async () => {
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'image' }, {
    characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'fixture' } })
  })
  const req = (body = {}, ip = '127.0.0.1', origin = 'http://localhost') => ({ body, socket: { remoteAddress: ip }, headers: { origin } })
  const generate = async () => {
    let c
    await mfa.challenge(req(), { json(value) {
      c = value
    } })
    return c
  }
  const first = await generate()
  const body = c => ({ captchaId: c.id, captchaAnswer: 'abcd2' })
  assert.equal(await mfa.verifyCaptcha(req(body(first), '192.0.2.2'), Date.now()), false)
  assert.equal(await mfa.verifyCaptcha(req(body(first), '127.0.0.1', 'https://other.example'), Date.now()), false)
  assert.equal(await mfa.verifyCaptcha(req({ ...body(first), captchaAnswer: 'ABCDE' }), Date.now()), false)
  assert.equal(await mfa.verifyCaptcha(req(body(first)), Date.now()), false)
  const second = await generate()
  assert.equal(await mfa.verifyCaptcha(req(body(second)), Date.now()), true)
  assert.equal(await mfa.verifyCaptcha(req(body(second)), Date.now()), false)
  const expired = await generate()
  assert.equal(await mfa.verifyCaptcha(req(body(expired)), Date.now() + 120001), false)
})

test('character and ALTCHA must both pass; image validation runs before expensive verification', async () => {
  let calls = 0
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'altcha,image' }, {
    characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'fixture' } }),
    altchaProvider: { generate: async () => ({ signature: 'fixture' }), verify: async (c, p) => {
      calls++
      return p?.payload === 'valid'
    } }
  })
  const req = body => ({ body, socket: { remoteAddress: '127.0.0.1' }, headers: { origin: 'http://localhost' } })
  const generate = async () => {
    let c
    await mfa.challenge(req({}), { json(value) {
      c = value
    } })
    assert.deepEqual(c.challenges.map(p => p.type), ['altcha', 'image'])
    return c
  }
  const verify = (c, captchaAnswer) => mfa.verifyCaptcha(req({ captchaId: c.id, captchaAnswer }), Date.now())
  assert.equal(await verify(await generate(), { image: 'ABCD2' }), false)
  assert.equal(await verify(await generate(), { image: 'ABCDE', altcha: { payload: 'valid' } }), false)
  assert.equal(calls, 0)
  assert.equal(await verify(await generate(), { image: 'ABCD2', altcha: { payload: 'bad' } }), false)
  assert.equal(await verify(await generate(), { image: 'ABCD2', altcha: { payload: 'valid' } }), true)
  assert.equal(calls, 2)
})
