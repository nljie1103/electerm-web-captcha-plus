// Health monitoring and per-slot failover: every required CAPTCHA stays
// required, and nothing a client does (wrong answers, refreshes, forged
// fields, floods) can make the server serve a fallback challenge.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHealthMonitor, healthPolicy } from '../captcha/health.js'
import { healthProviders, rendererSelfTest } from '../captcha/health-probes.js'
import { generateCharacterCaptchaJs } from '../captcha/character-js.js'
import { ProviderUnavailable } from '../captcha/errors.js'
import { createLoginMfa } from '../login/engine.js'
import { functionalLimits } from './limits-env.js'
import { createProtection } from '../limits/engine.js'

const browser = 'b'.repeat(64)
const req = (body = {}, ip = '127.0.0.1', origin = 'http://localhost') => ({ body, socket: { remoteAddress: ip }, headers: { origin } })
async function call(mfa, body, key = browser, ip) {
  let out
  let status = 200
  const res = {
    json(v) {
      out = v
      return res
    },
    sendStatus(s) {
      status = s
      return res
    },
    set() { return res },
    status(s) {
      status = s
      return res
    }
  }
  await mfa.challenge(req(body, ip), res, key)
  return { status, out }
}
const verify = (mfa, body, key = browser, now = Date.now(), ip) => mfa.verifyCaptchaPart(req({ action: 'verify', ...body }, ip), now, key)

// Deterministic fallback renderers with known answers (each call distinct).
function renderers() {
  let n = 0
  const make = prefix => async () => {
    n++
    const answer = prefix + 'AC'.padStart(2) + String(n % 7 + 2) + 'K'
    return { answer: answer.slice(0, 5), publicData: { type: 'image', image: 'data:image/png;base64,' + prefix } }
  }
  return { native: make('NA'), js: make('JS') }
}

function setup({ types = 'tianai,turnstile,recaptcha,image', failover = true, env: extra = {}, probes = {}, tianaiProvider } = {}) {
  let clock = 1_000_000
  const env = { ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: types, CAPTCHA_FAILOVER: failover ? '1' : '0', CAPTCHA_FAILURE_THRESHOLD: '3', CAPTCHA_RECOVERY_THRESHOLD: '3', TURNSTILE_HOSTNAME: 'localhost', RECAPTCHA_HOSTNAME: 'localhost', ...extra }
  const results = { 'tianai': { result: 'ok' }, 'turnstile': { result: 'ok' }, 'recaptcha': { result: 'ok' }, 'image': { result: 'ok' }, 'renderer:native': { result: 'ok' }, 'renderer:js': { result: 'ok' }, ...probes }
  const audits = []
  const providers = () => healthProviders(env, { failover: healthPolicy(env).failover, tianai: { probe: async () => results.tianai } }).map(p => ({ ...p, probe: p.probe && (async () => results[p.id] || { result: 'ok' }) }))
  const health = createHealthMonitor({ providers, policy: () => healthPolicy(env), now: () => clock, audit: e => audits.push(e) })
  const signals = []
  const signal = health.signal
  health.signal = (id) => {
    signals.push(id)
    return signal(id)
  }
  const fallbackRenderers = renderers()
  const tianai = tianaiProvider || {
    generate: async type => ({ id: 'T_' + Math.random().toString(36).slice(2), data: { type, backgroundImage: 'data:image/png;base64,AA' } }),
    verify: async (id, proof) => proof?.ok === true
  }
  const cloud = (name, good) => ({ publicConfig: { provider: name, sitekey: 'site' }, verify: async proof => proof?.token === good })
  const mfa = createLoginMfa(env, {
    tianaiProvider: tianai,
    cloudProviders: { turnstile: cloud('turnstile', 'turnstile-good'), recaptcha: cloud('recaptcha', 'recaptcha-good') },
    characterFactory: async () => ({ answer: 'HKMNP', publicData: { type: 'image', image: 'data:image/png;base64,NATIVE' } }),
    health,
    fallbackRenderers
  })
  const advance = (ms) => {
    clock += ms
  }
  // Run probes until each provider's state has settled for the scenario.
  // The monitor looks every five seconds and asks a vendor again after one
  // minute at the earliest: four rounds of a minute and a bit.
  async function settle(rounds = 4) {
    for (let i = 0; i < rounds * 13; i++) {
      await health.tick()
      advance(5_000)
    }
  }
  return { env, mfa, health, results, settle, advance, audits, signals }
}

