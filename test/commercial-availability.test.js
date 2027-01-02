// All five commercial CAPTCHAs through every kind of answer, with their real
// adapters and the real monitor, on a fake clock. What is issued, what is
// accepted, what the visitor is told and what the audit log says.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { createHealthMonitor, evidenceMs, healthPolicy, probeBudget } from '../captcha/health.js'
import { healthProviders } from '../captcha/health-probes.js'
import { createTencent } from '../captcha/cloud.js'
import { advices, diagnose, factStates } from '../captcha/diagnosis.js'
import { createOutcomeLog, outcomes } from '../captcha/outcomes.js'
import { adviceTexts, factNames, factTexts, outcomeTexts } from '../settings/captcha-diagnosis.js'
import { createLoginMfa } from '../login/engine.js'
import { functionalLimits } from './limits-env.js'

const five = ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha']
const hostname = 'login.example'
const origin = 'https://' + hostname
const browser = 'b'.repeat(64)
const settings = {
  ...functionalLimits,
  ENABLE_AUTH: '1',
  PUBLIC_ORIGIN: origin,
  TENCENT_APP_ID: '123456789',
  TENCENT_APP_SECRET: 'app-secret',
  TENCENT_SECRET_ID: 'secret-id',
  TENCENT_SECRET_KEY: 'secret-key',
  GEETEST_ID: 'fixtureid',
  GEETEST_KEY: 'fixture-geetest-key',
  TURNSTILE_SITE_KEY: 'fixture-site-key',
  TURNSTILE_SECRET_KEY: 'fixture-turnstile-secret',
  TURNSTILE_HOSTNAME: hostname,
  HCAPTCHA_SITE_KEY: '30000000-aaaa-bbbb-cccc-000000000003',
  HCAPTCHA_SECRET_KEY: 'fixture-hcaptcha-secret-key',
  RECAPTCHA_PROJECT_ID: 'fixture-project',
  RECAPTCHA_SITE_KEY: 'fixture-recaptcha-site-key-01',
  RECAPTCHA_API_KEY: 'fixture-recaptcha-api-key-001',
  RECAPTCHA_HOSTNAME: hostname
}
const proofs = {
  tencent: () => ({ ticket: 't03' + Math.random(), randstr: '@abc' }),
  geetest: () => ({ lot_number: 'lot' + Math.random(), captcha_output: 'out', pass_token: 'pass', gen_time: '1700000000' }),
  turnstile: () => ({ token: 'token' + Math.random() }),
  hcaptcha: () => ({ token: 'token' + Math.random() }),
  recaptcha: () => ({ token: 'token' + Math.random() })
}
const providerOf = { 'captcha.tencentcloudapi.com': 'tencent', 'captcha.intl.tencentcloudapi.com': 'tencent', 'gcaptcha4.geetest.com': 'geetest', 'challenges.cloudflare.com': 'turnstile', 'api.hcaptcha.com': 'hcaptcha', 'recaptchaenterprise.googleapis.com': 'recaptcha' }

// Each vendor as documented. mode: what it does now.
const offline = name => Object.assign(new Error(name), { name })
const http = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => {
  if (body === undefined) throw new SyntaxError('Unexpected token <')
  return body
} })
const common = {
  timeout: () => { throw offline('TimeoutError') },
  network: () => { throw offline('Error') },
  503: () => http(503),
  429: () => http(429),
  malformed: () => http(200)
}
const siteverify = (good, config) => ({
  ok: ({ probe, cdata }) => http(200, probe ? { 'success': false, 'error-codes': ['invalid-input-response'] } : good(cdata)),
  refuse: () => http(200, { 'success': false, 'error-codes': ['invalid-input-response'] }),
  config: () => http(200, { 'success': false, 'error-codes': [config] })
})
const answers = {
  turnstile: siteverify(cdata => ({ success: true, hostname, action: 'login', cdata }), 'invalid-input-secret'),
  hcaptcha: siteverify(() => ({ success: true }), 'sitekey-secret-mismatch'),
  recaptcha: {
    ok: ({ probe }) => http(200, probe ? { tokenProperties: { valid: false } } : { tokenProperties: { valid: true, hostname, action: 'LOGIN' }, riskAnalysis: { score: 0.9 } }),
    refuse: ({ probe }) => http(200, probe ? { tokenProperties: { valid: false } } : { tokenProperties: { valid: true, hostname, action: 'LOGIN' }, riskAnalysis: { score: 0.1 } }),
    config: () => http(403, {})
  },
  geetest: {
    ok: ({ probe }) => http(200, probe ? { status: 'error', code: '-50002', msg: 'illegal captcha_id' } : { status: 'success', result: 'success', reason: '', captcha_args: {} }),
    refuse: ({ probe }) => http(200, probe ? { status: 'error', code: '-50002' } : { status: 'success', result: 'fail', reason: 'pass_token error', captcha_args: {} }),
    config: ({ probe }) => http(200, probe ? { status: 'error', code: '-50002' } : { status: 'error', code: '-50103', msg: 'sign_token error' }),
    bypass: ({ probe }) => http(200, probe ? { status: 'error', code: '-50002' } : { status: 'success', result: 'success', reason: 'bypass status', captcha_args: {} })
  },
  tencent: {
    ok: ({ probe }) => probe ? http(400, { Response: { Error: { Code: 'MissingParameter' }, RequestId: 'x' } }) : { CaptchaCode: 1, EvilLevel: 0 },
    refuse: ({ probe }) => probe ? answers.tencent.ok({ probe }) : { CaptchaCode: 21 },
    config: ({ probe }) => {
      if (probe) return answers.tencent.ok({ probe })
      throw Object.assign(new Error('x'), { requestId: 'x', code: 'UnauthorizedOperation.ErrAuth' })
    }
  }
}

