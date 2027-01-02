// A visitor's real browser for the proxy-login scenarios. run.sh starts it on
// the machine that runs the tests; the scenario asks through a private shared
// folder (ask-browser.js), one request at a time:
//   use     through Nginx over HTTPS: refused without a CAPTCHA, a session or
//           after sign-out; signed in with a CAPTCHA solved in the page and
//           the password; the session survives a reload; a terminal answers
//           over its WebSocket; the console names the visitor's address
//   access  signs in the same way and opens Access protection in the console:
//           Repair now is offered exactly when the console may repair
//   repair  the whole way of "Repair now": the warning, the click, the
//           progress, the page that says why the session ended, signing in
//           again from there (once more when the undo restarts Electerm a
//           second time), and the result on the console's first page
//   report  a new browser: what Access protection says about the last repair
// Nothing is stubbed: the page, the CAPTCHA, Nginx and the host are real. The
// vendor-* actions (vendor-browser.js) are the exception and say so. Only the
// animated 3D logo is left out, for which Electerm shows its picture instead:
// drawn without a graphics card, it makes every click wait for seconds.
//
// Every answer carries what the browser saw, with the seconds since its start:
// pages opened, page and console errors, requests without an answer or with an
// error status, and changes of this machine's network. Paths only: no query,
// no header, no content.
import { existsSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { requireTool } from '../../../test/tools.js'
import { solveAll, vendorActions } from './vendor-browser.js'

const { chromium } = requireTool('playwright')
const shared = process.argv[2]
const request = join(shared, 'request.json')
const answer = join(shared, 'answer.json')
const must = (ok, what) => {
  if (!ok) throw new Error(what)
}

// Asked from inside the page, so that everything takes the browser's own way.
const status = (page, path, body) => page.evaluate(async ([path, body]) => {
  const options = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
  return (await fetch(path, options)).status
}, [path, body])
const socket = page => page.evaluate(url => new Promise((resolve) => {
  const ws = new WebSocket(url)
  ws.onopen = () => {
    ws.close()
    resolve('open')
  }
  ws.onerror = () => resolve('refused')
  setTimeout(() => resolve('no answer'), 10000)
}), page.url().replace(/^https:\/\/([^/]+).*/, 'wss://$1/common/s'))

// Solves the CAPTCHA of the sign-in page on screen and enters the password.
async function submitSignIn(page, r) {
  if (r.action.startsWith('vendor-')) await solveAll(page)
  else {
    await page.locator('altcha-widget').getByRole('checkbox').click({ timeout: 90000 })
    await page.getByText('Verification successful', { exact: true }).first().waitFor({ timeout: 30000 })
  }
  await page.getByLabel('Password', { exact: true }).fill(r.password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
}

async function signIn(page, r) {
  const opened = await page.goto(r.origin + '/')
  must(opened.status() === 200, 'the login page answered ' + opened.status())
  const signedIn = page.waitForResponse(res => res.url() === r.origin + '/api/get-constants' && res.status() === 200, { timeout: 180000 })
  signedIn.catch(() => {}) // the error that counts is the one of the next line
  await submitSignIn(page, r)
  await signedIn
  const cookie = (await page.context().cookies()).find(c => c.name === 'electerm_session')
  must(cookie?.httpOnly, 'no protected session cookie')
}

async function openConsole(page, r) {
  await page.goto(r.origin + '/captcha-settings/')
  await unlock(page, r)
}

async function unlock(page, r) {
  await page.getByLabel('Electerm password', { exact: true }).fill(r.password)
  await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor({ timeout: 15000 })
}

async function openProtection(page, r) {
  await signIn(page, r)
  await openConsole(page, r)
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'Access protection', exact: true }).click()
  await page.getByText('Reverse proxy IP repair', { exact: true }).waitFor({ timeout: 15000 })
}