const keys = out => out.challenges.map(p => p.answerKey || p.type)

test('all providers healthy: the configured challenges, nothing replaced', async () => {
  const { mfa, settle } = setup()
  await settle()
  const { out } = await call(mfa, { browser: true })
  assert.deepEqual(out.challenges.map(p => p.type), ['tianai', 'turnstile', 'recaptcha', 'image'])
  assert.equal(out.fallback, undefined)
  assert.ok(out.challenges.every(p => !p.fallback))
})

test('one confirmed outage: only that slot is replaced, every slot stays required', async () => {
  const { mfa, settle, health } = setup({ probes: { tianai: { result: 'unavailable', code: 'exited' } } })
  await settle()
  assert.equal(health.state('tianai'), 'UNAVAILABLE')
  assert.equal(health.failoverActive('tianai'), true)
  const { out } = await call(mfa, { browser: true })
  assert.equal(out.fallback, true)
  assert.deepEqual(keys(out), ['tianai', 'turnstile', 'recaptcha', 'image'])
  const [replacement, turnstile, recaptcha, image] = out.challenges
  assert.deepEqual([replacement.type, replacement.fallback, replacement.original], ['image', true, 'tianai'])
  assert.equal(turnstile.type, 'turnstile')
  assert.equal(recaptcha.type, 'recaptcha')
  assert.equal(image.type, 'image')
  assert.equal(image.fallback, undefined)
  // No answer of any kind reaches the browser.
  assert.equal(JSON.stringify(out).includes('"answer"'), false)
})

test('a fallback proof satisfies only its own slot, once', async () => {
  const { mfa, settle } = setup({ types: 'tianai,image', probes: { tianai: { result: 'unavailable' } } })
  await settle()
  const { out } = await call(mfa, { browser: true })
  const [fallback, image] = out.challenges
  const now = Date.now()
  // The configured image slot's answer does not open the fallback slot.
  assert.equal((await verify(mfa, { captchaId: out.id, part: 'tianai', partId: fallback.id, proof: 'HKMNP' }, browser, now)).status, 422)
  // A wrong slot name or a forged provider field changes nothing.
  assert.equal((await verify(mfa, { captchaId: out.id, part: 'image', partId: fallback.id, proof: 'HKMNP' }, browser, now)).status, 409)
  const ok = await verify(mfa, { captchaId: out.id, part: 'image', partId: image.id, proof: 'hkmnp', provider: 'image', effective: { tianai: 'none' } }, browser, now)
  assert.equal(ok.status, 200)
  assert.equal(ok.receipt, undefined)
  // Replay of a verified slot.
  assert.equal((await verify(mfa, { captchaId: out.id, part: 'image', partId: image.id, proof: 'HKMNP' }, browser, now)).status, 409)
})

test('two outages: two independent replacements with their own answers', async () => {
  const { mfa, settle } = setup({ types: 'tianai,turnstile,recaptcha', probes: { tianai: { result: 'unavailable' }, turnstile: { result: 'unavailable' } } })
  await settle()
  const { out } = await call(mfa, { browser: true })
  const replaced = out.challenges.filter(p => p.fallback)
  assert.deepEqual(replaced.map(p => p.original), ['tianai', 'turnstile'])
  assert.notEqual(replaced[0].id, replaced[1].id)
  assert.equal(out.challenges[2].type, 'recaptcha')
})