async function site({ types = five, mode = {}, env: extra = {}, renderers } = {}) {
  let clock = 1e9
  const env = { ...settings, CAPTCHA_TYPE: types.join(','), ...extra }
  const asked = Object.fromEntries(five.map(name => [name, []]))
  const answer = (provider, call) => (answers[provider][mode[provider] || 'ok'] || common[mode[provider]])(call)
  const request = async (url, { body, headers } = {}) => {
    const provider = providerOf[new URL(url).hostname]
    const text = String(body ?? '')
    const probe = provider === 'tencent' || text === '' || text.includes('health-probe-invalid')
    if (probe) asked[provider].push(clock)
    if (probe && ['tencent', 'geetest'].includes(provider)) assert.equal(/secret|fixture/.test(url + text + JSON.stringify(headers)), false, 'no key, ID or proof in a reachability check')
    return answer(provider, { probe, cdata: site.cdata })
  }
  const client = { DescribeCaptchaResult: async () => {
    const result = answer('tencent', { probe: false })
    if (result.status) throw offline('HTTP ' + result.status)
    return result
  } }
  const audits = []
  const policy = () => healthPolicy(env)
  const health = createHealthMonitor({ policy, now: () => clock, overloaded: () => !!mode.overload, audit: (event, { provider }) => audits.push(event + ':' + provider), providers: () => healthProviders(env, { failover: policy().failover, request, ...(renderers && { renderers }) }) })
  const outcomeLog = createOutcomeLog(() => clock)
  const mfa = createLoginMfa(env, { health, outcomeLog, vendorRequest: request, cloudProviders: types.includes('tencent') ? { tencent: await createTencent(env, client, request) } : {}, fallbackRenderers: { native: async () => ({ answer: 'ACDEF', publicData: { image: 'data:image/png;base64,AA' } }), js: async () => ({ answer: 'HKMNP', publicData: { image: 'data:image/png;base64,AA' } }) } })
  const run = async (minutes) => {
    for (let i = 0; i < minutes * 12; i++) {
      await health.tick()
      clock += 5000
    }
  }
  const res = () => {
    const out = { status: 200 }
    return Object.assign(out, { res: {
      set: () => out.res,
      json: (body) => {
        out.body = body
        return out.res
      },
      status: (status) => {
        out.status = status
        return out.res
      },
      sendStatus: (status) => {
        out.status = status
        return out.res
      }
    } })
  }
  const req = body => ({ body, socket: { remoteAddress: '127.0.0.1' }, headers: { origin } })
  const page = async (from = origin) => {
    const out = res()
    await mfa.challenge({ ...req({ browser: true, refresh: true }), headers: { origin: from } }, out.res, browser)
    return out
  }
  const part = (body, provider) => body.challenges.find(c => (c.answerKey || c.type) === provider)
  const solve = async (body, provider, proof = proofs[provider]()) => {
    const shown = part(body, provider)
    site.cdata = shown.cdata
    return mfa.verifyCaptchaPart(req({ captchaId: body.id, part: provider, partId: shown.id, proof }), Date.now(), browser)
  }
  const issued = body => Object.fromEntries(types.map(name => [name, part(body, name).fallback ? 'fallback' : 'original']))
  return { env, mode, health, mfa, outcomeLog, audits, asked, run, page, part, solve, issued, signal: id => health.signal(id), now: () => clock, pass: (ms) => {
    clock += ms
  } }
}
const monitorOnly = { CAPTCHA_FAILOVER: '0' }
const earlier = { CAPTCHA_FAILOVER: '1' }
const all = { CAPTCHA_FAILOVER: '1', CAPTCHA_FAILOVER_REACHABILITY: '1' }
const off = { CAPTCHA_HEALTH_MONITOR: '0', ...all }
test.beforeEach(t => ['warn', 'error'].forEach(name => t.mock.method(console, name, () => {})))

