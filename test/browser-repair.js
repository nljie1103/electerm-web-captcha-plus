// The console's "Repair now", from the warning before the click to the result
// after signing in again. Electerm really restarts; the host's repair worker
// is simulated by the file it writes (its own tests are in test/test_*.py and
// tools/ci/integration).
import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, readFile, rename, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { host } from './host.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
const password = 'repair-fixture-password'
const origin = 'https://fixture.example'
const domains = ['fixture.example', 'www.fixture.example']
// What a repair changes for Electerm: the trust in its .env, and the private
// headers its Nginx site adds (here: this test's own route handler).
const token = 'a'.repeat(64)
const repaired = { PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '127.0.0.1', PLUS_TRUSTED_PROXY_TOKEN: token }
const visitor = '192.0.2.44'

// Cleaning up, the last thing opened first. Every step runs: Node leaves out
// the hooks after one that failed, and a host left running keeps the test file
// from ending. The first error still fails the test.
const cleanups = new WeakMap()
function atEnd(t, step) {
  if (!cleanups.has(t)) {
    const steps = []
    cleanups.set(t, steps)
    t.after(async () => {
      const errors = []
      for (const step of steps.reverse()) {
        try {
          await step()
        } catch (error) { errors.push(error) }
      }
      if (errors.length) throw errors[0]
    })
  }
  cleanups.get(t).push(step)
}

async function deployment(t, env = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-web-repair-'))
  let stopWorker
  atEnd(t, () => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions=[createExtension()]')
  const service = { local: null, child: null, trust: {} }
  service.start = async () => {
    const child = fork(new URL('./serve.js', import.meta.url), [], {
      cwd: dir,
      env: {
        ...process.env,
        ELECTERM_WEB_DIR: host,
        NODE_ENV: 'production',
        HOST: '127.0.0.1',
        PUBLIC_ORIGIN: origin,
        ENABLE_AUTH: '1',
        SERVER_PASS: password,
        HOME: join(dir, 'home'),
        DB_PATH: join(dir, 'db'),
        CAPTCHA_SETTINGS_DIR: join(dir, 'private-settings'),
        BASE_PATH: '/terminal',
        DISABLE_LOCAL_TERMINAL: '1',
        CAPTCHA_TYPE: 'none',
        ENABLE_EMAIL_2FA: '0',
        ENABLE_TOTP: '0',
        ...env,
        ...service.trust
      },
      stdio: ['ignore', 'ignore', 'inherit', 'ipc']
    })
    service.child = child
    const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
      throw new Error('Host exited ' + code)
    })])
    service.local = 'http://127.0.0.1:' + port
  }
  service.stop = async () => {
    const { child } = service
    service.local = null
    if (child.exitCode !== null || child.signalCode !== null) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  }
  service.restart = async (trust = service.trust) => {
    await service.stop()
    service.trust = trust
    await service.start()
  }
  atEnd(t, service.stop)
  atEnd(t, () => stopWorker?.())
  await service.start()
  // Creates the private settings folder.
  await fetch(service.local + '/terminal/')
  const queue = join(dir, 'private-settings', 'online-update')
  await mkdir(queue, { mode: 0o700, recursive: true })
  // Like the real worker it goes on reporting, also when nothing changes: the
  // console believes a report for thirty seconds only.
  let report
  let writes = Promise.resolve()
  // Atomic replacement alone does not order two concurrent renames.
  const write = () => {
    const snapshot = report
    writes = writes.then(async () => {
      const next = join(queue, 'status.' + process.hrtime.bigint())
      await writeFile(next, JSON.stringify({ updatedAt: Date.now(), capabilities: { update: true, repair: 'usable' }, repairDomain: domains[0], repairDomains: domains, helper: 'current', proof: null, ...snapshot }), { mode: 0o600 })
      await rename(next, join(queue, 'status.json'))
    })
    return writes
  }
  const worker = (status) => {
    report = status
    return write()
  }
  const beat = setInterval(() => write().catch(() => {}), 3000)
  // Await the queue before removing the directory. A failed heartbeat
  // also fails the test, even if it was the last write.
  stopWorker = async () => {
    clearInterval(beat)
    await writes
  }
  await worker({ state: 'idle' })
  return { service, queue, worker }
}

