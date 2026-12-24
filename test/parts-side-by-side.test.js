// Parts of one challenge are independent requests: a slow or starting
// provider holds up neither the other parts nor the page, one part never has
// two requests, and none of it weakens what is required for a receipt.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { UNAVAILABLE } from '../captcha/errors.js'
import { createProtection } from '../limits/engine.js'
import { createLoginMfa } from '../login/engine.js'
import { functionalLimits } from './limits-env.js'

const browserKey = 'a'.repeat(64)
const req = body => ({ body, socket: { remoteAddress: '192.0.2.20' }, headers: { origin: 'https://example.test' } })
const gate = () => {
  let open
  const opened = new Promise((resolve) => {
    open = resolve
  })
  return { opened, open }
}
async function ask(mfa, body = {}) {
  const answer = { status: 200, headers: {} }
  const res = {
    set: (name, value) => {
      answer.headers[name] = value
      return res
    },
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
  await mfa.challenge(req(body), res, browserKey)
  return answer
}
const engine = (CAPTCHA_TYPE, options, env = {}) => createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE, TURNSTILE_HOSTNAME: 'example.test', ...env }, {
  characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'fixture' } }),
  ...options
})
const verify = (mfa, challenge, part, proof, id = challenge.challenges.find(p => p.type === part).id) =>
  mfa.verifyCaptchaPart(req({ captchaId: challenge.id, part, partId: id, proof }), Date.now(), browserKey)

test('a slow commercial verification does not block another part; one part has one request; one receipt', async () => {
  const slow = gate()
  let calls = 0
  const mfa = engine('image,turnstile', { cloudProviders: { turnstile: { publicConfig: {}, verify: async () => {
    calls++
    await slow.opened
    return true
  } } } })
  const { body: challenge } = await ask(mfa)
  const pending = verify(mfa, challenge, 'turnstile', { token: 'fixture' })
  assert.equal((await verify(mfa, challenge, 'turnstile', { token: 'fixture' })).status, 409, 'the same part is not verified twice')
  assert.equal((await ask(mfa, { captchaId: challenge.id, retryPart: 'turnstile' })).status, 409, 'nor replaced meanwhile')
  const image = await verify(mfa, challenge, 'image', 'ABCD2')
  assert.equal(image.status, 200)
  assert.equal(image.receipt, undefined, 'no receipt while a part is open')
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: challenge.id, captchaReceipt: 'b'.repeat(64) }), Date.now(), browserKey), false)
  slow.open()
  const last = await pending
  assert.equal(last.status, 200)
  assert.match(last.receipt, /^[a-f0-9]{64}$/)
  assert.ok(last.sequence > image.sequence, 'the newest state has the highest sequence')
  assert.deepEqual(last.verifiedParts.toSorted(), ['image', 'turnstile'])
  assert.equal(calls, 1)
})

test('both parts finishing together still give exactly one receipt', async () => {
  const both = gate()
  const wait = { publicConfig: {}, verify: async () => {
    await both.opened
    return true
  } }
  const mfa = engine('turnstile,hcaptcha', { cloudProviders: { turnstile: wait, hcaptcha: wait } })
  const { body: challenge } = await ask(mfa)
  const answers = [verify(mfa, challenge, 'turnstile', { token: 'one' }), verify(mfa, challenge, 'hcaptcha', { token: 'two' })]
  await new Promise(resolve => setImmediate(resolve))
  both.open()
  const results = await Promise.all(answers)
  assert.deepEqual(results.map(r => r.status), [200, 200])
  const receipts = results.filter(r => r.receipt)
  assert.equal(receipts.length, 1)
  const login = req({ captchaId: challenge.id, captchaReceipt: receipts[0].receipt })
  assert.equal(await mfa.verifyCaptcha(login, Date.now(), browserKey), true)
  assert.equal(await mfa.verifyCaptcha(login, Date.now(), browserKey), false)
})

function sleepingTianai() {
  const started = gate()
  const state = { running: false, ensured: 0, generated: 0 }
  return {
    state,
    started,
    provider: {
      running: () => state.running,
      sleeping: () => !state.running && !state.ensured,
      ensure: async () => {
        state.ensured++
        await started.opened
        state.running = true
      },
      generate: async () => {
        state.generated++
        return { id: 'fixture', data: {} }
      },
      verify: async () => true
    }
  }
}