// What the visitor is told when this mode answers his verification: [status, code].
const told = {
  ok: () => [200, undefined],
  refuse: p => [422, { turnstile: 'turnstile-rejected', recaptcha: 'recaptcha-risk-score-rejected' }[p]],
  config: p => [422, { turnstile: 'turnstile-config', recaptcha: 'recaptcha-configuration' }[p] || 'captcha-config'],
  timeout: p => p === 'turnstile' ? [422, 'turnstile-service-unavailable'] : p === 'recaptcha' ? [422, 'recaptcha-service-unavailable'] : [503, 'captcha-unavailable'],
  network: p => told.timeout(p),
  503: p => told.timeout(p),
  429: p => p === 'recaptcha' ? [422, 'recaptcha-rate-limited'] : p === 'tencent' ? [503, 'captcha-unavailable'] : [503, 'captcha-rate-limited'],
  malformed: p => p === 'turnstile' ? [422, 'turnstile-service-unavailable'] : told.timeout(p),
  bypass: () => [503, 'captcha-bypassed']
}
const outages = ['timeout', 'network', '503']

test('the matrix: which answer replaces which CAPTCHA, under each choice', async () => {
  const rows = []
  for (const provider of five) {
    for (const kind of ['ok', 'refuse', 'config', 'timeout', 'network', '503', '429', 'malformed', ...(provider === 'geetest' ? ['bypass'] : [])]) {
      const row = { provider, kind }
      for (const [name, env] of Object.entries({ off, monitorOnly, earlier, all })) {
        const s = await site({ types: [provider, 'image'], env })
        // Healthy first, then the failure.
        await s.run(6)
        s.mode[provider] = kind
        await s.run(15)
        const { body } = await s.page()
        row[name] = s.issued(body)[provider]
        const shouldReplace = outages.includes(kind) && (name === 'all' || (name === 'earlier' && !['tencent', 'geetest'].includes(provider)))
        assert.equal(row[name], shouldReplace ? 'fallback' : 'original', `${provider} ${kind} ${name}`)
        assert.equal(s.part(body, 'image').fallback, undefined, 'the other requirement is untouched')
        if (!shouldReplace) {
          const result = await s.solve(body, provider)
          assert.deepEqual([result.status, result.error], told[kind](provider), `${provider} ${kind}`)
          assert.equal(result.receipt, undefined)
          row.told = [result.status, result.error].filter(Boolean).join(' ')
        } else {
          // The replacement is a CAPTCHA of its own, good for this part, once.
          assert.equal((await s.solve(body, provider)).status, 422, 'a vendor proof is no answer to it')
        }
        row[name + 'State'] = s.health.snapshot()[provider]?.state
        row[name + 'Audit'] = s.audits.filter(e => e.endsWith(':' + provider))
      }
      assert.ok(['UNKNOWN'].includes(row.offState) && row.monitorOnlyState === 'UNKNOWN', 'nothing is claimed without a check')
      rows.push(row)
    }
  }
  const states = Object.fromEntries(rows.map(r => [r.provider + ' ' + r.kind, r.allState]))
  for (const provider of five) {
    const limited = ['tencent', 'geetest'].includes(provider)
    assert.equal(states[provider + ' ok'], limited ? 'REACHABLE' : 'HEALTHY')
    assert.equal(states[provider + ' config'], limited ? 'REACHABLE' : 'CONFIG_ERROR')
    assert.equal(states[provider + ' 503'], 'UNAVAILABLE')
    assert.equal(states[provider + ' 429'], 'DEGRADED')
    assert.equal(states[provider + ' malformed'], 'DEGRADED')
  }
  const down = rows.find(r => r.provider === 'tencent' && r.kind === '503')
  assert.deepEqual(down.allAudit, ['captcha-provider-unavailable:tencent', 'captcha-failover-active:tencent'])
  assert.deepEqual(down.earlierAudit, [])
  if (process.env.AVAILABILITY_MATRIX) writeFileSync(process.env.AVAILABILITY_MATRIX, JSON.stringify(rows, null, 1))
})

