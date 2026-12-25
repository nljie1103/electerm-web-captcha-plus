// The browser's side of a CAPTCHA's life (ui/captcha-controller.js), without
// a browser: its own clock, its own timers and a server that answers what
// each test says.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createCaptchaController, maxRenewals, maxRepeats } from '../ui/captcha-controller.js'
import { captchaErrorText } from '../ui/captcha-errors.js'

// Time moves only when a test says so; timers run in order.
function clock() {
  let now = 1_000_000
  let serial = 0
  const timers = new Map()
  const settle = async () => {
    for (let i = 0; i < 20; i++) await Promise.resolve()
  }
  return {
    now: () => now,
    setTimer: (fn, ms) => {
      timers.set(++serial, { at: now + ms, fn })
      return serial
    },
    clearTimer: id => timers.delete(id),
    pending: () => timers.size,
    settle,
    // A suspended page: the clock moves, no timer runs.
    sleep: (ms) => {
      now += ms
    },
    pass: async (ms) => {
      const until = now + ms
      await settle()
      for (;;) {
        const next = [...timers].filter(([, timer]) => timer.at <= until).sort((a, b) => a[1].at - b[1].at)[0]
        if (!next) break
        timers.delete(next[0])
        now = Math.max(now, next[1].at)
        next[1].fn()
        await settle()
      }
      now = until
      await settle()
    }
  }
}

const valid = 120_000
// A server that keeps parts as login/captcha.js does.
function server(time, types, { ttl = valid } = {}) {
  let sequence = 0
  let serial = 0
  const verified = new Map()
  const failed = new Set()
  const expired = new Set()
  const ids = new Map(types.map(type => [type, type + '-0']))
  const calls = []
  const answers = []
  let receipt = null
  const expire = () => {
    for (const [key, at] of verified) {
      if (at > time.now()) continue
      verified.delete(key)
      failed.add(key)
      expired.add(key)
      receipt = null
    }
  }
  const state = () => {
    expire()
    return { independent: true, sequence: ++sequence, verifiedParts: [...verified.keys()], failedParts: [...failed], expiredParts: [...expired], partExpiresInMs: Object.fromEntries([...verified].map(([key, at]) => [key, at - time.now()])) }
  }
  const part = type => ({ type, id: ids.get(type), ...(['tianai', 'slider'].includes(type) && ids.get(type).endsWith('-0') ? { deferred: true } : {}) })
  const handle = (body) => {
    if (body.action === 'verify') {
      if (body.partId !== ids.get(body.part) || verified.has(body.part)) return { status: 409 }
      verified.set(body.part, time.now() + ttl)
      failed.delete(body.part)
      expired.delete(body.part)
      if (verified.size === types.length) receipt = String(++serial).padStart(64, '0')
      return { status: 200, data: { verified: body.part, ...state(), ...(receipt ? { receipt } : {}) } }
    }
    expire()
    if (verified.has(body.retryPart)) return { status: 409, data: { error: 'captcha-state', ...state(), ...(receipt ? { receipt } : {}) } }
    ids.set(body.retryPart, body.retryPart + '-' + ++serial)
    failed.delete(body.retryPart)
    expired.delete(body.retryPart)
    return { status: 200, data: { part: part(body.retryPart), ...state() } }
  }
  return {
    calls,
    handle,
    state,
    // The next answers, instead of the real one: an answer, an error or a
    // function of the request.
    next: (...list) => answers.push(...list),
    challenge: () => ({ type: 'multiple', id: 'challenge', challenges: types.map(part), ...state() }),
    post: async (body) => {
      calls.push(body.action === 'verify' ? 'verify ' + body.part : 'retry ' + body.retryPart)
      const planned = answers.shift()
      if (planned instanceof Error) throw planned
      return typeof planned === 'function' ? planned(body) : planned || handle(body)
    }
  }
}
function open(types, options = {}) {
  const time = clock()
  const back = server(time, types, options)
  let visible = true
  const lost = []
  const cleared = []
  const controller = createCaptchaController({ challenge: back.challenge(), post: back.post, onLost: () => lost.push(time.now()), clearAnswer: key => cleared.push(key), now: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer, visible: () => visible })
  const phases = () => Object.fromEntries(Object.values(controller.snapshot().parts).map(part => [part.key, part.phase]))
  return {
    time,
    back,
    controller,
    lost,
    cleared,
    phases,
    part: key => controller.snapshot().parts[key],
    show: (value) => {
      visible = value
    },
    solve: async (key) => {
      controller.ready(key, controller.snapshot().parts[key].id)
      controller.verify(key, 'proof')
      await time.settle()
      assert.equal(phases()[key], 'verified', key)
    }
  }
}

