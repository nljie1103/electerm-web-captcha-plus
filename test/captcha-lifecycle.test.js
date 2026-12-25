// The server's side of a CAPTCHA's life (login/captcha.js): one validity
// period for every provider, each part ending alone, and nothing that ended
// ever counting again.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createLoginMfa } from '../login/engine.js'
import { validitySeconds } from '../login/validity.js'
import { functionalLimits } from './limits-env.js'

const browserKey = 'a'.repeat(64)
const commercial = ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha']
const providers = ['image', 'slider', 'altcha', 'tianai', ...commercial]
const req = (body, { ip = '192.0.2.40', origin = 'https://example.test' } = {}) => ({ body, socket: { remoteAddress: ip }, headers: { origin } })
let serial = 0
// A fresh vendor token each time, as from a vendor.
const proofs = {
  image: () => 'ABCD2',
  slider: () => 40,
  altcha: () => ({ payload: 'fixture' }),
  tianai: () => ({ track: [] }),
  tencent: () => ({ ticket: 'ticket-' + ++serial, randstr: 'fixture' }),
  geetest: () => ({ lot_number: 'lot-' + ++serial }),
  turnstile: () => ({ token: 'token-' + ++serial }),
  hcaptcha: () => ({ token: 'token-' + ++serial }),
  recaptcha: () => ({ token: 'token-' + ++serial })
}

function setup(t, CAPTCHA_TYPE, env = {}, options = {}) {
  let now = 1_800_000_000_000
  t.mock.method(Date, 'now', () => now)
  let images = 0
  const checked = []
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE, ...env }, {
    captchaFactory: async type => type === 'slider' ? { answer: 40, publicData: { type: 'slider', image: 'fixture' } } : { answer: 'ABCD2', publicData: { type: 'image', image: 'image-' + ++images } },
    altchaProvider: { generate: async () => ({}), verify: async () => true },
    tianaiProvider: { generate: async () => ({ id: 'fixture', data: { type: 'SLIDER' } }), verify: async () => true },
    cloudProviders: Object.fromEntries(commercial.map(type => [type, { publicConfig: {}, verify: async (proof) => {
      checked.push(proof)
      return true
    } }])),
    ...options
  })
  const ask = async (body = {}, from) => {
    const answer = { status: 200 }
    const res = {
      set: () => res,
      status: (code) => {
        answer.status = code
        return res
      },
      sendStatus: (code) => {
        answer.status = code
      },
      json: (value) => {
        answer.body = value
      }
    }
    await mfa.challenge(req(body, from), res, from?.browserKey ?? browserKey)
    return answer
  }
  const parts = new Map()
  let id
  const page = {
    mfa,
    ask,
    checked,
    parts,
    now: () => now,
    pass: (seconds) => {
      now += seconds * 1000
    },
    get id() { return id },
    open: async () => {
      const { body } = await ask({ browser: true, refresh: true })
      id = body.id
      parts.clear()
      for (const part of body.challenges) parts.set(part.answerKey || part.type, part)
      return body
    },
    retry: async (key) => {
      const answer = await ask({ captchaId: id, retryPart: key })
      if (answer.body?.part) parts.set(key, answer.body.part)
      return answer
    },
    verify: (key, proof = proofs[key.split(':')[0]](), partId = parts.get(key).id) => mfa.verifyCaptchaPart(req({ captchaId: id, part: key, partId, proof }), now, browserKey),
    solve: async (key) => {
      if (parts.get(key).deferred) assert.equal((await page.retry(key)).status, 200)
      const result = await page.verify(key)
      assert.equal(result.status, 200, key)
      return result
    },
    login: (captchaReceipt, from) => mfa.verifyCaptcha(req({ captchaId: id, captchaReceipt }, from), now, from?.browserKey ?? browserKey)
  }
  return page
}

test('the validity period: 120 seconds by default, whole seconds from 60 to 600, never anything else', () => {
  assert.equal(validitySeconds({}), 120)
  assert.equal(validitySeconds({ CAPTCHA_VALIDITY_SECONDS: '' }), 120)
  for (const good of ['60', '120', '600']) assert.equal(validitySeconds({ CAPTCHA_VALIDITY_SECONDS: good }), +good)
  for (const bad of ['0', '-1', '59', '601', '1e3', '99999', 'forever', 'Infinity', '120.5', 300]) {
    assert.throws(() => validitySeconds({ CAPTCHA_VALIDITY_SECONDS: bad }), TypeError, String(bad))
    assert.throws(() => createLoginMfa({ ENABLE_AUTH: '1', CAPTCHA_TYPE: 'image', CAPTCHA_VALIDITY_SECONDS: bad }), TypeError)
  }
})