test('five required and all down: five independent CAPTCHAs, and all of them are needed', async () => {
  const s = await site({ env: all, mode: Object.fromEntries(five.map(p => [p, '503'])) })
  await s.run(15)
  const { body } = await s.page()
  assert.deepEqual(s.issued(body), Object.fromEntries(five.map(p => [p, 'fallback'])))
  assert.equal(new Set(body.challenges.map(c => c.id)).size, 5)
  let last
  for (const [i, provider] of five.entries()) {
    last = await s.solve(body, provider, 'acdef')
    assert.equal(last.status, 200)
    assert.equal(!!last.receipt, i === 4, 'the last one completes them')
  }
  assert.equal((await s.solve(body, 'geetest', 'acdef')).status, 409, 'each answer counts once')
})

test('one of five is down: the other four keep their vendor and what is verified stays', async () => {
  const s = await site({ env: all })
  await s.run(6)
  const { body } = await s.page()
  for (const provider of ['tencent', 'turnstile']) assert.equal((await s.solve(body, provider)).status, 200)
  s.mode.geetest = '503'
  const failed = await s.solve(body, 'geetest')
  assert.deepEqual([failed.status, failed.error], [503, 'captcha-unavailable'], 'the challenge in the page is not replaced under the visitor')
  await s.run(5)
  // His next try of this part gets the replacement; two parts are still done.
  const out = { }
  const res = { set: () => res, json: (v) => {
    out.body = v
    return res
  }, status: () => res, sendStatus: () => res }
  await s.mfa.challenge({ body: { captchaId: body.id, retryPart: 'geetest' }, socket: { remoteAddress: '127.0.0.1' }, headers: { origin } }, res, browser)
  assert.equal(out.body.part.fallback, true)
  assert.deepEqual(out.body.verifiedParts, ['tencent', 'turnstile'])
  const { body: fresh } = await s.page()
  assert.deepEqual(s.issued(fresh), { tencent: 'original', geetest: 'fallback', turnstile: 'original', hcaptcha: 'original', recaptcha: 'original' })
})

test('no usable renderer, and a hostname nobody listed: no replacement', async () => {
  const broken = async () => {
    throw new Error('no renderer')
  }
  const s = await site({ types: ['tencent'], env: all, mode: { tencent: 'timeout' }, renderers: { native: broken, js: broken } })
  await s.run(15)
  assert.equal(s.health.failoverActive('tencent'), true)
  assert.equal((await s.page()).status, 503)
  assert.ok(s.audits.includes('captcha-fallback-failed:tencent'))

  const unlisted = await site({ types: ['tencent'], env: all, mode: { tencent: 'timeout' } })
  await unlisted.run(15)
  assert.equal((await unlisted.page('https://other.example')).status, 403)
  const unknown = await site({ types: ['tencent'], env: { ...all, PUBLIC_ORIGIN: '' }, mode: { tencent: 'timeout' } })
  await unknown.run(15)
  assert.equal(unknown.issued((await unknown.page()).body).tencent, 'original', 'nothing says which hostname is right')
})

test('what a browser says or sends never counts as an outage', async () => {
  const s = await site({ env: all })
  await s.run(6)
  for (let i = 0; i < 12; i++) {
    const { body } = await s.page()
    // Tencent's script gave up (1002 and others), and everybody can write this.
    assert.equal((await s.solve(body, 'tencent', { ticket: 'trerror_1002_123456789_1700000000', randstr: '@x' })).status, 422)
    assert.equal((await s.solve(body, 'geetest', { lot_number: 'x', captcha_output: 'x', pass_token: 'x', gen_time: 'x' })).status, 422)
    await s.run(1)
  }
  for (const provider of five) assert.ok(['REACHABLE', 'HEALTHY'].includes(s.health.state(provider)), provider)
  assert.deepEqual(Object.values(s.issued((await s.page()).body)), Array(5).fill('original'))
  assert.equal(s.outcomeLog.report(s.env, 'tencent').counts['browser-ticket'], 12)
  assert.equal(s.outcomeLog.report(s.env, 'tencent').lastProblem, undefined)
})