test('each part goes its own way: loading, initializing, ready, verifying, verified', async () => {
  const page = open(['turnstile', 'image', 'tianai'])
  assert.deepEqual(page.phases(), { turnstile: 'initializing', image: 'initializing', tianai: 'uninitialized' })
  page.controller.ready('turnstile', 'turnstile-0')
  assert.deepEqual(page.phases(), { turnstile: 'ready', image: 'initializing', tianai: 'uninitialized' })
  page.controller.retry('tianai')
  assert.equal(page.phases().tianai, 'loading')
  await page.time.settle()
  assert.equal(page.phases().tianai, 'initializing')
  let release
  page.back.next(body => new Promise((resolve) => {
    release = () => resolve(page.back.handle(body))
  }))
  page.controller.verify('turnstile', 'proof')
  await page.time.settle()
  assert.deepEqual(page.phases(), { turnstile: 'verifying', image: 'initializing', tianai: 'initializing' })
  release()
  await page.time.settle()
  const part = page.part('turnstile')
  assert.deepEqual([part.phase, part.verifiedAt, part.expiresAt], ['verified', page.time.now(), page.time.now() + valid])
  assert.equal(page.controller.snapshot().receipt, null)
})

test('one part expires: the others stay, the receipt goes, the vendor\'s widget comes back by itself', async () => {
  const page = open(['recaptcha', 'hcaptcha', 'altcha'])
  await page.solve('recaptcha')
  await page.time.pass(60_000)
  await page.solve('hcaptcha')
  await page.solve('altcha')
  const { receipt, expires } = page.controller.snapshot()
  assert.match(receipt, /^[0-9]{64}$/)
  assert.equal(expires, page.time.now() + 60_000, 'the receipt ends with its first part')
  await page.time.pass(60_000)
  assert.deepEqual(page.phases(), { recaptcha: 'initializing', hcaptcha: 'verified', altcha: 'verified' })
  assert.equal(page.controller.snapshot().receipt, null)
  assert.deepEqual([page.part('recaptcha').id, page.part('recaptcha').note], ['recaptcha-2', 'captcha-expired'])
  assert.deepEqual(page.back.calls.filter(call => call.startsWith('retry')), ['retry recaptcha'])
  await page.solve('recaptcha')
  const next = page.controller.snapshot()
  assert.match(next.receipt, /^[0-9]{64}$/)
  assert.notEqual(next.receipt, receipt)
  assert.equal(page.part('recaptcha').note, null)
})

test('all of them expire: every part is still on the page and can be done again', async () => {
  const types = ['recaptcha', 'hcaptcha', 'tencent', 'geetest', 'turnstile', 'altcha', 'image', 'tianai']
  const page = open(types)
  page.controller.retry('tianai')
  await page.time.settle()
  for (const type of types) await page.solve(type)
  await page.time.pass(valid + 10_000)
  const { failed, parts } = page.controller.snapshot()
  assert.equal(failed, false)
  assert.equal(Object.keys(parts).length, types.length)
  // The vendors' widgets are back; the local ones wait for a click.
  assert.deepEqual(page.phases(), { recaptcha: 'initializing', hcaptcha: 'initializing', tencent: 'initializing', geetest: 'initializing', turnstile: 'initializing', altcha: 'expired', image: 'expired', tianai: 'expired' })
  for (const type of ['altcha', 'image', 'tianai']) {
    page.controller.retry(type)
    await page.time.pass(1000)
  }
  for (const type of types) await page.solve(type)
  assert.match(page.controller.snapshot().receipt, /^[0-9]{64}$/)
  assert.deepEqual(page.lost, [])
})

test('a page in the background or suspended knows what is over as soon as it is back', async () => {
  const page = open(['hcaptcha', 'image'])
  await page.solve('hcaptcha')
  await page.solve('image')
  page.show(false)
  await page.time.pass(valid + 1000)
  assert.deepEqual(page.phases(), { hcaptcha: 'expired', image: 'expired' }, 'nothing is asked for a page nobody sees')
  assert.equal(page.back.calls.filter(call => call.startsWith('retry')).length, 0)
  page.show(true)
  page.controller.wake()
  await page.time.pass(1000)
  assert.deepEqual(page.phases(), { hcaptcha: 'initializing', image: 'expired' })
  // Suspended: no timer ran at all.
  await page.solve('hcaptcha')
  page.time.sleep(valid * 3)
  assert.equal(page.phases().hcaptcha, 'verified', 'not looked at yet')
  page.controller.wake()
  assert.notEqual(page.phases().hcaptcha, 'verified')
  assert.equal(page.controller.snapshot().receipt, null)
})