for (const seconds of [undefined, '60', '300', '600']) {
  test('every provider, Tencent included, counts for ' + (seconds || 'the default 120') + ' seconds after the server accepted it', async (t) => {
    const valid = Number(seconds || 120)
    for (const provider of providers) {
      const page = setup(t, provider, seconds ? { CAPTCHA_VALIDITY_SECONDS: seconds } : {})
      await page.open()
      let { receipt, partExpiresInMs, expiresInMs } = await page.solve(provider)
      assert.deepEqual([partExpiresInMs[provider], expiresInMs], [valid * 1000, valid * 1000], provider)
      page.pass(valid)
      assert.equal(await page.login(receipt), false, provider + ' at its limit')
      assert.deepEqual(page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey).expiredParts, [provider])
      // The same page goes on: a new challenge, a new receipt.
      assert.equal((await page.retry(provider)).status, 200, provider)
      ;({ receipt } = await page.solve(provider))
      page.pass(valid - 1)
      assert.equal(await page.login(receipt), true, provider + ' one second before its limit')
      assert.equal(await page.login(receipt), false, 'once')
      t.mock.restoreAll()
    }
  })
}

test('with all providers on, each one ends by its own clock and only it is repeated', async (t) => {
  const page = setup(t, providers.join(','))
  await page.open()
  for (const provider of providers) {
    await page.solve(provider)
    page.pass(10)
  }
  // Nine parts, ten seconds apart: the first is 90 seconds old.
  let state = page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey)
  assert.deepEqual(state.verifiedParts.toSorted(), providers.toSorted())
  page.pass(30)
  state = page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey)
  assert.deepEqual([state.expiredParts, state.verifiedParts.length], [['image'], 8])
  page.pass(20)
  state = page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey)
  assert.deepEqual([state.expiredParts.toSorted(), state.verifiedParts.length], [['altcha', 'image', 'slider'], 6])
  let last
  for (const provider of ['image', 'slider', 'altcha']) {
    assert.equal((await page.retry(provider)).status, 200)
    last = await page.solve(provider)
  }
  assert.match(last.receipt, /^[a-f0-9]{64}$/, 'all nine at the same time')
  // The oldest of them is Tianai now; the receipt ends with it.
  assert.equal(last.expiresInMs, page.parts && Math.min(...Object.values(last.partExpiresInMs)))
  assert.equal(last.expiresInMs, 10_000)
  assert.equal(await page.login(last.receipt), true)
})

test('all of them expire at once: every one can be done again on the same page', async (t) => {
  const page = setup(t, providers.join(','))
  await page.open()
  let last
  for (const provider of providers) last = await page.solve(provider)
  const old = last.receipt
  page.pass(120)
  assert.equal(await page.login(old), false)
  const state = page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey)
  assert.deepEqual([state.verifiedParts, state.expiredParts.toSorted()], [[], providers.toSorted()])
  for (const provider of providers) {
    assert.equal((await page.retry(provider)).status, 200, provider)
    last = await page.solve(provider)
  }
  assert.notEqual(last.receipt, old)
  assert.equal(await page.login(old), false)
  assert.equal(await page.login(last.receipt), true)
})