const gaps = list => list.slice(1).map((at, i) => at - list[i])
// The most requests in any hour.
const densest = list => Math.max(0, ...list.map((from, i) => list.slice(i).filter(at => at < from + 3_600_000).length))

test('a vendor is asked within its budget: observing, failing, recovering, and when sign-ins press', async () => {
  for (const provider of five) {
    const { burst, observeMs } = provider === 'recaptcha' ? probeBudget.chargeable : probeBudget.standard
    const calm = await site({ types: [provider], env: { ...all, CAPTCHA_HEALTH_INTERVAL_SECONDS: '15' } })
    await calm.run(120)
    assert.ok(Math.min(...gaps(calm.asked[provider])) >= observeMs, provider + ': whatever interval is set')

    // Changing all the time, with a failed sign-in every five seconds.
    const hectic = await site({ types: [provider], env: all })
    for (let i = 0; i < 90; i++) {
      hectic.mode[provider] = ['503', 'ok', 'timeout', 'malformed'][i % 4]
      for (let k = 0; k < 12; k++) {
        hectic.signal(provider)
        await hectic.health.tick()
        hectic.pass(5000)
      }
    }
    assert.ok(Math.min(...gaps(hectic.asked[provider])) >= probeBudget.followMs, provider)
    assert.ok(densest(hectic.asked[provider]) <= burst + 3_600_000 / observeMs, provider + ': ' + densest(hectic.asked[provider]))
    // No pause after a burst in which nothing could be noticed.
    assert.ok(Math.max(...gaps(hectic.asked[provider])) <= observeMs + 5000, provider)

    // "Too many requests": longer and longer, and nobody shortens it.
    const limited = await site({ types: [provider], env: all, mode: { [provider]: '429' } })
    for (let i = 0; i < 12 * 60 * 5; i++) {
      limited.signal(provider)
      await limited.health.tick()
      limited.pass(5000)
    }
    const waits = gaps(limited.asked[provider])
    assert.ok(waits[0] >= observeMs && waits[1] >= 2 * observeMs && waits.at(-1) >= 3_600_000, provider + ' ' + waits)
  }
  assert.ok(probeBudget.chargeable.burst + 31 * 24 * 3_600_000 / probeBudget.chargeable.observeMs < 4_500)
})

test('paid checks are never made while the fallback is off, and sign-ins are still observed', async () => {
  const s = await site({ env: monitorOnly })
  await s.run(30)
  assert.deepEqual(Object.values(s.asked).flat(), [])
  const { body } = await s.page()
  s.mode.recaptcha = '503'
  for (const provider of five) await s.solve(body, provider)
  await s.run(5)
  assert.deepEqual(Object.values(s.asked).flat(), [], 'not even after a failure')
  assert.ok(s.outcomeLog.report(s.env, 'tencent').lastVerified)
  assert.equal(s.outcomeLog.report(s.env, 'recaptcha').lastProblem.outcome, 'service-error')
})

test('how long it takes to notice and to return', async () => {
  const minutes = async (s, done) => {
    for (let i = 0; i < 12 * 60; i++) {
      if (done()) return i / 12
      await s.health.tick()
      s.pass(5000)
    }
    return Infinity
  }
  for (const provider of five) {
    const s = await site({ types: [provider], env: all })
    await s.run(6)
    s.mode[provider] = '503'
    const noticed = await minutes(s, () => s.health.failoverActive(provider))
    s.mode[provider] = 'ok'
    const returned = await minutes(s, () => !s.health.failoverActive(provider))
    const most = provider === 'recaptcha' ? 12.5 : 7.5
    assert.ok(noticed <= most && returned <= most, `${provider}: ${noticed} and ${returned} minutes`)
    // A sign-in that failed for it asks at once.
    const pressed = await site({ types: [provider], env: all })
    await pressed.run(6)
    pressed.mode[provider] = '503'
    pressed.signal(provider)
    assert.ok(await minutes(pressed, () => pressed.health.failoverActive(provider)) <= 3.5, provider)
  }
})