async function browse(t, service, options = {}) {
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  atEnd(t, () => browser.close())
  const context = await browser.newContext({ locale: 'en-US', ...options })
  // Several polls and a restart in a row, on a machine that may be slow.
  context.setDefaultTimeout(60000)
  const page = await context.newPage()
  await context.route(/^https?:\/\//, async (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== origin || !service.local) return route.abort()
    try {
      const proof = service.trust === repaired ? { 'X-Electerm-Client-IP': visitor, 'X-Electerm-Proxy-Token': token } : {}
      const response = await route.fetch({ url: service.local + url.pathname + url.search, maxRedirects: 0, headers: { ...route.request().headers(), ...proof } })
      return await route.fulfill({ response })
    } catch { return route.abort().catch(() => {}) }
  })
  const signIn = async () => {
    await page.getByPlaceholder('Password', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  }
  const unlock = async () => {
    await page.getByLabel('Electerm password', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
    await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor()
  }
  const section = name => page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name, exact: true }).click()
  // The way back: from the page that says why the session ended, over the
  // ordinary sign-in, into the console.
  const comeBack = async () => {
    await page.getByRole('link', { name: 'Sign in and see the result', exact: true }).click()
    await page.getByPlaceholder('Password', { exact: true }).waitFor()
    const before = await page.locator('body').innerText()
    assert.doesNotMatch(before, /repair|fixture\.example/i, 'nothing about the repair before signing in')
    await signIn()
    await page.waitForURL(origin + '/terminal/captcha-settings/')
    await unlock()
  }
  await page.goto(origin + '/terminal/#captcha-settings')
  await signIn()
  await page.waitForURL(origin + '/terminal/captcha-settings/')
  await unlock()
  return { page, context, section, comeBack, unlock, signIn }
}
const notice = page => page.getByRole('region', { name: 'Result of the proxy repair' })
const holds = names => ({ at: Math.floor(Date.now() / 1000), domains: names.map(name => [name, 'holds']) })