test('all Tianai subtypes keep their own slots when the service is down', async () => {
  const { mfa, settle } = setup({ types: 'tianai', env: { TIANAI_TYPE: 'SLIDER,ROTATE,CONCAT', TIANAI_MODE: 'all' }, probes: { tianai: { result: 'unavailable' } } })
  await settle()
  const { out } = await call(mfa, { browser: true })
  assert.deepEqual(keys(out), ['tianai:SLIDER', 'tianai:ROTATE', 'tianai:CONCAT'])
  assert.ok(out.challenges.every(p => p.fallback && p.type === 'image'))
  assert.equal(new Set(out.challenges.map(p => p.id)).size, 3)
})

test('a single configured provider is replaced by one fallback slot under its own name', async () => {
  const { mfa, settle } = setup({ types: 'turnstile', probes: { turnstile: { result: 'unavailable' } } })
  await settle()
  const { out } = await call(mfa, { browser: true })
  // One part, as for several (v0.15.0): it expires and is repeated alone.
  assert.equal(out.challenges.length, 1)
  const [slot] = out.challenges
  assert.deepEqual([slot.type, slot.fallback, slot.original, slot.answerKey, out.fallback], ['image', true, 'turnstile', 'turnstile', true])
  const now = Date.now()
  // The slot name stays the configured provider's; another name is refused.
  assert.equal((await verify(mfa, { captchaId: out.id, part: 'image', partId: slot.id, proof: 'NAAC3' }, browser, now)).status, 409)
  const ok = await verify(mfa, { captchaId: out.id, part: 'turnstile', partId: slot.id, proof: 'naac3' }, browser, now)
  assert.equal(ok.status, 200)
  assert.equal(typeof ok.receipt, 'string')
  // A token for the original widget cannot answer the replaced slot, and a
  // slot that failed once takes no further answer, not even the right one.
  const second = await call(mfa, { browser: true })
  assert.equal(second.out.fallback, true)
  const partId = second.out.challenges[0].id
  assert.equal((await verify(mfa, { captchaId: second.out.id, part: 'turnstile', partId, proof: { token: 'turnstile-good' } }, browser, now)).status, 422)
  assert.equal((await verify(mfa, { captchaId: second.out.id, part: 'turnstile', partId, proof: 'NAAC4' }, browser, now)).status, 422)
})

test('failover off, unknown, sleeping, starting, degraded, rate limited or misconfigured: no replacement', async () => {
  const cases = [
    { failover: false, probes: { tianai: { result: 'unavailable' } } },
    { probes: { tianai: { result: 'sleeping' } } },
    { probes: { tianai: { result: 'starting' } } },
    { probes: { tianai: { result: 'rate-limited' } } },
    { probes: { tianai: { result: 'config', code: 'token' } } },
    { probes: { tianai: { result: 'inconclusive' } } },
    { probes: { tianai: { result: 'nonsense' } } }
  ]
  for (const options of cases) {
    const { mfa, settle, health } = setup({ types: 'tianai,image', ...options })
    await settle()
    assert.equal(health.failoverActive('tianai'), false, JSON.stringify(options))
    const { out } = await call(mfa, { browser: true })
    assert.equal(out.challenges[0].type, 'tianai', JSON.stringify(options))
  }
  // Before the threshold of consecutive failures the outage is not confirmed.
  const { mfa, health, results } = setup({ types: 'tianai,image', probes: { tianai: { result: 'unavailable' } } })
  await health.tick()
  assert.equal(health.state('tianai'), 'DEGRADED')
  const { out } = await call(mfa, { browser: true })
  assert.equal(out.challenges[0].type, 'tianai')
  results.tianai = { result: 'ok' }
})