test('Turnstile, which solves itself, is not renewed for ever on an abandoned page', async () => {
  const page = open(['turnstile'])
  for (let i = 0; i < maxRenewals + 3; i++) {
    if (page.phases().turnstile !== 'initializing') break
    await page.solve('turnstile')
    await page.time.pass(valid + 1000)
  }
  assert.equal(page.back.calls.filter(call => call.startsWith('retry')).length, maxRenewals)
  assert.equal(page.phases().turnstile, 'expired')
  page.controller.retry('turnstile')
  await page.time.pass(1000)
  assert.equal(page.phases().turnstile, 'initializing', 'a click goes on')
})

test('callbacks of a replaced widget, late answers and double submissions change nothing', async () => {
  const page = open(['hcaptcha', 'image'])
  page.controller.retry('image')
  await page.time.settle()
  const now = page.part('image').id
  page.controller.ready('image', 'image-0')
  assert.equal(page.phases().image, 'initializing', 'ready of the old one')
  page.controller.fail('image', 'widget-error', 'image-0')
  assert.equal(page.phases().image, 'initializing', 'an error of the old one')
  page.controller.ready('image', now)
  assert.equal(page.phases().image, 'ready')
  page.controller.verify('image', 'proof')
  page.controller.verify('image', 'proof')
  page.controller.retry('image')
  page.controller.fail('image', 'widget-error', now)
  await page.time.settle()
  assert.equal(page.back.calls.filter(call => call === 'verify image').length, 1)
  assert.equal(page.phases().image, 'verified')
  // An answer from before the newest one: the older state is not restored.
  const old = page.back.state()
  await page.solve('hcaptcha')
  page.controller.refused(old)
  assert.deepEqual(page.controller.snapshot().verified.toSorted(), ['hcaptcha', 'image'])
  page.controller.dispose()
  const { length } = page.back.calls
  page.controller.retry('image')
  page.controller.verify('image', 'proof')
  await page.time.pass(valid * 2)
  assert.equal(page.back.calls.length, length, 'a closed page asks for nothing')
  assert.equal(page.time.pending(), 0, 'and leaves no timer')
})

test('a rate limit costs the visitor nothing: the same answer and the same retry go again', async () => {
  const page = open(['hcaptcha', 'image'])
  const limited = { status: 429, data: { error: 'rate-limited' }, retryAfter: 2 }
  page.back.next(limited)
  page.controller.verify('hcaptcha', 'proof')
  await page.time.settle()
  assert.equal(page.phases().hcaptcha, 'verifying')
  await page.time.pass(2000)
  assert.equal(page.phases().hcaptcha, 'verified')
  page.back.next(limited)
  page.controller.retry('image')
  await page.time.settle()
  assert.equal(page.phases().image, 'loading')
  await page.time.pass(2500)
  assert.equal(page.phases().image, 'initializing')
  // Not for ever, and not when the wait is long.
  page.back.next(...Array(maxRepeats + 1).fill(limited))
  page.controller.retry('image')
  await page.time.pass(30_000)
  assert.deepEqual([page.phases().image, page.part('image').error], ['failed', 'request-rate-limited'])
  page.back.next({ status: 429, retryAfter: 60 })
  page.controller.retry('image')
  await page.time.pass(1000)
  assert.equal(page.phases().image, 'failed')
  assert.ok(page.controller.snapshot().retryAt > page.time.now() + 50_000)
  assert.deepEqual(page.phases().hcaptcha, 'verified', 'the other part never noticed')
})

