// A visitor's real browser for the proxy-login scenarios. run.sh starts it on
// the machine that runs the tests; the scenario asks through a private shared
// folder (ask-browser.js), one request at a time:
//   use     through Nginx over HTTPS: refused without a CAPTCHA, a session or
//           after sign-out; signed in with a CAPTCHA solved in the page and
//           the password; the session survives a reload; a terminal answers
//           over its WebSocket; the console names the visitor's address
//   access  signs in the same way and opens Access protection in the console:
//           Repair now is offered exactly when the console may repair
//   repair  presses Repair now and follows it on the page until it ends or the
//           restart ends the session
//   report  signs in again: what the console says about the last repair
// Nothing is stubbed: the page, the CAPTCHA, Nginx and the host are real.
import { existsSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'
import { requireTool } from '../../../test/tools.js'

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

async function signIn(page, r) {
  const opened = await page.goto(r.origin + '/')
  must(opened.status() === 200, 'the login page answered ' + opened.status())
  await page.locator('altcha-widget').getByRole('checkbox').click({ timeout: 20000 })
  await page.getByText('Verification successful', { exact: true }).first().waitFor({ timeout: 30000 })
  await page.getByLabel('Password', { exact: true }).fill(r.password)
  const signedIn = page.waitForResponse(res => res.url() === r.origin + '/api/get-constants' && res.status() === 200, { timeout: 30000 })
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await signedIn
  const cookie = (await page.context().cookies()).find(c => c.name === 'electerm_session')
  must(cookie?.httpOnly, 'no protected session cookie')
}

async function openConsole(page, r) {
  await page.goto(r.origin + '/captcha-settings/')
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
    await page.getByRole('checkbox', { name: /Visitors reach this Nginx directly/ }).check()
    const accepted = page.waitForResponse(res => res.url().endsWith('/captcha-settings/api/proxy-repair/start'))
    await page.getByRole('button', { name: 'Repair now', exact: true }).click()
    const code = (await accepted).status()
    must(code === 202, 'the console answered ' + code + ' to Repair now')
    const progress = page.getByText(/^(Repair queued|Checking authorized route|Backing up configuration|Repairing Nginx and restarting Electerm|Verifying HTTPS client IP)$/)
    await progress.first().waitFor({ timeout: 15000 })
    const end = page.getByText(/^(Your Electerm session has ended|Sign in again after the restart to see the final result\.|Repair completed\. Verified IP: .*|Host repair completed; reconnect and verify your IP\.|Proxy repair failed)$/)
    await end.first().waitFor({ timeout: 120000 })
    return ['Repair now pressed; progress shown, then: ' + await end.first().innerText()]
  },
  async report(page, r) {
    await openProtection(page, r)
    if (r.expect === 'succeeded') {
      await page.getByText('Repair completed. Verified IP: ' + r.visitor, { exact: true }).waitFor({ timeout: 20000 })
      await page.getByText('Verified', { exact: true }).first().waitFor({ timeout: 5000 })
      return ['the console reports: Verified, ' + r.visitor]
    }
    if (r.expect === 'partial') {
      await page.getByText('Not repaired, left as it was: ' + r.domain, { exact: true }).waitFor({ timeout: 20000 })
      return ['the console reports: ' + r.domain + ' was not repaired']
    }
    await page.getByText('Repair failed (rolled back)', { exact: true }).waitFor({ timeout: 20000 })
    const alert = page.locator('.ant-alert-error').filter({ hasText: 'Proxy repair failed' })
    const text = (await alert.innerText()).replace(/\s+/g, ' ')
    must(text.includes(r.domain), 'the failed domain is not named: ' + text)
    return ['the console reports: ' + text]
  }
}

while (existsSync(shared)) {
  if (!existsSync(request)) {
    await sleep(200)
    continue
  }
  const r = JSON.parse(readFileSync(request, 'utf8'))
  rmSync(request)
  r.origin = 'https://' + r.domain
  const browser = await chromium.launch({
    channel: process.env.PLAYWRIGHT_CHANNEL,
    executablePath: process.env.CHROMIUM_PATH,
    args: ['--no-proxy-server', `--host-resolver-rules=MAP ${r.domain} ${r.address}`]
  })
  let result
  // The certificate is from a throwaway authority; Nginx and TLS are real.
  const page = await browser.newPage({ locale: 'en-US', ignoreHTTPSErrors: true, viewport: { width: 1280, height: 900 } })
  try {
    result = { ok: true, done: await actions[r.action](page, r) }
  } catch (e) {
    result = { ok: false, error: String(e.message).split('\n').slice(0, 6).join('\n'), page: (await page.locator('body').innerText().catch(() => '')).slice(0, 600) }
  }
  await browser.close()
  writeFileSync(answer + '.new', JSON.stringify(result), { mode: 0o644 })
  renameSync(answer + '.new', answer)
}
