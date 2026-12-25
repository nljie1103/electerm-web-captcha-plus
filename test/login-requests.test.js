// The login form's network behaviour without a browser: one loader for the
// vendor SDKs, bounded retries, and a deadline for every request.
import assert from 'node:assert/strict'
import { beforeEach, test } from 'node:test'
import { captchaErrorText, isCaptchaErrorCode } from '../ui/captcha-errors.js'
import { deadlines, postJson } from '../ui/request.js'

let page
let scripts
let loader
let copy = 0
beforeEach(async () => {
  scripts = []
  page = globalThis.window = {}
  globalThis.document = {
    createElement: () => ({ remove() {
      this.removed = true
    } }),
    head: { appendChild: script => scripts.push(script) }
  }
  // Each test is its own document: the loader keeps one state per document.
  loader = await import('../ui/sdk-loader.js?document=' + ++copy)
})
const settle = () => new Promise(resolve => setImmediate(resolve))

test('any number of callers share one script and one SDK', async () => {
  const sdk = { render() {} }
  loader.prefetchSdks([{ type: 'turnstile' }, { type: 'image' }, { type: 'hcaptcha', fallback: true }], 'en')
  const calls = [loader.loadSdk('turnstile', { lang: 'en' }), loader.loadSdk('turnstile', { lang: 'en' })]
  assert.deepEqual(scripts.map(s => new URL(s.src).host), ['challenges.cloudflare.com'], 'only the provider that is shown')
  page.turnstile = sdk
  page.plusNativeReady_turnstile()
  assert.deepEqual(await Promise.all(calls), [sdk, sdk])
  assert.equal(await loader.loadSdk('turnstile', { lang: 'en' }), sdk)
  assert.equal(scripts.length, 1)
})

test('a script that fails is requested once more, then reported; a later attempt starts afresh', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const first = loader.loadSdk('geetest')
  const outcome = assert.rejects(first, /sdk-unavailable/)
  scripts[0].onerror()
  await settle()
  assert.equal(scripts.length, 1, 'not at once')
  t.mock.timers.tick(loader.sdkRetryMs)
  await settle()
  assert.equal(scripts.length, 2)
  assert.equal(scripts[0].removed, true)
  scripts[1].onerror()
  await outcome
  t.mock.timers.tick(60_000)
  await settle()
  assert.equal(scripts.length, 2, 'no loop')
  const again = loader.loadSdk('geetest')
  page.initGeetest4 = () => {}
  scripts[2].onload()
  assert.equal(await again, page.initGeetest4)
})

test('a slow script is reported after the deadline and never requested twice', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const slow = loader.loadSdk('hcaptcha')
  const outcome = assert.rejects(slow, /sdk-timeout/)
  t.mock.timers.tick(loader.sdkDeadlineMs)
  await outcome
  const later = loader.loadSdk('hcaptcha')
  assert.equal(scripts.length, 1, 'waits for the same script')
  page.hcaptcha = { render() {} }
  page.plusNativeReady_hcaptcha()
  assert.equal(await later, page.hcaptcha)
})

test('a widget is not rendered before the vendor announces its SDK; one that never does is used all the same', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let ready = 0
  const announced = loader.loadSdk('hcaptcha').then(() => ready++)
  page.hcaptcha = { render() {} }
  scripts[0].onload()
  await settle()
  assert.equal(ready, 0, 'the script alone is not enough')
  assert.equal(typeof page.plusNativeReady_hcaptcha, 'function', 'the vendor still finds its callback')
  page.plusNativeReady_hcaptcha()
  await announced
  assert.equal(ready, 1)
  const silent = loader.loadSdk('turnstile')
  page.turnstile = { render() {} }
  scripts[1].onload()
  t.mock.timers.tick(loader.sdkAnnounceMs)
  assert.equal(await silent, page.turnstile)
})

test('the other Tencent region needs a new page; unknown providers load nothing', async () => {
  const china = loader.loadSdk('tencent', { region: 'cn' })
  await assert.rejects(loader.loadSdk('tencent', { region: 'intl' }), /tencent-region-reload/)
  page.TencentCaptcha = class {}
  scripts[0].onload()
  assert.equal(await china, page.TencentCaptcha)
  await assert.rejects(loader.loadSdk('tencent', { region: 'elsewhere' }), /sdk-unavailable/)
  await assert.rejects(loader.loadSdk('constructor'), /sdk-unavailable/)
  assert.equal(scripts.length, 1)
})

test('SDKs come unmodified from the vendors\' documented addresses', () => {
  assert.deepEqual(loader.sdkProviders.map(p => loader.sdkUrl(p, { lang: 'zh', region: 'cn' })), [
    'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit',
    'https://js.hcaptcha.com/1/api.js?render=explicit&recaptchacompat=off',
    'https://www.google.com/recaptcha/enterprise.js?render=explicit&hl=zh-CN',
    'https://turing.captcha.qcloud.com/TJCaptcha.js',
    'https://static.geetest.com/v4/gt4.js'
  ])
})

test('a request ends at its deadline, also when the transport ignores the signal, and is not repeated', async () => {
  let calls = 0
  const stalled = () => {
    calls++
    return new Promise(() => {})
  }
  const keep = setTimeout(() => {}, 1000)
  await assert.rejects(postJson('/x', {}, { timeoutMs: 20, request: stalled }), { name: 'TimeoutError' })
  clearTimeout(keep)
  assert.equal(calls, 1)
  const controller = new AbortController()
  const closed = postJson('/x', {}, { timeoutMs: 1000, request: stalled, signal: controller.signal })
  controller.abort()
  await assert.rejects(closed, { name: 'AbortError' })
  await assert.rejects(postJson('/x', {}, { timeoutMs: 1000, request: stalled, signal: controller.signal }), { name: 'AbortError' })
  await assert.rejects(postJson('/x', {}, { timeoutMs: 1000, request: async () => {
    throw new TypeError('Failed to fetch')
  } }), TypeError)
  assert.ok(deadlines.part > 45_000, 'longer than the start of the Tianai service')
})

test('answers are read as they are: JSON or null, Retry-After in seconds or null', async () => {
  const answer = (body, init) => postJson('/x', { a: 1 }, { timeoutMs: 1000, request: async (_url, options) => {
    assert.deepEqual([options.method, options.cache, options.body], ['POST', 'no-store', '{"a":1}'])
    return new Response(body, init)
  } })
  assert.deepEqual(await answer('{"receipt":"r"}'), { status: 200, ok: true, data: { receipt: 'r' }, retryAfter: null })
  assert.deepEqual(await answer('<html>', { status: 502 }), { status: 502, ok: false, data: null, retryAfter: null })
  assert.deepEqual(await answer('{}', { status: 429, headers: { 'Retry-After': '12' } }), { status: 429, ok: false, data: {}, retryAfter: 12 })
})

test('every network outcome has its own text in both languages', () => {
  for (const code of ['request-timeout', 'captcha-unavailable', 'sdk-timeout', 'sdk-unavailable']) {
    assert.equal(isCaptchaErrorCode(code), true, code)
    const [zh, en] = ['zh', 'en'].map(lang => captchaErrorText(code, lang))
    assert.match(zh, /[\u4e00-\u9fff]/, code)
    assert.ok(en && !/[\u4e00-\u9fff]/.test(en), code)
  }
  assert.equal(isCaptchaErrorCode('<img>'), false)
})