test('only repeated conclusive answers begin or end it', async () => {
  const s = await site({ types: ['geetest'], env: all })
  const probe = async (mode) => {
    s.mode.geetest = mode
    const before = s.asked.geetest.length
    for (let i = 0; i < 900 && s.asked.geetest.length === before; i++) {
      s.signal('geetest')
      await s.health.tick()
      s.pass(5000)
    }
    return s.health.failoverActive('geetest')
  }
  const sequence = async (modes) => {
    const seen = []
    for (const mode of modes) seen.push(await probe(mode) ? 1 : 0)
    return seen.join('')
  }
  assert.equal(await sequence(['503', 'ok', '503', '503', 'ok', '503']), '000000', 'never three in a row')
  assert.equal(await sequence(['ok', '503', 'malformed', '503', '429', '503']), '000001', 'what proves nothing neither counts nor resets')
  // No flapping: one good answer, or one that says nothing, does not end it.
  assert.equal(await sequence(['ok', '503', 'ok', 'malformed', 'ok', '503', 'ok', 'ok']), '11111111')
  assert.equal(await sequence(['ok']), '0', 'the third good one in a row')
  assert.equal(await sequence(['503', '503']), '00', 'a recovered service starts from zero')
  assert.deepEqual(s.audits, ['captcha-provider-unavailable:geetest', 'captcha-provider-restored:geetest'], 'one outage is one entry')
})

test('an outage without fresh evidence ends the fallback', async () => {
  const s = await site({ types: ['tencent'], env: all, mode: { tencent: 'timeout' } })
  await s.run(15)
  assert.equal(s.health.failoverActive('tencent'), true)
  s.mode.tencent = '429'
  await s.run(25)
  assert.equal(s.health.failoverActive('tencent'), true)
  await s.run(20)
  assert.equal(s.health.failoverActive('tencent'), false)
  assert.ok(s.audits.includes('captcha-failover-suspended:tencent'))
  assert.equal(s.issued((await s.page()).body).tencent, 'original')
})

test('a failed probe authorizes a fallback for 30 minutes, whatever interval is set', async () => {
  assert.equal(evidenceMs, 30 * 60_000)
  const nothing = ['malformed', '429', 'overload']
  for (const [choice, env] of Object.entries({ all, earlier })) {
    for (const interval of ['60', '1200', '3600']) {
      for (const provider of five) {
        const name = [choice, interval, provider].join(' ')
        const s = await site({ types: [provider], env: { ...env, CAPTCHA_HEALTH_INTERVAL_SECONDS: interval }, mode: { [provider]: '503' } })
        // One more probe, asked for by sign-ins that fail.
        const probe = async () => {
          const before = s.asked[provider].length
          for (let i = 0; i < 1500 && s.asked[provider].length === before; i++) {
            s.signal(provider)
            await s.health.tick()
            if (s.asked[provider].length === before) s.pass(5000)
          }
          return s.health.failoverActive(provider)
        }
        if (choice === 'earlier' && ['tencent', 'geetest'].includes(provider)) {
          assert.equal(await probe(), false, name)
          assert.deepEqual(s.asked[provider], [], name + ': not even asked')
          assert.equal(s.issued((await s.page()).body)[provider], 'original', name)
          continue
        }
        for (const active of [false, false, true]) assert.equal(await probe(), active, name)
        const last = s.health.snapshot()[provider].lastFailure
        assert.equal(last, s.now(), name)

        // From here on only what proves nothing, as often as the budget allows.
        const asked = s.asked[provider].length
        while (s.now() + 5000 <= last + evidenceMs) {
          const kind = nothing[s.asked[provider].length % 3]
          s.mode.overload = kind === 'overload'
          s.mode[provider] = s.mode.overload ? '503' : kind
          s.signal(provider)
          await s.health.tick()
          assert.equal(s.health.failoverActive(provider), true, name)
          s.pass(5000)
        }
        assert.ok(s.asked[provider].length > asked, name + ': it was asked meanwhile')
        assert.equal(s.health.snapshot()[provider].lastFailure, last, name)
        s.pass(last + evidenceMs - s.now())
        assert.equal(s.issued((await s.page()).body)[provider], 'fallback', name + ': at 30 minutes')
        // No tick in between: a challenge is issued by what holds at that moment.
        s.pass(1)
        assert.equal(s.health.failoverActive(provider), false, name)
        assert.equal(s.health.snapshot()[provider].failover, false, name)
        assert.equal(s.issued((await s.page()).body)[provider], 'original', name + ': a moment later')
        await s.health.tick()
        assert.equal(s.health.state(provider), 'UNKNOWN', name)
        assert.equal(s.audits.filter(e => e === 'captcha-failover-suspended:' + provider).length, 1, name)

        // It is still down: as many new failures as the first time.
        Object.assign(s.mode, { overload: false, [provider]: '503' })
        for (const active of [false, false, true]) assert.equal(await probe(), active, name + ': again')
        assert.equal(s.issued((await s.page()).body)[provider], 'fallback', name)
      }
    }
  }
})