test('a provider that is down fails its own part, waits, and recovers', async () => {
  const page = open(['tianai', 'altcha'])
  page.back.next({ status: 503, data: { error: 'captcha-unavailable' } })
  page.controller.retry('tianai')
  await page.time.pass(100)
  const part = page.part('tianai')
  assert.deepEqual([part.phase, part.error], ['unavailable', 'captcha-unavailable'])
  assert.ok(part.retryAt > page.time.now())
  page.controller.retry('tianai')
  assert.equal(page.phases().tianai, 'unavailable', 'not hammered')
  await page.solve('altcha')
  await page.time.pass(6000)
  page.controller.retry('tianai')
  await page.time.pass(1000)
  assert.equal(page.phases().tianai, 'initializing')
  page.controller.fail('tianai', 'sdk-timeout', page.part('tianai').id)
  assert.equal(page.phases().tianai, 'unavailable')
  page.controller.retry('tianai')
  await page.time.pass(1000)
  await page.solve('tianai')
  assert.ok(page.controller.snapshot().receipt)
})

test('an answer lost on the network is found again, with its receipt', async () => {
  const page = open(['hcaptcha'])
  page.back.next((body) => {
    page.back.handle(body)
    throw Object.assign(new Error('gone'), { name: 'TimeoutError' })
  })
  page.controller.verify('hcaptcha', 'proof')
  await page.time.settle()
  assert.deepEqual([page.phases().hcaptcha, page.part('hcaptcha').error], ['failed', 'request-timeout'])
  page.controller.retry('hcaptcha')
  await page.time.pass(1000)
  assert.equal(page.phases().hcaptcha, 'verified')
  assert.match(page.controller.snapshot().receipt, /^[0-9]{64}$/)
})

test('a sign-in refused because something expired repeats that part only', async () => {
  const page = open(['recaptcha', 'altcha'])
  await page.solve('recaptcha')
  await page.time.pass(1000)
  await page.solve('altcha')
  // The server's clock is ahead: it already ended the first part.
  page.time.sleep(valid - 1000)
  const state = page.back.state()
  page.time.sleep(-500)
  assert.deepEqual(state.expiredParts, ['recaptcha'])
  assert.equal(page.controller.refused({ error: 'captcha-expired', ...state }), true)
  await page.time.pass(1000)
  assert.deepEqual([page.phases().recaptcha, page.phases().altcha], ['initializing', 'verified'])
  assert.equal(page.controller.refused({ error: 'captcha-required' }), false, 'a challenge the server does not know')
})

test('a challenge the server no longer has ends once, for the caller to replace', async () => {
  const page = open(['image', 'altcha'])
  await page.solve('altcha')
  page.back.next({ status: 410 }, { status: 410 })
  page.controller.verify('image', 'proof')
  page.controller.retry('image')
  await page.time.pass(2000)
  assert.equal(page.lost.length, 1)
  const { failed, receipt, verified } = page.controller.snapshot()
  assert.deepEqual([failed, receipt, verified], [true, null, []])
})

test('several retries at once: in order, apart, none lost, a slow service beside them', async () => {
  const page = open(['recaptcha', 'hcaptcha', 'geetest', 'tianai'])
  let started
  page.back.next(body => new Promise((resolve) => {
    started = () => resolve(page.back.handle(body))
  }))
  const at = []
  const { calls } = page.back
  const push = calls.push.bind(calls)
  calls.push = (call) => {
    at.push([call, page.time.now()])
    return push(call)
  }
  for (const key of ['tianai', 'recaptcha', 'hcaptcha', 'geetest']) page.controller.retry(key)
  assert.deepEqual(Object.values(page.phases()), ['loading', 'loading', 'loading', 'loading'])
  await page.time.pass(3000)
  assert.deepEqual(page.phases(), { recaptcha: 'initializing', hcaptcha: 'initializing', geetest: 'initializing', tianai: 'loading' })
  assert.deepEqual(at.map(([call]) => call), ['retry tianai', 'retry recaptcha', 'retry hcaptcha', 'retry geetest'])
  for (let i = 1; i < at.length; i++) assert.ok(at[i][1] - at[i - 1][1] >= 500, 'at most two a second')
  started()
  await page.time.settle()
  assert.equal(page.phases().tianai, 'initializing')
})

test('every state a part can be left in says why, in both languages', () => {
  for (const code of ['captcha-expired', 'captcha-state-changed', 'captcha-unavailable', 'captcha-rate-limited', 'captcha-config', 'request-rate-limited', 'request-failed', 'request-timeout', 'sdk-unavailable', 'sdk-timeout', 'widget-error', 'recaptcha-widget-error', 'turnstile-widget-error', 'turnstile-sdk-300030']) {
    assert.match(captchaErrorText(code, 'zh'), /[\u4e00-\u9fff]/, code)
    assert.match(captchaErrorText(code, 'en'), /^[\x20-\x7e]+$/, code)
  }
})
