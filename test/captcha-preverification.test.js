import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createLoginMfa } from '../login/engine.js'
import { functionalLimits } from './limits-env.js'

const req = body => ({ body, socket: { remoteAddress: '192.0.2.10' }, headers: { origin: 'https://example.test' } })
const generate = async (mfa) => {
  let challenge
  await mfa.challenge(req({}), { json: (value) => {
    challenge = value
  } })
  assert.ok(challenge?.id)
  return challenge
}

test('all eight providers are verified before login; only complete batch issues one-time receipt', async () => {
  const calls = []
  const cloud = Object.fromEntries(['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'].map(type => [type, {
    publicConfig: {},
    verify: async () => {
      calls.push(type)
      return true
    }
  }]))
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'image,altcha,tianai,tencent,geetest,turnstile,hcaptcha,recaptcha' }, {
    characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }),
    altchaProvider: { generate: async () => ({}), verify: async () => {
      calls.push('altcha')
      return true
    } },
    tianaiProvider: { generate: async () => ({ id: 'fixture', data: {} }), verify: async () => {
      calls.push('tianai')
      return true
    } },
    cloudProviders: cloud
  })
  const c = await generate(mfa)
  const proofs = { image: 'ABCD2', altcha: { payload: 'fixture' }, tianai: { track: [] }, tencent: { ticket: 'fixture-tencent' }, geetest: { lot_number: 'fixture-geetest' }, turnstile: { token: 'fixture-turnstile' }, hcaptcha: { token: 'fixture-hcaptcha' }, recaptcha: { token: 'fixture-recaptcha' } }
  let receipt
  for (const [i, part] of c.challenges.entries()) {
    const r = await mfa.verifyCaptchaPart(req({ captchaId: c.id, part: part.type, proof: proofs[part.type] }), Date.now())
    assert.equal(r.status, 200)
    assert.equal(r.verified, part.type)
    if (i < 7) {
      assert.equal(r.receipt, undefined)
      assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: c.id }), Date.now()), false)
    } else receipt = r.receipt
  }
  assert.equal(calls.length, 7)
  assert.match(receipt, /^[a-f0-9]{64}$/)
  assert.notEqual(receipt, c.id)
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaAnswer: proofs }), Date.now()), false)
  const login = req({ captchaId: c.id, captchaReceipt: receipt })
  assert.equal(await mfa.verifyCaptcha({ ...login, headers: { origin: 'https://other.test' } }, Date.now()), false)
  assert.equal(await mfa.verifyCaptcha({ ...login, socket: { remoteAddress: '192.0.2.11' } }, Date.now()), false)
  assert.equal(await mfa.verifyCaptcha(login, Date.now()), true)
  assert.equal(await mfa.verifyCaptcha(login, Date.now()), false)
  assert.equal(calls.length, 7)
})

test('wrong Tianai proof fails immediately and invalidates batch without granting receipt', async () => {
  let calls = 0
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'tianai' }, {
    tianaiProvider: { generate: async () => ({ id: 'fixture', data: {} }), verify: async () => {
      calls++
      return false
    } }
  })
  const c = await generate(mfa)
  const body = req({ captchaId: c.id, part: 'tianai', proof: { fixture: true } })
  assert.deepEqual(await mfa.verifyCaptchaPart(body, Date.now()), { status: 401 })
  assert.deepEqual(await mfa.verifyCaptchaPart(body, Date.now()), { status: 401 })
  assert.equal(calls, 1)
})

test('parallel submissions and unrecognized parts cannot issue extra receipts; original expiry remains', async () => {
  let release
  const gate = new Promise((resolve) => {
    release = resolve
  })
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'altcha' }, {
    altchaProvider: { generate: async () => ({}), verify: async () => {
      await gate
      return true
    } }
  })
  const c = await generate(mfa)
  const body = req({ captchaId: c.id, part: 'altcha', proof: { payload: 'fixture' } })
  assert.equal((await mfa.verifyCaptchaPart(req({ ...body.body, part: 'unknown' }), Date.now())).status, 409)
  const pending = mfa.verifyCaptchaPart(body, Date.now())
  assert.equal((await mfa.verifyCaptchaPart(body, Date.now())).status, 409)
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaAnswer: body.body.proof }), Date.now()), false)
  release()
  const r = await pending
  assert.ok(r.receipt)
  assert.ok(r.expiresInMs <= 120000)
  assert.equal((await mfa.verifyCaptchaPart(body, Date.now())).status, 409)
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: r.receipt }), Date.now() + 120001), false)
})