test('opening the page wakes a sleeping Tianai service; other parts and other pages do not wait for it', async () => {
  const { state, started, provider } = sleepingTianai()
  // The default limits: one generation at a time per client.
  const mfa = engine('image,tianai', { tianaiProvider: provider }, { RATE_LIMIT_POLICY: 'balanced' })
  const { body: challenge } = await ask(mfa)
  assert.equal(state.ensured, 1, 'started when the page opened')
  const tianai = challenge.challenges.find(p => p.type === 'tianai')
  assert.deepEqual([tianai.deferred, tianai.waking], [true, true])
  const click = ask(mfa, { captchaId: challenge.id, retryPart: 'tianai' })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(state.generated, 0)
  assert.equal((await verify(mfa, challenge, 'image', 'ABCD2')).status, 200)
  assert.equal((await ask(mfa, { captchaId: challenge.id, retryPart: 'tianai' })).status, 409)
  started.open()
  const { status, body } = await click
  assert.equal(status, 200)
  assert.equal(state.generated, 1)
  const done = await verify(mfa, challenge, 'tianai', { track: [] }, body.part.id)
  assert.match(done.receipt, /^[a-f0-9]{64}$/)
})

test('a page without Tianai never starts it, and a start that fails is an outage of that part only', async () => {
  const other = sleepingTianai()
  await ask(engine('image', { tianaiProvider: other.provider }))
  assert.equal(other.state.ensured, 0)
  const mfa = engine('image,tianai', { tianaiProvider: { ...other.provider, ensure: async () => {
    throw new Error('Java does not run')
  } } })
  const { body: challenge } = await ask(mfa)
  assert.equal((await ask(mfa, { captchaId: challenge.id, retryPart: 'tianai' })).status, 503)
  assert.equal((await verify(mfa, challenge, 'image', 'ABCD2')).status, 200)
  assert.equal(await mfa.verifyCaptcha(req({ captchaId: challenge.id }), Date.now(), browserKey), false)
})

test('waiting for a shared start holds no permit; going on takes them again', async () => {
  let now = 1e6
  const limits = createProtection({ env: { RATE_LIMIT_POLICY: 'balanced' }, clock: () => now })
  const who = { ip: '192.0.2.30', session: 'c'.repeat(64), resources: ['tianai'], regenerate: true }
  const start = gate()
  const first = await limits.issue(who)
  assert.equal(first.ok, true)
  const waiting = first.wait(() => start.opened)
  const second = await limits.issue(who)
  assert.equal(second.ok, true, 'the session permit is free while waiting')
  start.open()
  await assert.rejects(waiting, error => error.answer?.status === 429, 'taken by the other request: refused, not run beside it')
  first.release()
  second.release()
  now += 2000
  const third = await limits.issue(who)
  await third.wait(async () => {})
  assert.equal((await limits.issue(who)).reason, 'concurrency', 'held again after the wait')
  third.release()
  const fourth = await limits.issue(who)
  assert.equal(fourth.ok, true)
  fourth.release()
})

test('an unreachable vendor is an outage, not a wrong answer, and authorizes nothing', async () => {
  const token = { token: 'fixture' }
  const down = { publicConfig: {}, verify: async (_proof, _ip, _id, report) => {
    report?.(UNAVAILABLE)
    return false
  } }
  const combined = engine('image,hcaptcha', { cloudProviders: { hcaptcha: down } })
  const { body: challenge } = await ask(combined)
  const refused = await verify(combined, challenge, 'hcaptcha', token)
  assert.deepEqual([refused.status, refused.error, refused.receipt], [503, 'captcha-unavailable', undefined])
  const again = await ask(combined, { captchaId: challenge.id, retryPart: 'hcaptcha' })
  assert.deepEqual([again.body.part.type, again.body.fallback], ['hcaptcha', undefined], 'the same requirement, no weaker one')
  const single = engine('hcaptcha', { cloudProviders: { hcaptcha: down } })
  const { body: only } = await ask(single)
  const answer = await single.verifyCaptchaPart(req({ captchaId: only.id, part: 'hcaptcha', proof: token }), Date.now(), browserKey)
  assert.deepEqual([answer.status, answer.error], [401, 'captcha-unavailable'])
})

test('a verification connection is opened in advance only for vendors in this challenge', async () => {
  const warmed = []
  const adapter = name => ({ publicConfig: {}, warm: () => warmed.push(name), verify: async () => true })
  const mfa = engine('image,turnstile,hcaptcha', { cloudProviders: { turnstile: adapter('turnstile'), hcaptcha: adapter('hcaptcha'), recaptcha: adapter('recaptcha') } })
  await ask(mfa)
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(warmed.toSorted(), ['hcaptcha', 'turnstile'])
  // Served by the authorized fallback: the vendor is not contacted.
  const failing = engine('turnstile,hcaptcha', {
    cloudProviders: { turnstile: adapter('turnstile-down'), hcaptcha: adapter('hcaptcha-up') },
    health: { failoverActive: provider => provider === 'turnstile', fallbackRenderer: () => 'native', state: () => 'HEALTHY', signal() {} },
    fallbackRenderers: { native: async () => ({ answer: 'ABCD2', publicData: { image: 'fixture' } }) }
  })
  await ask(failing)
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(warmed.slice(2), ['hcaptcha-up'])
})