test('an answer that arrives after the time has run out, and good answers, do not extend it', async () => {
  let clock = 1e9
  const settled = []
  const provider = { id: 'turnstile', commercial: true, settings: 'x', probe: async () => ({ result: 'unavailable', code: 'timeout' }) }
  const env = { CAPTCHA_FAILOVER: '1', CAPTCHA_HEALTH_INTERVAL_SECONDS: '3600', CAPTCHA_RECOVERY_THRESHOLD: '20' }
  const health = createHealthMonitor({ policy: () => healthPolicy(env), now: () => clock, providers: () => [provider], audit: event => settled.push(event) })
  const until = async (done) => {
    for (let i = 0; i < 3000 && !done(); i++) {
      health.signal('turnstile')
      await health.tick()
      clock += 5000
    }
  }
  const down = async () => {
    await until(() => health.failoverActive('turnstile'))
    return health.snapshot().turnstile.lastFailure
  }
  for (const late of ['unavailable', 'inconclusive']) {
    const last = await down()
    let finish
    provider.probe = () => new Promise((resolve) => {
      finish = resolve
    })
    clock = last + evidenceMs - 1000
    health.signal('turnstile')
    const tick = health.tick()
    assert.equal(health.failoverActive('turnstile'), true)
    clock += 2000
    finish({ result: late, code: 'late' })
    await tick
    assert.equal(health.failoverActive('turnstile'), false, late)
    assert.notEqual(health.state('turnstile'), 'UNAVAILABLE', late)
    provider.probe = async () => ({ result: 'unavailable', code: 'timeout' })
  }
  assert.equal(settled.filter(event => event === 'captcha-failover-suspended').length, 2)
  // Twenty good answers are asked for before it counts as recovered: until then
  // the fallback stays, but not longer than after any other outage.
  const last = await down()
  provider.probe = async () => ({ result: 'ok' })
  await until(() => !health.failoverActive('turnstile'))
  assert.ok(clock > last + evidenceMs - 10_000 && clock <= last + evidenceMs + 10_000, String((clock - last) / 1000))
})

test('other settings: what was known and what is still under way no longer counts', async () => {
  const s = await site({ types: ['turnstile'], env: all, mode: { turnstile: '503' } })
  await s.run(15)
  assert.equal(s.health.failoverActive('turnstile'), true)
  s.env.TURNSTILE_SECRET_KEY = 'another-fixture-secret'
  s.health.sync()
  assert.equal(s.health.failoverActive('turnstile'), false)
  assert.equal(s.outcomeLog.report(s.env, 'turnstile'), null)
  // An answer that arrives after the change belongs to the old key.
  let finish
  const waiting = new Promise((resolve) => {
    finish = resolve
  })
  let clock = 0
  const provider = { id: 'turnstile', commercial: true, settings: 'old', probe: () => waiting }
  const health = createHealthMonitor({ policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, providers: () => [{ ...provider }] })
  const tick = health.tick()
  provider.settings = 'new'
  provider.probe = async () => ({ result: 'ok' })
  health.sync()
  finish({ result: 'config', code: 'secret' })
  await tick
  assert.equal(health.state('turnstile'), 'UNKNOWN')
  clock += probeBudget.followMs
  await health.tick()
  assert.equal(health.state('turnstile'), 'HEALTHY', 'and the new one is asked as soon as the budget allows')
  // Switching the fallback off and on again starts from nothing as well.
  const again = await site({ types: ['hcaptcha'], env: { ...all }, mode: { hcaptcha: '503' } })
  await again.run(15)
  again.env.CAPTCHA_FAILOVER = '0'
  again.health.sync()
  again.env.CAPTCHA_FAILOVER = '1'
  await again.run(1)
  assert.equal(again.health.failoverActive('hcaptcha'), false)
})

test('the configured Tencent region is the one that is asked', async () => {
  for (const [region, host] of [['cn', 'captcha.tencentcloudapi.com'], ['intl', 'captcha.intl.tencentcloudapi.com']]) {
    const urls = []
    const [provider] = healthProviders({ ...settings, CAPTCHA_TYPE: 'tencent', TENCENT_REGION: region }, { request: async (url) => {
      urls.push(url)
      return http(200, { Response: { Error: { Code: 'AuthFailure' }, RequestId: 'x' } })
    } })
    assert.deepEqual(await provider.probe({}), { result: 'reachable', code: 'answered' })
    assert.deepEqual(urls, ['https://' + host + '/'])
  }
  const [invalid] = healthProviders({ CAPTCHA_TYPE: 'tencent' }, {})
  assert.equal((await invalid.probe({})).result, 'config')
})