test('Repair now: warned, signed out by the restart, and the result after signing in', { timeout: 240000 }, async (t) => {
  const { service, queue, worker } = await deployment(t)
  const { page, section, comeBack } = await browse(t, service)
  assert.equal(await notice(page).count(), 0, 'nothing to announce yet')
  await section('Access protection')
  await page.getByText('Host authorized', { exact: true }).waitFor()
  const repair = page.getByRole('button', { name: 'Repair now', exact: true })
  assert.equal(await repair.isDisabled(), true)
  // Before the click: the restart, the sign-out, the possible second restart.
  await page.getByText('You will be signed out', { exact: true }).waitFor()
  await page.getByText(/Electerm restarts for the repair, which ends every session.*restarts once more/).waitFor()
  await page.getByRole('checkbox', { name: /I accept the restart and signing in again/ }).check()
  await repair.click()
  await page.getByText('Repair queued', { exact: true }).waitFor()
  assert.equal(await repair.count(), 0, 'no second repair while one is queued')
  const job = JSON.parse(await readFile(join(queue, 'request.json'), 'utf8'))
  assert.deepEqual(Object.keys(job).sort(), ['action', 'id'])
  assert.equal(job.action, 'repair-ip')
  // And none from another window either.
  const again = await page.evaluate(async () => (await fetch('/terminal/captcha-settings/api/proxy-repair/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ backupConfirmed: true, directProxyConfirmed: true }) })).status)
  assert.equal(again, 503)
  await rm(join(queue, 'request.json'))
  await worker({ state: 'running', operation: 'repair-ip', phase: 'install' })
  await page.getByText('Proxy repair: Changing Nginx and restarting Electerm', { exact: true }).waitFor()
  await service.restart(repaired)
  await page.getByRole('heading', { name: 'Electerm restarted for the proxy repair', exact: true }).waitFor()
  await page.getByText(/The repair was not lost: it goes on and finishes on the host/).waitFor()
  // Signed in again before it ended: still running; the undo restarts once more.
  await comeBack()
  await notice(page).getByText('Proxy repair: Changing Nginx and restarting Electerm', { exact: true }).waitFor()
  await service.restart({})
  await page.getByRole('heading', { name: 'Electerm restarted for the proxy repair', exact: true }).waitFor()
  await worker({ state: 'failed', operation: 'repair-ip', phase: 'health', finishedAt: Date.now(), failedDomain: domains[1], errorCode: 'proof-connect-failed', error: 'proof-connect-failed', notice: 'repair-recovered' })
  await comeBack()
  // Named on the first page, without opening a section.
  await notice(page).getByText(/^Proxy repair failed \(/).waitFor()
  await notice(page).getByText(/Failed at: Checking the real visitor address over HTTPS · Domain: www\.fixture\.example/).waitFor()
  await notice(page).getByText(/Recovered: the Nginx site and \.env were restored automatically/).waitFor()
  await notice(page).getByText('This deployment: Source installation · fixture.example', { exact: true }).waitFor()
  // The next repair succeeds for one site and leaves the other as it was.
  await worker({ state: 'running', operation: 'repair-ip', phase: 'install' })
  await notice(page).getByText('Proxy repair: Changing Nginx and restarting Electerm', { exact: true }).waitFor()
  await service.restart(repaired)
  await worker({ state: 'succeeded', operation: 'repair-ip', phase: 'health', finishedAt: Date.now(), proof: holds([domains[0]]), notRepaired: [[domains[1], 'nginx-route-unsupported']] })
  await comeBack()
  await notice(page).getByText(/^Proxy repair completed for some domains only \(/).waitFor()
  await notice(page).getByText('fixture.example: verified over HTTPS on this host', { exact: true }).waitFor()
  await notice(page).getByText(/www\.fixture\.example: not repaired, left as it was\. The site's location \/ contains something/).waitFor()
  await worker({ state: 'succeeded', operation: 'repair-ip', phase: 'health', finishedAt: Date.now() + 1, proof: holds(domains) })
  await page.reload()
  await notice(page).getByText(/^Proxy repair completed \(/).waitFor()
  // Closed once, not shown again.
  await notice(page).getByRole('button', { name: /close/i }).click()
  await notice(page).waitFor({ state: 'detached' })
  await page.reload()
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor()
  await section('Access protection')
  await page.getByText('Last repair', { exact: true }).waitFor()
  await page.getByText('This connection now: verified as ' + visitor, { exact: true }).waitFor()
  await page.getByText('Verified', { exact: true }).waitFor()
  assert.equal(await repair.count(), 0, 'nothing left to repair')
  await section('Overview')
  assert.equal(await notice(page).count(), 0)
  // An ordinary end of the session says nothing about a repair.
  await service.restart()
  await page.reload()
  await page.getByText('Sign in to Electerm to open the security console.', { exact: true }).waitFor()
  assert.doesNotMatch(await page.locator('body').innerText(), /repair/i)
})

test('an ordinary end of the session, and a result that is no longer true', { timeout: 180000 }, async (t) => {
  const { service, worker } = await deployment(t)
  const { page, context, section, signIn, unlock } = await browse(t, service)
  await section('Access protection')
  const card = page.locator('.console-limit-card')
  // A helper from an earlier release: repair unavailable until re-authorized.
  await worker({ state: 'idle', repairDomain: undefined, helper: undefined, notice: 'helper-upgrade-required' })
  await page.getByText('Host re-authorization required', { exact: true }).waitFor()
  await page.getByText('Host authorization required', { exact: true }).waitFor()
  await worker({ state: 'idle', helper: 'outdated' })
  await page.getByText('The repair helper on the host is from an earlier release', { exact: true }).waitFor()
  const finished = { state: 'succeeded', operation: 'repair-ip', phase: 'health', finishedAt: Date.now() }
  await worker({ ...finished, proof: holds(domains) })
  // The worker's file alone proves nothing while Electerm trusts no proxy, and
  // that alone is not a restore.
  await card.getByText(/^Now: no proxy is trusted$/).waitFor()
  await card.getByText(/No restore of the original configuration is on record/).waitFor()
  await service.restart(repaired)
  await page.getByRole('heading', { name: 'Your Electerm session has ended', exact: true }).waitFor()
  await page.getByRole('link', { name: 'Sign in to Electerm', exact: true }).click()
  await signIn()
  await page.waitForURL(origin + '/terminal/captcha-settings/')
  await unlock()
  await section('Access protection')
  await card.getByText(/^Proxy repair completed \(/).waitFor()
  // A panel wrote the site again.
  await worker({ ...finished, proof: { ...holds(domains), domains: [[domains[0], 'holds'], [domains[1], 'lost']] } })
  await card.getByText(/^Now: 1 verified, 1 no longer in force/).waitFor()
  await card.getByText(/^www\.fixture\.example: verified before; it answers, but no longer with a valid private proof/).waitFor()
  assert.equal(await card.locator('[data-repair-result=success]').count(), 0)
  // The original configuration was restored on the host.
  const without = state => ({ state, at: Math.floor(Date.now() / 1000), checked: Math.floor(Date.now() / 1000), full: null, domains: [], refused: [], listed: false })
  await worker({ ...finished, proof: without('restored') })
  await card.getByText(/^The last proxy repair is no longer in force \(/).waitFor()
  await card.getByText(/^Now: the original proxy configuration has been restored/).waitFor()
  assert.equal(await card.getByText(/^Proxy repair completed/).count(), 0)
  // The trust was changed, or the host reports nothing it verified: neither is
  // a restore, and the repair stays a thing of the past with its date.
  await worker({ ...finished, proof: without('changed') })
  await card.getByText(/^Now: the proxy trust was changed since and is not verified$/).waitFor()
  await worker({ ...finished, proof: null })
  await card.getByText(/^Now: cannot be determined$/).waitFor()
  await card.getByText(/^Proxy repair completed \(/).waitFor()
  assert.equal(await card.getByText(/restored|no longer in force/).count(), 0)
  // An agent of an earlier release says nothing about the proof: past success,
  // and nothing known about now.
  await worker({ ...finished, proof: undefined })
  await card.getByText(/^Proxy repair completed \(/).waitFor()
  await card.locator('[data-repair-result=warning] [data-repair-now=unconfirmed]').getByText('Now: not confirmed', { exact: true }).waitFor()
  // The task service was stopped: its last answers are not those of today.
  await worker({ ...finished, updatedAt: Date.now() - 120000, proof: holds(domains) })
  await card.getByText('Now: 2 not confirmed', { exact: true }).waitFor()
  await card.getByText(/^fixture\.example: cannot be confirmed now, because nobody looked/).waitFor()
  await card.getByText(/^This alone is no reason to repair again: the task service on the host does not run/).waitFor()
  // A failed repair that was undone, and one that could not be.
  const broken = { ...finished, state: 'failed', proof: without('off'), failedDomain: domains[1] }
  await worker({ ...broken, errorCode: 'proof-connect-failed' })
  await card.getByText(/^Proxy repair failed \(/).waitFor()
  assert.equal(await card.locator('[data-repair-now]').count(), 0)
  await worker({ ...broken, errorCode: 'rollback-incomplete' })
  await card.getByText(/^Proxy repair failed, and undoing it was not completed \(/).waitFor()
  await card.getByText(/The rollback was not completed, or could not be confirmed/).waitFor()
  // Made good in the terminal later, and then lost again.
  await worker({ ...broken, errorCode: 'proof-connect-failed', proof: { at: Math.floor(Date.now() / 1000) + 5, domains: [[domains[0], 'holds'], [domains[1], 'lost']] } })
  await card.getByText(/^An earlier proxy repair failed \(/).waitFor()
  await card.locator('[data-repair-result=warning]').getByText('Now: 1 verified, 1 no longer in force', { exact: true }).waitFor()
  // No task on the host: the session simply ended.
  await context.clearCookies()
  await page.getByRole('heading', { name: 'Your Electerm session has ended', exact: true }).waitFor()
  await page.getByText(/Unsaved changes were not applied/).waitFor()
  await page.getByRole('link', { name: 'Sign in to Electerm', exact: true }).waitFor()
})

test('the result of a repair on a phone, in Chinese', { timeout: 180000 }, async (t) => {
  const { service, worker } = await deployment(t, { ...repaired, PLUS_DEPLOYMENT: 'docker', PLUS_DEPLOYMENT_COMPOSE: '/srv/electerm/docker-compose.yaml', PLUS_DEPLOYMENT_SERVICE: 'electerm-web' })
  const { page } = await browse(t, service, { viewport: { width: 390, height: 844 } })
  await worker({ state: 'succeeded', operation: 'repair-ip', phase: 'health', finishedAt: Date.now(), deployment: 'docker', proof: holds([domains[0]]), notRepaired: [[domains[1], 'nginx-route-unsupported']] })
  await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
  await page.reload()
  const shown = page.getByRole('region', { name: '代理修复结果' })
  await shown.getByText(/^代理修复仅完成部分域名（/).waitFor()
  await shown.getByText('本部署：Docker · electerm-web · /srv/electerm/docker-compose.yaml · fixture.example', { exact: true }).waitFor()
  await shown.getByText(/^www\.fixture\.example：未修复，保持原样。/).waitFor()
  const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
  assert.ok(over <= 0, 'no horizontal scrolling: ' + over)
  if (process.env.SHOT_DIR) await page.screenshot({ path: join(process.env.SHOT_DIR, 'repair-phone.png') })
})

// The outcome of the repair is history and keeps its date. What holds now is
// said beside it, for every domain, also for those a repair left out.
const states = [
  { answers: ['holds', 'holds'], now: 'verified', type: 'success', text: 'Now: verified on every domain (' },
  // The second one is new and gave no answer yet; both were known before.
  { answers: ['holds', 'unknown'], full: 1, now: 'unconfirmed', type: 'warning', text: 'Now: 1 verified, 1 not confirmed' },
  { answers: ['holds', 'unknown'], now: 'unconfirmed', type: 'warning', text: 'Now: 1 verified, 1 not confirmed' },
  { answers: ['holds', 'unchecked'], full: 1, now: 'unconfirmed', type: 'warning', text: 'Now: 1 verified, 1 not checked yet' },
  { answers: ['holds'], left: ['shop.fixture.example'], full: 0, now: 'partial', type: 'warning', text: 'Now: 1 verified, 1 not repaired', title: 'Proxy repair completed for some domains only' },
  { answers: ['unknown', 'unknown'], now: 'unconfirmed', type: 'warning', text: 'Now: 2 not confirmed' },
  { answers: ['holds', 'lost'], now: 'lost', type: 'warning', text: 'Now: 1 verified, 1 no longer in force' },
  { answers: ['holds', 'alike'], now: 'lost', type: 'warning', text: 'Now: 1 verified, 1 no longer in force' },
  { answers: ['lost', 'unknown'], now: 'lost', type: 'warning', text: 'Now: 1 not confirmed, 1 no longer in force' },
  { answers: ['lost', 'unknown'], left: ['shop.fixture.example'], now: 'lost', type: 'warning', text: 'Now: 1 not confirmed, 1 no longer in force, 1 not repaired', title: 'Proxy repair completed for some domains only' }
]
// The second domain's answer is another one than the first one's.
const status = ['502', '500']
const line = {
  holds: /: verified over HTTPS on this host/,
  unknown: /: cannot be confirmed now, Nginx answers with HTTP (?:502|500)/,
  unchecked: /: its site was found in Nginx and not checked yet/,
  lost: /: verified before; it answers, but no longer with a valid private proof.*Repair again/,
  alike: /: the real visitor address check did not pass; it could not be confirmed that two sources are told apart\. Repair it/
}
for (const kind of ['source', 'docker']) {
  test('the past outcome and what holds now, for every domain (' + kind + ')', { timeout: 240000 }, async (t) => {
    const { service, worker } = await deployment(t, kind === 'docker' ? { PLUS_DEPLOYMENT: 'docker', PLUS_DEPLOYMENT_COMPOSE: '/srv/electerm/docker-compose.yaml', PLUS_DEPLOYMENT_SERVICE: 'electerm-web' } : {})
    await service.restart(repaired)
    const { page, section, comeBack } = await browse(t, service)
    const finishedAt = Date.now() - 3600e3
    const wrong = []
    const check = async (where, { answers, left = [], full = answers.length, now, type, text, title = 'Proxy repair completed' }) => {
      const result = where.locator('[data-repair-result]')
      const seen = (await result.innerText()).replace(/\s+/g, ' ')
      const name = answers.join(' + ') + (left.length ? ' + left out' : '')
      if (process.env.SHOW_REPAIR) console.log(kind, '|', name, '|', await result.getAttribute('data-repair-result'), '|', seen)
      const expected = [
        [await result.getAttribute('data-repair-result') === type, 'type ' + type],
        [await result.locator(`[data-repair-now="${now}"]`).count() === 1, 'state ' + now],
        [seen.startsWith(title + ' ('), title],
        [seen.includes(text), text],
        ...answers.map((answer, i) => [new RegExp(domains[i].replaceAll('.', '\\.') + line[answer].source).test(seen), domains[i] + ' ' + answer]),
        ...answers.map((answer, i) => [answer !== 'unknown' || seen.includes(domains[i] + ': cannot be confirmed now, Nginx answers with HTTP ' + status[i]), domains[i] + ' with its own status']),
        ...left.map(domain => [seen.includes(domain + ': not repaired, left as it was.'), domain + ' left out']),
        [!answers.includes('unknown') || /no reason to repair again: check that Nginx runs/.test(seen), 'what to do'],
        [answers.includes('lost') || !/Repair again/.test(seen), 'no repair asked for'],
        [/checked \d/.test(seen), 'when it was looked at'],
        [full === 0 ? /never verified together/.test(seen) : /Last complete verification: \d/.test(seen) && seen.includes(', then only for ' + domains.slice(0, full).join(', ')) === (full < answers.length + left.length), 'the last complete verification']
      ]
      wrong.push(...expected.filter(([ok]) => !ok).map(([, what]) => name + ': ' + what))
    }
    const report = ({ answers, left = [], full = answers.length }) => ({ state: 'succeeded', operation: 'repair-ip', phase: 'health', finishedAt, deployment: kind, notRepaired: left.map(domain => [domain, 'nginx-route-unsupported']), proof: { state: 'in-force', at: Math.floor(finishedAt / 1000), checked: Math.floor(Date.now() / 1000), full: full ? { at: Math.floor(finishedAt / 1000), domains: domains.slice(0, full) } : null, listed: true, domains: answers.map((answer, i) => answer === 'alike' ? [domains[i], 'lost', 'proof-not-distinct'] : [domains[i], answer, ...(answer === 'unknown' ? ['http-' + status[i]] : [])]), refused: left.map(domain => [domain, 'nginx-route-unsupported']) } })
    // On the first page of the console, and in Access protection.
    for (const state of states) {
      await worker(report(state))
      await page.reload()
      await notice(page).locator('[data-repair-result]').waitFor()
      await check(notice(page), state)
      await section('Access protection')
      await page.getByText('Last repair', { exact: true }).waitFor()
      await check(page.locator('.console-limit-card'), state)
      await page.getByText('This connection now: verified as ' + visitor, { exact: true }).waitFor()
      await section('Overview')
    }
    assert.deepEqual(wrong, [])
    // Signed out by a repair that runs, and back at the result.
    await worker({ state: 'running', operation: 'repair-ip', phase: 'install', deployment: kind })
    await notice(page).getByText('Proxy repair: Changing Nginx and restarting Electerm', { exact: true }).waitFor()
    await service.restart(repaired)
    await page.getByRole('heading', { name: 'Electerm restarted for the proxy repair', exact: true }).waitFor()
    await worker(report(states[1]))
    await comeBack()
    await notice(page).locator('[data-repair-result]').waitFor()
    await check(notice(page), states[1])
    assert.deepEqual(wrong, [])
  })
}