test('commercial providers are not probed or failed over unless failover is authorized; Tencent and GeeTest by a choice of their own', async () => {
  const off = setup({ types: 'turnstile,recaptcha', failover: false, probes: { turnstile: { result: 'unavailable' } } })
  await off.settle()
  assert.equal(off.health.snapshot().turnstile.code, 'not-probed')
  assert.equal(off.health.failoverActive('turnstile'), false)
  let clock = 0
  const env = { CAPTCHA_TYPE: 'tencent,geetest', CAPTCHA_FAILOVER: '1' }
  let asked = 0
  const request = async () => {
    asked++
    throw new Error('offline')
  }
  const health = createHealthMonitor({ providers: () => healthProviders(env, { failover: true, request }), policy: () => healthPolicy(env), now: () => clock })
  for (let i = 0; i < 5; i++) {
    await health.tick()
    clock += 60_000
  }
  for (const id of ['tencent', 'geetest']) {
    assert.equal(health.state(id), 'UNKNOWN')
    assert.equal(health.snapshot()[id].code, 'not-probed')
    assert.equal(health.failoverActive(id), false)
  }
  // An installation that had chosen the fallback before asks them nothing.
  assert.equal(asked, 0)
})

test('verification failures, refreshes and forged fields never affect health or the provider served', async () => {
  const { mfa, settle, health, signals } = setup({ types: 'tianai,image,turnstile' })
  await settle()
  for (let i = 0; i < 40; i++) {
    const { out } = await call(mfa, { browser: true, refresh: true, fallback: true, provider: 'image', effective: { tianai: 'image' }, health: 'UNAVAILABLE' }, 'c'.repeat(63) + (i % 10))
    if (!out) continue
    assert.equal(out.challenges[0].type, 'tianai')
    const image = out.challenges[1]
    assert.equal((await verify(mfa, { captchaId: out.id, part: 'image', partId: image.id, proof: 'WRONG' }, 'c'.repeat(63) + (i % 10))).status, 422)
    assert.equal((await verify(mfa, { captchaId: out.id, part: 'turnstile', partId: out.challenges[2].id, proof: { token: 'bad' } }, 'c'.repeat(63) + (i % 10))).status, 422)
  }
  assert.deepEqual(signals, [])
  assert.equal(health.state('tianai'), 'HEALTHY')
  assert.equal(health.state('turnstile'), 'HEALTHY')
  assert.equal(health.failoverActive('tianai'), false)
})

test('a provider error during a login is fail-closed and only asks for an earlier probe', async () => {
  const down = {
    generate: async () => { throw new ProviderUnavailable('tianai', 'network') },
    verify: async () => { throw new ProviderUnavailable('tianai', 'network') }
  }
  const { mfa, settle, health, signals } = setup({ types: 'tianai,image', tianaiProvider: down })
  await settle()
  const { out } = await call(mfa, { browser: true })
  const retry = await call(mfa, { captchaId: out.id, retryPart: 'tianai' })
  assert.equal(retry.status, 503)
  assert.deepEqual(signals, ['tianai'])
  // The signal changes no state: the probe still reports healthy.
  assert.equal(health.state('tianai'), 'HEALTHY')
  assert.equal(health.failoverActive('tianai'), false)
})

test('an outage seen while verifying is reported as unavailable, not as a wrong answer', async () => {
  let up = true
  const tianai = {
    generate: async type => ({ id: 'T_fixture', data: { type, backgroundImage: 'data:image/png;base64,AA' } }),
    verify: async () => {
      if (!up) throw new ProviderUnavailable('tianai', 'state-lost')
      return false
    }
  }
  const { mfa, settle } = setup({ types: 'tianai,image', tianaiProvider: tianai })
  await settle()
  const { out } = await call(mfa, { browser: true })
  const part = (await call(mfa, { captchaId: out.id, retryPart: 'tianai' })).out.part
  up = false
  const result = await verify(mfa, { captchaId: out.id, part: 'tianai', partId: part.id, proof: { left: 1 } })
  assert.deepEqual(result, { status: 503, error: 'captcha-unavailable' })
})