test('cloud-only waiting widgets do not consume the two-minute verification window until first proof', async () => {
  let checked = 0
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'recaptcha' }, {
    cloudProvider: { publicConfig: { sitekey: 'fixture' }, verify: async () => {
      checked++
      return true
    } }
  })
  const originalNow = Date.now
  const initial = originalNow()
  let now = initial
  Date.now = () => now
  try {
    let c
    const generateWaiting = async () => mfa.challenge(req({}), { json: (value) => {
      c = value
    } }, 'fixture-browser')
    await generateWaiting()
    assert.equal(c.challenges[0].waiting, true)
    assert.equal(c.partExpiresInMs.recaptcha, undefined)
    assert.equal(c.expiresInMs, 1800000)
    const id = c.id
    const partId = c.challenges[0].id
    now += 10 * 60_000
    await generateWaiting()
    assert.equal(c.id, id)
    assert.equal(c.challenges[0].waiting, true)
    assert.equal(checked, 0)
    const result = await mfa.verifyCaptchaPart(req({ captchaId: id, part: 'recaptcha', partId, proof: { token: 'fixture-token' } }), now, 'fixture-browser')
    assert.equal(result.status, 200)
    assert.equal(result.expiresInMs, 120000)
    assert.match(result.receipt, /^[a-f0-9]{64}$/)
    assert.equal(checked, 1)
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: id, captchaReceipt: result.receipt }), now + 120001, 'fixture-browser'), false)
    now = initial + 31 * 60_000
    assert.equal((await mfa.verifyCaptchaPart(req({ captchaId: id, part: 'recaptcha', partId, proof: { token: 'another-fixture' } }), now, 'other-browser')).status, 410)
    assert.equal((await mfa.verifyCaptchaPart(req({ captchaId: id, part: 'recaptcha', partId, proof: { token: 'another-fixture' } }), now)).status, 410)
    await generateWaiting()
    assert.notEqual(c.id, id)
    const idleId = c.id
    now += 31 * 60_000
    assert.equal((await mfa.verifyCaptchaPart(req({ captchaId: idleId, part: 'recaptcha', partId: c.challenges[0].id, proof: { token: 'expired-wait-fixture' } }), now, 'fixture-browser')).status, 410)
    assert.equal(checked, 1)
  } finally { Date.now = originalNow }
})

test('mixed cloud and local CAPTCHA retains the real local challenge expiry', async () => {
  const originalNow = Date.now
  const now = originalNow()
  Date.now = () => now
  try {
    const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'image,recaptcha' }, {
      characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }),
      cloudProviders: { recaptcha: { publicConfig: {}, verify: async () => true } }
    })
    let c
    await mfa.challenge(req({}), { json: (value) => {
      c = value
    } }, 'fixture-browser')
    assert.equal(c.waiting, undefined)
    assert.equal(c.independent, true)
    assert.equal(c.expiresInMs, 1800000)
    assert.equal(c.partExpiresInMs.image, 120000)
    assert.equal(c.partExpiresInMs.recaptcha, undefined)
    assert.equal((await mfa.verifyCaptchaPart(req({ captchaId: c.id, part: 'image', partId: c.challenges[0].id, proof: 'ABCD2' }), Date.now() + 120001, 'fixture-browser')).status, 422)
  } finally { Date.now = originalNow }
})

test('browser combination preserves verified parts across an independent failure and retry', async () => {
  let renders = 0
  const calls = []
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'hcaptcha,image,recaptcha' }, {
    characterFactory: async () => {
      renders++
      return { answer: 'ABCD2', publicData: { type: 'image', image: 'fixture-' + renders } }
    },
    cloudProviders: Object.fromEntries(['hcaptcha', 'recaptcha'].map(provider => [provider, {
      publicConfig: {},
      verify: async () => {
        calls.push(provider)
        return true
      }
    }]))
  })
  let body
  let status = 200
  const res = { json: (value) => {
    body = value
  }, sendStatus: (value) => { status = value }, status(value) {
    status = value
    return this
  }, set() {
    return this
  } }
  const get = async (data = {}, browser = 'fixture-browser') => {
    status = 200
    await mfa.challenge(req(data), res, browser)
    return { status, body }
  }
  const first = (await get()).body
  const [h, image, google] = first.challenges
  const verify = (part, proof) => mfa.verifyCaptchaPart(req({ captchaId: first.id, part: part.type, partId: part.id, proof }), Date.now(), 'fixture-browser')
  assert.equal((await verify(h, { token: 'fixture-h' })).status, 200)
  assert.equal((await verify(image, 'wrong')).status, 422)
  assert.equal((await verify(google, { token: 'fixture-g' })).status, 200)
  assert.equal((await get({ captchaId: first.id, retryPart: 'hcaptcha' })).status, 409)
  assert.equal((await get({ captchaId: first.id, retryPart: 'image' }, 'other-browser')).status, 410)
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: first.id, captchaReceipt: first.id }), Date.now(), 'fixture-browser'), false)
  const retried = (await get({ captchaId: first.id, retryPart: 'image' })).body
  assert.deepEqual(retried.verifiedParts, ['hcaptcha', 'recaptcha'])
  const replacement = retried.part
  assert.notEqual(replacement.id, image.id)
  assert.equal(renders, 2)
  assert.equal((await verify(image, 'ABCD2')).status, 409)
  const completed = await verify(replacement, 'ABCD2')
  assert.equal(completed.status, 200)
  assert.match(completed.receipt, /^[a-f0-9]{64}$/)
  assert.deepEqual(calls, ['hcaptcha', 'recaptcha'])
  const final = req({ captchaId: first.id, captchaReceipt: completed.receipt })
  assert.equal(await mfa.verifyCaptcha(final, Date.now(), 'fixture-browser'), true)
  assert.equal(await mfa.verifyCaptcha(final, Date.now(), 'fixture-browser'), false)
})