const actions = {
  ...vendorActions,
  async access(page, r) {
    const [update, repair] = r.expect.split(' ').map(v => v === 'true')
    await openProtection(page, r)
    await page.getByText(repair ? 'Host authorized' : 'Host authorization required', { exact: true }).waitFor({ timeout: 20000 })
    const button = await page.getByRole('button', { name: 'Repair now', exact: true }).count()
    must((button === 1) === (repair && !r.visitor), `Repair now is shown ${button} times`)
    const told = await page.evaluate(async () => (await (await fetch('/captcha-settings/api/update/status')).json()).capabilities)
    must(!!told?.update === update, 'the console sees online update as ' + JSON.stringify(told))
    return ['the console offers ' + (button ? 'Repair now' : 'no repair')]
  },
  async use(page, r) {
    const done = []
    await page.goto(r.origin + '/')
    must(await status(page, '/captcha-settings/api') === 401, 'the console answers without a session')
    must(await socket(page) === 'refused', 'a WebSocket without a session')
    const terminals = []
    page.on('websocket', (ws) => {
      const seen = { path: new URL(ws.url()).pathname, scheme: new URL(ws.url()).protocol, text: '' }
      terminals.push(seen)
      ws.on('framereceived', (frame) => {
        seen.text += frame.payload.toString()
      })
    })
    await signIn(page, r)
    done.push('CAPTCHA and password accepted')
    const again = page.waitForResponse(res => res.url() === r.origin + '/api/get-constants', { timeout: 30000 })
    await page.reload()
    must((await again).status() === 200, 'the session is lost on a reload')
    done.push('session kept')
    must(await socket(page) === 'open', 'a WebSocket with a session is refused')
    // The shell's answer, not what was typed: 42 is computed there.
    const input = page.locator('.xterm-helper-textarea').first()
    await input.waitFor({ state: 'attached', timeout: 30000 })
    await sleep(2000)
    await input.focus()
    await page.keyboard.type('echo cp-$((40+2))-ok\n', { delay: 20 })
    const terminal = () => terminals.find(s => s.scheme === 'wss:' && s.path.startsWith('/terminals/') && s.text.includes('cp-42-ok'))
    for (let i = 0; i < 40 && !terminal(); i++) await sleep(250)
    must(terminal(), 'no terminal answered; WebSockets: ' + JSON.stringify(terminals.map(s => [s.path.replace(/\d+/g, 'N'), s.text.length])))
    done.push('terminal works over WebSocket')
    await openConsole(page, r)
    const ip = await page.evaluate(async () => (await (await fetch('/captcha-settings/api')).json()).ipStatus)
    must((ip?.currentIp || '') === r.visitor, 'the console sees the visitor as ' + JSON.stringify(ip) + ', not ' + r.visitor)
    done.push(r.visitor ? 'visitor identified as ' + r.visitor : 'visitor not identified yet')
    must(await status(page, '/api/logout', {}) === 204, 'sign-out')
    must(await status(page, '/captcha-settings/api') === 401, 'the console answers after sign-out')
    must(await socket(page) === 'refused', 'a WebSocket after sign-out')
    const bare = await status(page, '/api/login', { password: r.password })
    must(bare !== 200, 'signed in without a CAPTCHA')
    done.push('refused without CAPTCHA, session or after sign-out')
    return done
  },
  async repair(page, r) {
    await openProtection(page, r)
    await page.getByText('Host authorized', { exact: true }).waitFor({ timeout: 30000 })
    await page.getByText('You will be signed out', { exact: true }).waitFor({ timeout: 5000 })
    await page.getByRole('checkbox', { name: /Visitors reach this Nginx directly/ }).check()
    const accepted = page.waitForResponse(res => res.url().endsWith('/captcha-settings/api/proxy-repair/start'))
    await page.getByRole('button', { name: 'Repair now', exact: true }).click()
    const code = (await accepted).status()
    must(code === 202, 'the console answered ' + code + ' to Repair now')
    await page.getByText(/^(Repair queued|Proxy repair: .*)$/).first().waitFor({ timeout: 15000 })
    must(await page.getByRole('button', { name: 'Repair now', exact: true }).count() === 0, 'a second repair is offered while one runs')
    const done = ['warned, Repair now pressed, progress shown']
    const why = page.getByRole('heading', { name: 'Electerm restarted for the proxy repair', exact: true })
    const notice = page.getByRole('region', { name: 'Result of the proxy repair' })
    const result = notice.locator('[data-repair-result]')
    const form = page.getByLabel('Password', { exact: true })
    let signOuts = 0
    let attempts = 0
    for (const end = Date.now() + 240000; !await result.count();) {
      must(Date.now() < end, 'no result after ' + signOuts + ' sign-ins')
      // The sign-in page itself: the second restart came while signing in.
      await why.or(result).or(form).first().waitFor({ timeout: 150000 })
      if (await result.count()) break
      if (await why.count()) {
        signOuts++
        await page.getByRole('link', { name: 'Sign in and see the result', exact: true }).click()
      }
      // Electerm is still starting, or restarts again: Nginx answers 502.
      while (!await form.waitFor({ timeout: 4000 }).then(() => true, () => false)) {
        must(Date.now() < end, 'the sign-in page did not come back')
        await page.reload().catch(() => {})
      }
      must(!/repair/i.test(await page.locator('body').innerText()), 'the sign-in page mentions the repair')
      try {
        await submitSignIn(page, r)
        await page.waitForURL(r.origin + '/captcha-settings/', { timeout: 30000 })
        await unlock(page, r)
        await why.or(result).first().waitFor({ timeout: 150000 })
      } catch (e) {
        if (++attempts > 3) throw e
        await page.goto(r.origin + '/captcha-settings/').catch(() => {})
        await page.goto(r.origin + '/#captcha-settings').catch(() => {})
      }
    }
    done.push('signed out ' + signOuts + ' time(s) with the reason, signed in from there')
    must(signOuts > 0, 'the restart did not end the session')
    const text = (await result.innerText()).replace(/\s+/g, ' ')
    const kind = await result.getAttribute('data-repair-result')
    const expected = { succeeded: 'success', partial: 'warning', failed: 'error' }[r.expect]
    must(kind === expected && text.includes(r.domain), 'the console announces: ' + kind + ' ' + text)
    must((await notice.innerText()).includes('This deployment: '), 'the deployment is not named')
    done.push('first page of the console: ' + text)
    return done
  },
  async report(page, r) {
    await openProtection(page, r)
    const card = page.locator('.console-limit-card').filter({ hasText: 'Reverse proxy IP repair' })
    const shown = async (title) => {
      await card.getByText(title).waitFor({ timeout: 20000 })
      return (await card.locator('[data-repair-result]').innerText()).replace(/\s+/g, ' ')
    }
    if (r.expect === 'succeeded') {
      await shown(/^Proxy repair completed \(/)
      await card.getByText('This connection now: verified as ' + r.visitor, { exact: true }).waitFor({ timeout: 5000 })
      await card.getByText('Verified', { exact: true }).waitFor({ timeout: 5000 })
      await card.getByText(/^Now: verified on every domain/).waitFor({ timeout: 5000 })
      return ['the console reports: Verified, ' + r.visitor]
    }
    // The repair succeeded then; r.other is not as it was left now.
    if (['lost', 'alike', 'unknown'].includes(r.expect)) {
      const text = await shown(/^Proxy repair completed \(/)
      const now = r.expect === 'unknown' ? 'Now: 1 verified, 1 not confirmed' : 'Now: 1 verified, 1 no longer in force'
      const why = {
        lost: ': verified before; it answers, but no longer with a valid private proof.',
        alike: ': the real visitor address check did not pass; it could not be confirmed that two sources are told apart. Repair it.',
        unknown: ': cannot be confirmed now, Nginx answers with HTTP 502'
      }[r.expect]
      must(await card.locator('[data-repair-result=warning]').count() === 1 && text.includes(now), 'the present state is not told: ' + text)
      must(text.includes(r.domain + ': verified over HTTPS on this host'), 'the good domain is not named: ' + text)
      must(text.includes(r.other + why), 'the other domain is not named: ' + text)
      must(/Last complete verification: \d[^,]*, [\d:]+(?!, then only)/.test(text), 'the last complete verification is not dated: ' + text)
      must(r.expect !== 'unknown' || text.includes('no reason to repair again'), 'no word on what to do: ' + text)
      must(r.expect !== 'alike' || !/panel|valid private proof/.test(text), 'a cause is claimed that nobody saw: ' + text)
      return ['the console reports: ' + text]
    }
    // r.other is new beside two good ones: without an answer, or answering
    // without the proof. Either way there is no all-clear.
    if (r.expect === 'newcomer' || r.expect === 'without') {
      const text = await shown(/^Proxy repair completed \(/)
      const [now, why] = r.expect === 'newcomer'
        ? ['Now: 2 verified, 1 not confirmed', ': cannot be confirmed now, no TLS connection to it can be made']
        : ['Now: 2 verified, 1 not repaired', ': the site answers without a valid private proof. Repair it.']
      must(await card.locator('[data-repair-result=warning]').count() === 1 && text.includes(now), 'the present state is not told: ' + text)
      must(text.includes(r.other + why), 'the new domain is not named: ' + text)
      must(text.includes(', then only for ' + r.domain + ', '), 'the last complete verification is not told with its domains: ' + text)
      must(!text.includes('verified on every domain'), 'an all-clear: ' + text)
      return ['the console reports: ' + text]
    }
    // Of r.other the first of the proof's two visitors still gets it, and the
    // second one an error of Nginx. In both languages, on the same page.
    if (r.expect === 'half-none') {
      const text = await shown(/^Proxy repair completed \(/)
      must(text.includes('Now: 2 not confirmed (checked ') && !text.includes('verified over HTTPS'), 'the present state is not told: ' + text)
      must([r.domain, r.other].every(name => text.includes(name + ': cannot be confirmed now, Nginx answers with HTTP 504')), 'a domain is not named: ' + text)
      must(await card.locator('[data-repair-result=warning]').count() === 1 && text.includes('no reason to repair again'), 'an all-clear, or a repair is asked for: ' + text)
      return ['the console reports: ' + text]
    }
    if (r.expect.startsWith('half-')) {
      const code = r.expect.slice('half-'.length)
      const result = card.locator('[data-repair-result=warning]')
      const text = await shown(/^Proxy repair completed \(/)
      must(text.includes('Now: 1 verified, 1 not confirmed (checked '), 'the present state is not told: ' + text)
      must(text.includes(r.domain + ': verified over HTTPS on this host'), 'the good domain is not named: ' + text)
      must(text.includes(r.other + ': cannot be confirmed now, Nginx answers with HTTP ' + code), 'the other domain is not named: ' + text)
      must(/Last complete verification: \d[^,]*, [\d:]+(?!, then only)/.test(text), 'the last complete verification is not dated: ' + text)
      must(text.includes('no reason to repair again') && !text.includes('verified on every domain'), 'an all-clear, or a repair is asked for: ' + text)
      must(await result.count() === 1, 'not shown as a warning')
      await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
      const chinese = page.locator('.console-limit-card [data-repair-result=warning]')
      await chinese.getByText(/^当前：1 个已验证，1 个无法确认（检查时间：/).waitFor({ timeout: 20000 })
      const zh = (await chinese.innerText()).replace(/\s+/g, ' ')
      must(zh.includes(r.domain + '：已在宿主上经 HTTPS 验证') && zh.includes(r.other + '：当前无法确认，Nginx 返回 HTTP ' + code), 'the domains are not named: ' + zh)
      must(/上次完整验证：\d/.test(zh) && !zh.includes('当时只包括'), 'the last complete verification is not dated: ' + zh)
      must(zh.includes('没有应答本身不代表需要重新修复') && !zh.includes('全部域名已验证'), 'an all-clear, or a repair is asked for: ' + zh)
      return ['the console reports: ' + text, 'and in Chinese: ' + zh]
    }
    // Without any permission no service of the host reports on past work: only
    // what holds for this connection is on show.
    if (r.expect === 'verified') {
      await card.getByText('Verified', { exact: true }).waitFor({ timeout: 20000 })
      const text = (await card.innerText()).replace(/\s+/g, ' ')
      must(!/failed|no longer|not repaired/i.test(text), 'beside Verified: ' + text)
      return ['the console shows this connection as verified, and nothing against it']
    }
    if (r.expect === 'restored') {
      await card.getByText(/^(Not configured|Configuration required)$/).waitFor({ timeout: 20000 })
      const text = (await card.innerText()).replace(/\s+/g, ' ')
      must(!/Verified|Proxy repair completed/.test(text), 'a success after the original configuration was restored: ' + text)
      return ['the console shows no repair and no success']
    }
    if (r.expect === 'partial') {
      const text = await shown(/^Proxy repair completed for some domains only \(/)
      must(text.includes(r.domain + ': not repaired, left as it was.'), 'the domain is not named: ' + text)
      return ['the console reports: ' + text]
    }
    if (r.expect === 'undone') {
      const text = await shown(/^The last proxy repair is no longer in force \(/)
      must(await card.getByText(/^Proxy repair completed/).count() === 0, 'success is still shown')
      return ['the console reports: ' + text]
    }
    await card.getByText('Repair failed (rolled back)', { exact: true }).waitFor({ timeout: 20000 })
    const text = await shown(/^Proxy repair failed \(/)
    must(text.includes(r.domain), 'the failed domain is not named: ' + text)
    return ['the console reports: ' + text]
  }
}

// The interfaces and addresses of this machine, as the browser sees them.
function network() {
  const read = (file) => {
    try {
      return readFileSync(file, 'utf8')
    } catch {
      return ''
    }
  }
  return [readdirSync('/sys/class/net').sort().join(' '), read('/proc/net/if_inet6'), read('/proc/net/route')].join('\n')
}
// A container that starts or stops on this machine changes them, and Chromium
// then drops every request under way (ERR_NETWORK_CHANGED): the page stays
// blank. No visitor's browser runs on the server. So a visit begins when they
// have been the same for three seconds, and never while they keep changing.
async function settled() {
  let last = network()
  let since = Date.now()
  const start = since
  while (Date.now() - since < 3000) {
    await sleep(100)
    const now = network()
    if (now !== last) {
      last = now
      since = Date.now()
    }
    if (Date.now() - start > 60000) return null
  }
  return (since - start) / 1000
}

function watch(page, origin) {
  const start = Date.now()
  const seen = []
  const note = (kind, text) => {
    if (seen.length < 200) seen.push(((Date.now() - start) / 1000).toFixed(1) + ' s  ' + kind + '  ' + String(text).split('\n')[0].slice(0, 200))
  }
  const place = (url) => {
    const at = new URL(url)
    return (at.origin === origin ? '' : at.host) + at.pathname
  }
  let interfaces = network()
  const timer = setInterval(() => {
    const now = network()
    if (now !== interfaces) note('network', 'the interfaces of this machine changed: ' + now.split('\n')[0])
    interfaces = now
  }, 100)
  page.on('close', () => clearInterval(timer))
  page.on('framenavigated', frame => frame === page.mainFrame() && note('page', place(frame.url())))
  page.on('pageerror', e => note('page error', e.message))
  page.on('crash', () => note('page error', 'the page crashed'))
  page.on('console', message => message.type() === 'error' && note('console error', message.text().replace(/\?[^ ]*/g, '')))
  page.on('requestfailed', req => note('request failed', req.method() + ' ' + place(req.url()) + ' ' + (req.failure()?.errorText || '')))
  page.on('response', res => res.status() >= 400 && note('status ' + res.status(), res.request().method() + ' ' + place(res.url())))
  return { seen, note }
}

while (existsSync(shared)) {
  if (!existsSync(request)) {
    await sleep(200)
    continue
  }
  const r = JSON.parse(readFileSync(request, 'utf8'))
  rmSync(request)
  r.origin = 'https://' + r.domain
  const quiet = await settled()
  const browser = await chromium.launch({
    channel: process.env.PLAYWRIGHT_CHANNEL,
    executablePath: process.env.CHROMIUM_PATH,
    args: ['--no-proxy-server', '--host-resolver-rules=' + [r.domain, ...r.other.split(',')].filter(Boolean).map(name => `MAP ${name} ${r.address}`).join(', ')]
  })
  let result
  // The certificate is from a throwaway authority; Nginx and TLS are real.
  const context = await browser.newContext({ locale: 'en-US', ignoreHTTPSErrors: true, viewport: { width: 1280, height: 900 } })
  await context.route(/\/login-logo-3d-[^/]*\.js/, route => route.abort())
  const page = await context.newPage()
  const { seen, note } = watch(page, r.origin)
  note('network', quiet === null ? 'keeps changing' : 'the same for 3 s before the visit' + (quiet ? '; it still changed ' + quiet.toFixed(1) + ' s after the visit was asked for' : ''))
  try {
    must(quiet !== null, 'the network of this machine does not stop changing')
    result = { ok: true, done: await actions[r.action](page, r, { signIn, openConsole }) }
  } catch (e) {
    result = { ok: false, error: String(e.message).split('\n').slice(0, 6).join('\n'), page: (await page.locator('body').innerText().catch(() => '')).slice(0, 600) }
  }
  note(result.ok ? 'done' : 'failed', r.action)
  result.seen = seen
  await browser.close()
  writeFileSync(answer + '.new', JSON.stringify(result), { mode: 0o644 })
  renameSync(answer + '.new', answer)
}