test('the five facts are told apart', () => {
  const t = 1000
  const at = (state, more) => ({ state, ...more })
  const facts = ({ browser, server, interface: api, verified, fallback, advice }) => [browser.state, server.state, api.state, verified.state, fallback.state, advice]
  const cases = [
    ['nothing seen', {}, ['not-seen', 'not-checked', 'not-checked', 'not-seen', 'off', 'test']],
    ['Tencent reached', { state: at('REACHABLE', { lastResult: 'reachable', lastCheck: t }) }, ['not-seen', 'reached', 'unconfirmed', 'not-seen', 'off', 'test']],
    ['a check that says more', { state: at('HEALTHY', { lastResult: 'ok', lastCheck: t }) }, ['not-seen', 'reached', 'answers', 'not-seen', 'off', 'test']],
    ['HTTP 503 is no healthy service', { state: at('DEGRADED', { lastResult: 'unavailable', code: 'http-503', lastCheck: t }) }, ['not-seen', 'service-error', 'service-error', 'not-seen', 'off', 'vendor']],
    ['not reached', { state: at('UNAVAILABLE', { lastResult: 'unavailable', code: 'timeout', lastCheck: t }) }, ['not-seen', 'unreachable', 'unconfirmed', 'not-seen', 'off', 'network']],
    ['a refused proof proves an answer, no working key', { seen: { issued: 1, lastIssued: 1, lastReturned: t, last: { outcome: 'refused', at: t }, lastAnswered: t } }, ['answered', 'reached', 'answers', 'not-seen', 'off', 'retry']],
    ['verified', { seen: { issued: 1, lastReturned: t, last: { outcome: 'verified', at: t }, lastAnswered: t, lastVerified: t } }, ['answered', 'reached', 'answers', 'yes', 'off', 'none']],
    ['a wrong key', { seen: { issued: 1, lastReturned: t, last: { outcome: 'config', at: t }, lastAnswered: t, lastProblem: { outcome: 'config', at: t } } }, ['answered', 'reached', 'answers', 'not-seen', 'off', 'keys']],
    ['GeeTest lets everybody through', { seen: { issued: 1, lastReturned: t, last: { outcome: 'bypass', at: t }, lastAnswered: t, lastProblem: { outcome: 'bypass', at: t } } }, ['answered', 'reached', 'answers', 'not-seen', 'off', 'bypass']],
    ['no browser ever answers', { seen: { issued: 3, lastIssued: t } }, ['no-answer-yet', 'not-checked', 'not-checked', 'not-seen', 'off', 'browser']],
    ['an old problem is over', { seen: { issued: 2, lastReturned: t + 2, last: { outcome: 'verified', at: t + 2 }, lastAnswered: t + 2, lastVerified: t + 2, lastProblem: { outcome: 'network', at: t } } }, ['answered', 'reached', 'answers', 'yes', 'off', 'none']]
  ]
  for (const [name, input, expected] of cases) assert.deepEqual(facts(diagnose({ fallback: 'off', ...input })), expected, name)
})

test('the console and the terminal have words for every code', () => {
  const python = JSON.parse(execFileSync('python3', ['-c', 'import json, sys; sys.path.insert(0, "scripts"); from manager import captcha_diagnosis as d; print(json.dumps({"states": {k: list(v) for k, v in d.STATES.items()}, "facts": list(d.FACTS), "advice": list(d.ADVICE)}))'], { cwd: fileURLToPath(new URL('../', import.meta.url)), encoding: 'utf8' }))
  const states = Object.fromEntries(Object.entries(factTexts).map(([name, texts]) => [name, Object.keys(texts)]))
  assert.deepEqual(states, factStates)
  assert.deepEqual(python.states, factStates)
  assert.deepEqual(Object.keys(factNames), Object.keys(factStates))
  assert.deepEqual(python.facts, Object.keys(factStates))
  assert.deepEqual(Object.keys(adviceTexts).sort(), [...advices].sort())
  assert.deepEqual(python.advice.sort(), [...advices].sort())
  assert.deepEqual(Object.keys(outcomeTexts), [...outcomes])
})