test('automatic Turnstile success and local expiry do not expire other waiting widgets', async () => {
  const mfa = createLoginMfa({ ...functionalLimits, CAPTCHA_VALIDITY_SECONDS: '300', ENABLE_AUTH: '1', CAPTCHA_TYPE: 'turnstile,image,recaptcha' }, {
    characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }),
    cloudProviders: {
      turnstile: { publicConfig: {}, verify: async () => true },
      recaptcha: { publicConfig: {}, verify: async () => true }
    }
  })
  const realNow = Date.now
  let now = realNow()
  Date.now = () => now
  try {
    let data
    let status = 200
    const get = async (body = {}) => {
      status = 200
      await mfa.challenge(req(body), { json: (v) => {
        data = v
      }, sendStatus: (v) => { status = v }, set() {
        return this
      } }, 'fixture-browser')
      assert.equal(status, 200)
      return data
    }
    const c = await get()
    const [cf, image, google] = c.challenges
    const verify = (p, proof) => mfa.verifyCaptchaPart(req({ captchaId: c.id, part: p.type, partId: p.id, proof }), now, 'fixture-browser')
    const first = await verify(cf, { token: 'cf-first' })
    assert.equal(first.status, 200)
    assert.equal(first.partExpiresInMs.turnstile, 300000)
    assert.equal(first.receipt, undefined)
    now += 121000
    assert.equal((await verify(image, 'ABCD2')).status, 422)
    const middle = await verify(google, { token: 'google-first' })
    assert.equal(middle.status, 200)
    assert.deepEqual(middle.verifiedParts, ['turnstile', 'recaptcha'])
    assert.deepEqual(middle.failedParts, ['image'])
    now += 180000
    const later = await get({ captchaId: c.id, retryPart: 'image' })
    assert.deepEqual(later.verifiedParts, ['recaptcha'])
    assert.ok(later.failedParts.includes('turnstile'))
    const newImage = later.part
    assert.equal((await verify(newImage, 'ABCD2')).status, 200)
    const newCf = (await get({ captchaId: c.id, retryPart: 'turnstile' })).part
    assert.equal((await verify(newCf, { token: 'cf-first' })).status, 422)
    const freshCf = (await get({ captchaId: c.id, retryPart: 'turnstile' })).part
    const end = await verify(freshCf, { token: 'cf-fresh' })
    assert.match(end.receipt, /^[a-f0-9]{64}$/)
    assert.ok(end.expiresInMs <= 120000)
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: end.receipt }), now + end.expiresInMs + 1, 'fixture-browser'), false)
    // What expired stays expired: only that part is done again, and the
    // receipt it completes is a new one.
    now += end.expiresInMs + 1
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: end.receipt }), now, 'fixture-browser'), false)
    const newGoogle = (await get({ captchaId: c.id, retryPart: 'recaptcha' })).part
    const again = await verify(newGoogle, { token: 'google-second' })
    assert.notEqual(again.receipt, end.receipt)
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: end.receipt }), now, 'fixture-browser'), false)
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: c.id, captchaReceipt: again.receipt }), now, 'fixture-browser'), true)
  } finally { Date.now = realNow }
})