test('an expired or replaced challenge takes no late answer, and a live one is not replaced', async (t) => {
  const page = setup(t, 'image,hcaptcha')
  await page.open()
  await page.solve('hcaptcha')
  const first = page.parts.get('image').id
  // Another image: the answer to the one before is worth nothing.
  const refreshed = await page.retry('image')
  assert.equal(refreshed.status, 200)
  assert.notEqual(refreshed.body.part.id, first)
  assert.equal(refreshed.body.part.image, 'image-2')
  assert.deepEqual(refreshed.body.verifiedParts, ['hcaptcha'], 'the other one stays')
  assert.equal((await page.verify('image', 'ABCD2', first)).status, 409)
  const done = await page.verify('image')
  assert.equal(done.status, 200)
  // Verified and still valid: nothing to repeat; the state comes instead, for
  // a browser that never received it.
  const again = await page.retry('hcaptcha')
  assert.deepEqual([again.status, again.body.error, again.body.verifiedParts.length, again.body.receipt], [409, 'captcha-state', 2, done.receipt])
  page.pass(120)
  assert.equal((await page.verify('image')).status, 422)
  assert.equal((await page.verify('image')).error, 'captcha-expired')
  const image = await page.retry('image')
  assert.deepEqual([image.status, image.body.expiredParts], [200, ['hcaptcha']])
})

test('a vendor token is checked once and never again, however long the verification counts', async (t) => {
  const page = setup(t, 'recaptcha,tencent', { CAPTCHA_VALIDITY_SECONDS: '600' })
  await page.open()
  const token = { token: 'used-once' }
  assert.equal((await page.verify('recaptcha', token)).status, 200)
  page.pass(590)
  assert.deepEqual(page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey).verifiedParts, ['recaptcha'])
  page.pass(10)
  assert.equal((await page.retry('recaptcha')).status, 200)
  assert.equal((await page.verify('recaptcha', token)).status, 422, 'the same token is refused')
  assert.deepEqual(page.checked, [token], 'and the vendor is not asked about it')
})

test('a receipt belongs to one browser, one address, one hostname and one process', async (t) => {
  const page = setup(t, 'image')
  await page.open()
  const { receipt } = await page.solve('image')
  const other = setup(t, 'image')
  assert.equal(await other.mfa.verifyCaptcha(req({ captchaId: page.id, captchaReceipt: receipt }), page.now(), browserKey), false)
  assert.equal(await page.login(receipt, { browserKey: 'b'.repeat(64) }), false)
  assert.equal(await page.login(receipt, { browserKey: '' }), false)
  assert.equal(await page.login(receipt, { ip: '192.0.2.41' }), false)
  assert.equal(await page.login(receipt, { origin: 'https://other.test' }), false)
  assert.equal(page.mfa.captchaState(req({ captchaId: page.id }), page.now(), 'b'.repeat(64)), null)
  assert.equal(await page.login(receipt), true)
})

test('a provider that is down during the retry fails that part only, and works again afterwards', async (t) => {
  let down = false
  const page = setup(t, 'tianai,hcaptcha', {}, { tianaiProvider: { generate: async () => {
    if (down) throw new Error('fixture outage')
    return { id: 'fixture', data: {} }
  }, verify: async () => true } })
  await page.open()
  await page.solve('tianai')
  page.pass(60)
  await page.solve('hcaptcha')
  page.pass(60)
  down = true
  assert.equal((await page.retry('tianai')).status, 503)
  assert.equal((await page.verify('tianai')).status, 422, 'the old challenge is not answered instead')
  assert.deepEqual(page.mfa.captchaState(req({ captchaId: page.id }), page.now(), browserKey).verifiedParts, ['hcaptcha'])
  down = false
  assert.equal((await page.retry('tianai')).status, 200)
  const { receipt } = await page.solve('tianai')
  assert.equal(await page.login(receipt), true)
})

test('retries stay inside the existing limits; a commercial part does not spend the budget of new images', async (t) => {
  // The default policy: 8 new challenges and 12 regenerations a minute.
  const page = setup(t, 'image,' + commercial.join(','), { RATE_LIMIT_ENABLED: '1', RL_IP_REGENERATE_PER_SECOND: '0' })
  await page.open()
  for (const provider of commercial) assert.equal((await page.retry(provider)).status, 200, provider)
  let images = 0
  let answer
  do {
    answer = await page.retry('image')
    if (answer.status === 200) images++
  } while (answer.status === 200 && images < 50)
  assert.deepEqual([answer.status, answer.body.error], [429, 'rate-limited'])
  assert.equal(images, 7, 'one page and seven more images')
  // Refused before anything was replaced: the image on show still counts.
  assert.equal((await page.verify('image')).status, 200)
  let renewals = 0
  while ((await page.retry('hcaptcha')).status === 200 && renewals < 50) renewals++
  assert.equal(renewals, 0, 'twelve regenerations of any kind, then none')
})