test('a retried slot is served by the fallback only while the outage is confirmed', async () => {
  const { mfa, health, results, settle, advance } = setup({ types: 'tianai,image', probes: { tianai: { result: 'unavailable' } } })
  await settle()
  const { out } = await call(mfa, { browser: true })
  assert.equal(out.challenges[0].fallback, true)
  // Recovery: the original provider returns for new challenges only after
  // the recovery threshold of consecutive healthy probes.
  results.tianai = { result: 'ok' }
  advance(60_000)
  await health.tick()
  assert.equal(health.state('tianai'), 'RECOVERING')
  // Hysteresis: one healthy probe does not end the failover.
  assert.equal(health.failoverActive('tianai'), true)
  await settle(3)
  assert.equal(health.failoverActive('tianai'), false)
  assert.equal(health.state('tianai'), 'HEALTHY')
  // The issued fallback challenge stays as issued, within its own deadline.
  const now = Date.now()
  assert.equal((await verify(mfa, { captchaId: out.id, part: 'tianai', partId: out.challenges[0].id, proof: 'WRONG' }, browser, now)).status, 422)
  const retried = await call(mfa, { captchaId: out.id, retryPart: 'tianai' })
  assert.equal(retried.out.part.type, 'tianai')
  assert.equal(retried.out.part.fallback, undefined)
})

test('fallback renderer order: native, then pure JavaScript, else fail closed', async () => {
  const native = setup({ types: 'tianai', probes: { tianai: { result: 'unavailable' } } })
  await native.settle()
  assert.equal((await call(native.mfa, { browser: true })).out.challenges?.[0]?.image || (await call(native.mfa, { browser: true, refresh: true })).out.image, 'data:image/png;base64,NA')
  const js = setup({ types: 'tianai', probes: { 'tianai': { result: 'unavailable' }, 'renderer:native': { result: 'unavailable', code: 'renderer-failed' } } })
  await js.settle()
  const second = (await call(js.mfa, { browser: true })).out
  assert.equal((second.challenges?.[0] || second).image, 'data:image/png;base64,JS')
  assert.ok(js.audits.includes('captcha-fallback-js-active'))
  const none = setup({ types: 'tianai', probes: { 'tianai': { result: 'unavailable' }, 'renderer:native': { result: 'unavailable' }, 'renderer:js': { result: 'unavailable' } } })
  await none.settle()
  assert.equal((await call(none.mfa, { browser: true })).status, 503)
  assert.ok(none.audits.includes('captcha-fallback-failed'))
})

test('local overload makes probe failures inconclusive', async () => {
  const providers = () => [{ id: 'tianai', probe: async () => ({ result: 'unavailable', code: 'timeout' }) }]
  let clock = 0
  const health = createHealthMonitor({ providers, policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, overloaded: () => true })
  for (let i = 0; i < 6; i++) {
    await health.tick()
    clock += 60_000
  }
  assert.notEqual(health.state('tianai'), 'UNAVAILABLE')
  assert.equal(health.snapshot().tianai.code, 'local-overload')
  const pressured = createHealthMonitor({ providers, policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, pressure: () => true })
  for (let i = 0; i < 6; i++) {
    await pressured.tick()
    clock += 60_000
  }
  assert.equal(pressured.failoverActive('tianai'), false)
})

test('D52 rate limiting never confirms an outage: refused probes are skipped, saturation is inconclusive', async () => {
  let probes = 0
  const probe = async () => {
    probes++
    return { result: 'unavailable', code: 'timeout' }
  }
  const providers = () => [{ id: 'tianai', probe }]
  let clock = 0
  // A health budget that is refused (its own budget or the event loop):
  // the probe does not run, so nothing counts toward an outage.
  const refused = createHealthMonitor({ providers, policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, admit: () => null })
  for (let i = 0; i < 6; i++) {
    await refused.tick()
    clock += 60_000
  }
  assert.equal(probes, 0)
  assert.equal(refused.failoverActive('tianai'), false)
  // Saturated issuance in the engine makes probe failures inconclusive.
  let t = 0
  const protection = createProtection({ env: { RL_GLOBAL_ISSUE_PER_SECOND: '1', RL_GLOBAL_ISSUE_PER_MINUTE: '1' }, clock: () => t })
  ;(await protection.issue({ ip: '203.0.113.1' })).release()
  assert.equal((await protection.issue({ ip: '203.0.113.2' })).ok, false)
  const saturated = createHealthMonitor({ providers, policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, pressure: () => protection.pressure(), admit: () => protection.health() })
  for (let i = 0; i < 6; i++) {
    await saturated.tick()
    clock += 60_000
    t += 5_000
  }
  assert.ok(probes > 0)
  assert.equal(saturated.failoverActive('tianai'), false)
  assert.notEqual(saturated.state('tianai'), 'UNAVAILABLE')
})

