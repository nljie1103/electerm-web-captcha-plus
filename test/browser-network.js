// The production login page on a bad network: which requests a visit causes,
// what a blocked, slow or silent service does to the rest of the page, and
// that none of it signs anyone in. Vendor SDKs and their verification APIs
// are simulated; no vendor is contacted.
import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { host } from './host.js'
import { functionalLimits } from './limits-env.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
const password = 'network-test-password'
const hostOf = request => new URL(request.url()).host
// A vendor SDK reduced to its contract: one button that delivers a new token.
const sdk = (name, api) => `
  let count = 0
  ${api} = { render (root, options) {
    const button = document.createElement('button')
    button.textContent = '${name} widget'
    button.onclick = () => options.callback('${name}-token-' + ++count + '-' + Math.random())
    root.append(button)
    return count
  }, reset () {}, remove () {} }
  window.plusNativeReady_${name}?.()`
const sdks = {
  'js.hcaptcha.com': sdk('hcaptcha', 'window.hcaptcha')
}

async function openHost(t, type) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-network-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  // The vendor's verification API, controlled by the test: 'pass',
  // 'down' (no answer) or 'hold' (answers when told to).
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    let mode = 'pass'
    let release = []
    process.on('message', (next) => {
      mode = next
      for (const go of release.splice(0)) go()
    })
    async function vendorRequest (url, { body }) {
      process.send({ verified: new URL(url).host, token: body.get('response') })
      if (mode === 'hold') await new Promise(resolve => release.push(resolve))
      if (mode === 'down') throw new TypeError('no answer')
      return Response.json({ success: true })
    }
    export const extensions = [createExtension(process.env, {
      vendorRequest,
      async characterFactory () {
        process.send({ answer: 'ABCD2' })
        return { answer: 'ABCD2', publicData: { type: 'image', image: 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==' } }
      }
    })]
  `)
  const child = fork(new URL('./serve.js', import.meta.url), [], {
    cwd: dir,
    env: {
      ...process.env,
      ...functionalLimits,
      ELECTERM_WEB_DIR: host,
      HOME: join(dir, 'home'),
      DB_PATH: join(dir, 'db'),
      NODE_ENV: 'production',
      HOST: '127.0.0.1',
      PUBLIC_ORIGIN: '',
      ENABLE_AUTH: '1',
      SERVER_PASS: password,
      DISABLE_LOCAL_TERMINAL: '1',
      CAPTCHA_TYPE: type,
      HCAPTCHA_SITE_KEY: '12345678-1234-1234-1234-123456789abc',
      HCAPTCHA_SECRET_KEY: 'fixture-secret-key-0001'
    },
    stdio: ['ignore', 'ignore', 'inherit', 'ipc']
  })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const verified = []
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited: ' + code)
  })])
  child.on('message', message => message.verified && verified.push(message))
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH, args: ['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', '--no-proxy-server'] })
  t.after(() => browser.close())
  const origin = 'http://127.0.0.1:' + port
  return {
    verified,
    vendor: mode => child.send(mode),
    // A visitor's page; `answer(url, route)` may take over a vendor's script.
    async visit(context, answer = () => false) {
      const page = await context.newPage()
      const requests = []
      page.on('request', request => requests.push(request))
      await page.route(url => url.origin !== origin, (route) => {
        const url = new URL(route.request().url())
        if (answer(url, route)) return undefined
        return sdks[url.host] ? route.fulfill({ contentType: 'application/javascript', body: sdks[url.host] }) : route.abort()
      })
      return { page, requests, origin }
    },
    context: () => browser.newContext({ locale: 'en-US' })
  }
}
const progressText = (page, done, all) => page.getByText('Complete every CAPTCHA · ' + done + '/' + all, { exact: true }).waitFor()
const solveImage = async (page) => {
  await page.getByRole('textbox', { name: 'Enter the characters in the image' }).fill('ABCD2')
  await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
}
const signIn = page => page.getByRole('button', { name: 'Sign in', exact: true })

test('a visit asks once for each file and vendor, only for the providers shown; the next visit asks for a new challenge only', { timeout: 180000 }, async (t) => {
  const site = await openHost(t, 'image,hcaptcha')
  const context = await site.context()
  const challenges = []
  const visit = async () => {
    const { page, requests, origin } = await site.visit(context)
    page.on('response', async (response) => {
      if (response.url() === origin + '/api/login/challenge') challenges.push(await response.json())
    })
    await page.goto(origin + '/')
    await page.getByRole('button', { name: 'hcaptcha widget' }).waitFor()
    return { page, requests, origin }
  }
  const first = await visit()
  const own = first.requests.filter(r => hostOf(r) === new URL(first.origin).host && new URL(r.url()).pathname.startsWith('/api/login'))
  const paths = own.map(r => new URL(r.url()).pathname)
  assert.equal(new Set(paths).size, paths.length, 'no duplicate request: ' + paths)
  assert.equal(paths[0], '/api/login/form')
  assert.equal(paths.filter(p => p.startsWith('/api/login/client/form-')).length, 1)
  assert.ok(!paths.some(p => /altcha|frame-/.test(p)), 'nothing for a provider that is not shown')
  const vendors = first.requests.map(hostOf).filter(name => !name.startsWith('127.0.0.1'))
  assert.deepEqual(vendors, ['js.hcaptcha.com'], 'only the enabled vendor, once')
  await first.page.close()
  await visit()
  assert.equal(challenges.length, 2)
  assert.notEqual(challenges[0].id, challenges[1].id, 'a challenge is never reused')
  assert.notEqual(challenges[0].challenges[0].id, challenges[1].challenges[0].id)
  // Interception turns the browser cache off, so this part runs without it.
  const plain = await site.context()
  const received = []
  for (let i = 0; i < 2; i++) {
    const page = await plain.newPage()
    await page.goto(first.origin + '/')
    await page.getByRole('textbox', { name: 'Enter the characters in the image' }).waitFor()
    received.push(await page.evaluate(() => performance.getEntriesByType('resource').filter(e => e.name.includes('/api/login/client/form-')).map(e => e.transferSize)))
    await page.close()
  }
  assert.equal(received[0].length, 1)
  assert.ok(received[0][0] > 0)
  assert.deepEqual(received[1], [0], 'the form comes from the browser cache')
})

test('a slow verification holds up only its own part, and nobody signs in before it ends', { timeout: 180000 }, async (t) => {
  const site = await openHost(t, 'image,hcaptcha')
  const { page, origin } = await site.visit(await site.context())
  await page.goto(origin + '/')
  site.vendor('hold')
  await page.getByRole('button', { name: 'hcaptcha widget' }).click()
  await progressText(page, 0, 2)
  await solveImage(page)
  await progressText(page, 1, 2)
  assert.equal(await signIn(page).isDisabled(), true)
  site.vendor('pass')
  await progressText(page, 2, 2)
  assert.equal(site.verified.length, 1, 'one token, one verification')
  await page.getByLabel('Password', { exact: true }).fill(password)
  const answer = page.waitForResponse(r => r.url() === origin + '/api/login')
  await signIn(page).click()
  assert.equal((await answer).status(), 200)
})

test('a blocked SDK is tried twice, named as the cause, and can be retried without losing the other parts', { timeout: 180000 }, async (t) => {
  const site = await openHost(t, 'image,hcaptcha')
  let blocked = true
  let asked = 0
  const { page, origin } = await site.visit(await site.context(), (url, route) => {
    if (url.host !== 'js.hcaptcha.com') return false
    asked++
    if (blocked) route.abort('blockedbyclient')
    return blocked
  })
  await page.goto(origin + '/')
  await solveImage(page)
  await progressText(page, 1, 2)
  await page.getByText('The verification widget could not be loaded.', { exact: false }).waitFor()
  await page.waitForTimeout(1500)
  assert.equal(asked, 2, 'one repetition, no loop')
  assert.equal(await signIn(page).isDisabled(), true)
  assert.equal(site.verified.length, 0)
  blocked = false
  await page.getByRole('button', { name: 'Retry this CAPTCHA' }).click()
  await page.getByRole('button', { name: 'hcaptcha widget' }).click()
  await progressText(page, 2, 2)
  assert.equal(asked, 3)
})

test('a vendor that gives no answer is an outage: not a wrong answer, not a success', { timeout: 180000 }, async (t) => {
  const site = await openHost(t, 'image,hcaptcha')
  const { page, origin } = await site.visit(await site.context())
  await page.goto(origin + '/')
  site.vendor('down')
  await solveImage(page)
  await page.getByRole('button', { name: 'hcaptcha widget' }).click()
  await page.getByText('The verification service did not respond. Try again later.').waitFor()
  await progressText(page, 1, 2)
  assert.equal(await signIn(page).isDisabled(), true)
  assert.equal(await page.getByText('An alternative verification method', { exact: false }).count(), 0, 'no weaker CAPTCHA is offered')
  site.vendor('pass')
  await page.getByRole('button', { name: 'Retry this CAPTCHA' }).click()
  await page.getByRole('button', { name: 'hcaptcha widget' }).click()
  await progressText(page, 2, 2)
  assert.equal(new Set(site.verified.map(v => v.token)).size, site.verified.length, 'no token is sent twice')
})

test('a stalled challenge request ends in an error with a way on, never in endless loading', { timeout: 180000 }, async (t) => {
  const site = await openHost(t, 'image')
  const { page, origin } = await site.visit(await site.context())
  let behaviour = 'fail'
  let asked = 0
  await page.route(origin + '/api/login/challenge', (route) => {
    asked++
    if (behaviour === 'fail') return route.abort('connectionreset')
    return behaviour === 'stall' ? undefined : route.continue()
  })
  await page.clock.install()
  await page.goto(origin + '/')
  const refresh = page.getByRole('button', { name: 'Refresh verification', exact: true })
  await refresh.waitFor()
  assert.equal(asked, 1, 'not repeated without the visitor')
  behaviour = 'stall'
  await refresh.click()
  await page.getByText('Loading verification', { exact: false }).first().waitFor()
  await page.clock.fastForward(31_000)
  await page.getByText('The network is slow and the request timed out. Retry.').waitFor()
  assert.equal(asked, 2)
  assert.equal(await signIn(page).isDisabled(), true)
  behaviour = 'continue'
  await refresh.click()
  await page.getByRole('textbox', { name: 'Enter the characters in the image' }).waitFor()
})

// The first challenge refused by the rate limits (429) or an overloaded
// server (503). Only the browser sees the refusal; everything after it is the
// real server. `busy` blocks the page right after it has drawn the message,
// as an overloaded computer does.
async function refusedVisit(t, refusals, { busy = 0, hidden = false } = {}) {
  const host = await openHost(t, 'image')
  const context = await host.context()
  const { page, requests, origin } = await host.visit(context)
  await page.addInitScript(({ busy, hidden }) => {
    let state = hidden ? 'hidden' : 'visible'
    Object.defineProperty(document, 'visibilityState', { get: () => state })
    window.show = (value) => {
      state = value
      document.dispatchEvent(new Event('visibilitychange'))
    }
    let blocked = 0
    new MutationObserver(() => {
      const text = document.body?.innerText || ''
      if (!busy || blocked === window.refused || !/Too many requests|The server is busy/.test(text)) return
      blocked = window.refused
      const start = performance.now()
      while (performance.now() - start < busy);
    }).observe(document, { childList: true, subtree: true, characterData: true })
  }, { busy, hidden })
  let refused = 0
  const times = []
  await page.route(origin + '/api/login/challenge', async (route) => {
    times.push(Date.now())
    const next = refusals[refused]
    if (!next) return route.continue()
    refused++
    await page.evaluate('window.refused = ' + refused).catch(() => {})
    return route.fulfill({ status: next.status, headers: { 'Retry-After': String(next.wait), 'Content-Type': 'application/json' }, body: JSON.stringify({ error: next.status === 503 ? 'server-busy' : 'rate-limited' }) })
  })
  await page.goto(origin + '/')
  return { page, times, asked: () => requests.filter(r => r.url() === origin + '/api/login/challenge').length }
}
const retryLink = page => page.getByRole('button', { name: 'Refresh verification', exact: true })
const usable = async (page) => {
  await solveImage(page)
  await page.waitForFunction(() => !document.querySelector('button[aria-label="Sign in"]').disabled)
}

for (const [status, wait, busy] of [[429, 1, 0], [429, 1, 1300], [429, 3, 0], [503, 2, 1300]]) {
  test(`the first challenge refused with ${status}, ${wait} s to wait, browser busy for ${busy} ms: a usable one follows by itself, once`, { timeout: 180000 }, async (t) => {
    const { page, asked, times } = await refusedVisit(t, [{ status, wait }], { busy })
    await page.getByText(status === 503 ? /server is busy/i : /Too many requests/).waitFor()
    await page.getByRole('textbox', { name: 'Enter the characters in the image' }).waitFor()
    assert.equal(asked(), 2, 'without a click')
    // From request to request: how fast this machine draws is no part of it.
    const after = times[1] - times[0]
    assert.ok(after >= wait * 1000 - 100 && after < (wait + 15) * 1000, 'when the wait is over, not before: ' + after + ' ms')
    await usable(page)
    assert.equal(await page.getByRole('alert').count(), 0, 'no message is left over')
    assert.equal(asked(), 3, 'refused, repeated once, answered')
  })
}

test('refused again after the wait: no loop, a working link without touching anything else', { timeout: 180000 }, async (t) => {
  const { page, asked } = await refusedVisit(t, [{ status: 429, wait: 1 }, { status: 429, wait: 1 }], { busy: 1300 })
  await retryLink(page).waitFor({ timeout: 60000 })
  assert.equal(asked(), 2)
  await page.waitForTimeout(3000)
  assert.equal(asked(), 2, 'nothing more is sent by itself')
  await page.getByText(/Too many requests/).waitFor()
  assert.equal(await page.getByText(/incorrect|wrong/i).count(), 0, 'not a wrong answer')
  await retryLink(page).click()
  await usable(page)
})

test('a tab in the background asks when it is looked at again, not before', { timeout: 180000 }, async (t) => {
  const { page, asked } = await refusedVisit(t, [{ status: 429, wait: 1 }], { hidden: true })
  await page.getByText(/Too many requests/).waitFor()
  await page.waitForTimeout(2500)
  assert.equal(asked(), 1, 'no request from a hidden page')
  await page.evaluate(() => window.show('visible'))
  await usable(page)
  assert.equal(asked(), 3)
})