test('Tianai all-required waiting parts start independently after long idle', async () => {
  const generated = []
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'tianai,recaptcha', TIANAI_TYPE: 'SLIDER,ROTATE', TIANAI_MODE: 'all' }, {
    tianaiProvider: { generate: async (subtype) => {
      generated.push(subtype)
      return { id: subtype, data: { type: subtype } }
    }, verify: async () => true },
    cloudProviders: { recaptcha: { publicConfig: {}, verify: async () => true } }
  })
  const realNow = Date.now
  let now = realNow()
  Date.now = () => now
  try {
    let data
    const get = async (body = {}) => {
      await mfa.challenge(req(body), { json: (v) => {
        data = v
      } }, 'fixture-browser')
      return data
    }
    const c = await get()
    assert.equal(c.challenges.filter(p => p.deferred).length, 2)
    assert.deepEqual(generated, [])
    now += 600000
    assert.equal((await get()).id, c.id)
    const started = await get({ captchaId: c.id, retryPart: 'tianai:SLIDER' })
    assert.deepEqual(generated, ['SLIDER'])
    assert.equal(started.partExpiresInMs['tianai:SLIDER'], 120000)
    assert.equal(started.partExpiresInMs['tianai:ROTATE'], undefined)
    const passed = await mfa.verifyCaptchaPart(req({ captchaId: c.id, part: 'tianai:SLIDER', partId: started.part.id, proof: {} }), now, 'fixture-browser')
    assert.equal(passed.status, 200)
    const rotate = await get({ captchaId: c.id, retryPart: 'tianai:ROTATE' })
    assert.deepEqual(rotate.verifiedParts, ['tianai:SLIDER'])
    assert.deepEqual(generated, ['SLIDER', 'ROTATE'])
  } finally { Date.now = realNow }
})

test('refresh discards ALTCHA, Tianai and commercial verification receipts and partial progress', async () => {
  for (const type of ['altcha', 'tianai', 'recaptcha', 'recaptcha,altcha']) {
    const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: type }, {
      altchaProvider: { generate: async () => ({}), verify: async () => true },
      tianaiProvider: { generate: async () => ({ id: 'fixture', data: { type: 'SLIDER' } }), verify: async () => true },
      cloudProviders: { recaptcha: { publicConfig: {}, verify: async () => true } }
    })
    let data
    const get = async (body = {}) => {
      await mfa.challenge(req(body), { json: (v) => {
        data = v
      } }, 'fixture-browser')
      return data
    }
    const first = await get()
    const part = type === 'tianai' ? (await get({ captchaId: first.id, retryPart: 'tianai' })).part : first.challenges?.[0] || first
    const result = await mfa.verifyCaptchaPart(req({ captchaId: first.id, part: part.type, partId: part.id, proof: { token: 'fixture-token' } }), Date.now(), 'fixture-browser')
    assert.equal(result.status, 200)
    const next = await get()
    assert.notEqual(next.id, first.id, type)
    assert.deepEqual(next.verifiedParts, [])
    assert.equal(next.receipt, undefined)
    assert.equal(await mfa.verifyCaptcha(req({ captchaId: first.id, captchaReceipt: result.receipt }), Date.now(), 'fixture-browser'), false)
    assert.notEqual((await mfa.verifyCaptchaPart(req({ captchaId: first.id, part: part.type, partId: part.id, proof: {} }), Date.now(), 'fixture-browser')).status, 200)
    if (type === 'tianai') assert.equal(next.challenges[0].deferred, true)
  }
})

test('cloud providers receive the verified client address, not the proxy peer', async () => {
  const seen = []
  const cloud = Object.fromEntries(['turnstile', 'hcaptcha'].map(type => [type, {
    publicConfig: {},
    verify: async (proof, ip) => {
      seen.push([type, ip])
      return true
    }
  }]))
  // Behind a trusted proxy the TCP peer is the proxy; clientKey resolves the
  // visitor the proxy vouched for.
  const verified = new Map([['127.0.0.1', '203.0.113.24']])
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'turnstile,hcaptcha' }, {
    cloudProviders: cloud,
    clientKey: r => verified.get(r.socket.remoteAddress) || r.socket.remoteAddress
  })
  const proxied = body => ({ ...req(body), socket: { remoteAddress: '127.0.0.1' } })
  let challenge
  await mfa.challenge(proxied({}), { json: (value) => {
    challenge = value
  } })
  for (const part of challenge.challenges) {
    const r = await mfa.verifyCaptchaPart(proxied({ captchaId: challenge.id, part: part.type, proof: { token: 'fixture-' + part.type } }), Date.now())
    assert.equal(r.status, 200)
  }
  assert.deepEqual(seen, [['turnstile', '203.0.113.24'], ['hcaptcha', '203.0.113.24']])
})