test('bounded recovery before an outage is confirmed; attempts reset after the cooldown', async () => {
  let clock = 0
  let recoveries = 0
  let healthy = false
  const providers = () => [{ id: 'tianai', probe: async () => healthy ? { result: 'ok' } : { result: 'unavailable', code: 'exited' }, recover: async () => {
    recoveries++
  } }]
  const env = { CAPTCHA_FAILOVER: '1', CAPTCHA_RECOVERY_ATTEMPTS: '2', CAPTCHA_RECOVERY_COOLDOWN_SECONDS: '600' }
  const audits = []
  const health = createHealthMonitor({ providers, policy: () => healthPolicy(env), now: () => clock, audit: e => audits.push(e) })
  for (let i = 0; i < 12; i++) {
    await health.tick()
    clock += 20_000
  }
  assert.equal(recoveries, 2)
  assert.equal(health.state('tianai'), 'UNAVAILABLE')
  assert.ok(audits.includes('captcha-recovery-attempt'))
  assert.ok(audits.includes('captcha-provider-unavailable'))
  clock += 600_000
  await health.tick()
  assert.equal(recoveries, 3)
  healthy = true
  for (let i = 0; i < 4; i++) {
    clock += 60_000
    await health.tick()
  }
  assert.equal(health.state('tianai'), 'HEALTHY')
  assert.ok(audits.includes('captcha-provider-restored'))
  // A monitor that is turned off reports nothing as confirmed.
  env.CAPTCHA_HEALTH_MONITOR = '0'
  await health.tick()
  assert.equal(health.failoverActive('tianai'), false)
})

test('the services of this machine keep their evidence for three intervals', async () => {
  const { health, results, advance } = setup({ types: 'tianai,image', env: { CAPTCHA_HEALTH_INTERVAL_SECONDS: '3600' } })
  results.tianai = { result: 'unavailable', code: 'exited' }
  const hour = 3_600_000
  while (!health.failoverActive('tianai')) {
    await health.tick()
    advance(5000)
  }
  const last = health.snapshot().tianai.lastFailure
  results.tianai = { result: 'inconclusive' }
  let passed = 5000
  for (; passed < 3 * hour - 5000; passed += 5000) {
    await health.tick()
    assert.equal(health.failoverActive('tianai'), true)
    advance(5000)
  }
  assert.equal(health.snapshot().tianai.lastFailure, last)
  advance(15_000)
  assert.equal(health.failoverActive('tianai'), false)
})

test('signals are rate limited and never change a state', async () => {
  let clock = 0
  let probes = 0
  const health = createHealthMonitor({ providers: () => [{ id: 'tianai', probe: async () => {
    probes++
    return { result: 'ok' }
  } }], policy: () => healthPolicy({}), now: () => clock })
  await health.tick()
  for (let i = 0; i < 100; i++) health.signal('tianai')
  clock += 10_000
  await health.tick()
  await health.tick()
  assert.equal(probes, 2)
  assert.equal(health.state('tianai'), 'HEALTHY')
})

test('renderer self-tests use the real renderers', async () => {
  assert.deepEqual(await rendererSelfTest(generateCharacterCaptchaJs), { result: 'ok' })
  assert.deepEqual(await rendererSelfTest(async () => {
    throw new Error('canvas')
  }), { result: 'unavailable', code: 'renderer-failed' })
  assert.deepEqual(await rendererSelfTest(async () => ({ answer: 'AAAAA', publicData: { image: 'data:image/png;base64,AAAA' } })), { result: 'unavailable', code: 'renderer-invalid' })
})
