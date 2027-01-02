// The live protection figures of the console: genuine traffic from several
// addresses, then the page, the API behind it and `electerm-captcha limits`
// (scripts/manager/limits_status.py) must all tell the same, and the limits
// shown must be the ones that were enforced. Also the words and layout of the
// lists nearby, in both languages and on a narrow screen.
import assert from 'node:assert/strict'
import { execFileSync, fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { request as httpRequest } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { host } from './host.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
const password = 'limits-test-password'
const root = fileURLToPath(new URL('..', import.meta.url))

test('protection figures: the page, the API and the terminal agree with what was enforced', { timeout: 120000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-limits-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    export const extensions = [createExtension(process.env, {
      async characterFactory () {
        return { answer: 'ABCD2', publicData: { type: 'image', image: 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==' } }
      }
    })]
  `)
  const settings = join(dir, 'settings')
  const limits = { RL_IP_ISSUE_PER_SECOND: '0', RL_IP_ISSUE_PER_MINUTE: '6', RL_ACCOUNT_PROTECTION: '0', ENABLE_LOGIN_IP_BAN: '1', LOGIN_IP_FAILURE_LIMIT: '2', ENABLE_LOGIN_GLOBAL_PAUSE: '1' }
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ...limits, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: settings, NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: 'image' }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited: ' + code)
  })])
  const origin = 'http://127.0.0.1:' + port
  // A visitor with an address of its own: any 127.x.y.z reaches the host.
  const post = (from, path, data) => new Promise((resolve, reject) => {
    const body = JSON.stringify(data)
    const req = httpRequest({ host: '127.0.0.1', port, localAddress: from, method: 'POST', path, headers: { 'origin': origin, 'content-type': 'application/json', 'content-length': Buffer.byteLength(body) } }, async (res) => {
      let text = ''
      for await (const chunk of res) text += chunk
      resolve({ status: res.statusCode, headers: res.headers, data: text.startsWith('{') ? JSON.parse(text) : {} })
    })
    req.on('error', reject)
    req.end(body)
  })

  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1200, height: 1400 } })
  const page = await context.newPage()
  await page.goto(origin + '/')
  await page.getByRole('textbox', { name: 'Enter the characters in the image' }).fill('ABCD2')
  await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
  await page.locator('[data-captcha="image"][data-state="verified"]').waitFor()
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const signedIn = page.waitForResponse(r => r.url() === origin + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await signedIn
  await page.goto(origin + '/captcha-settings/')
  await page.getByLabel('Electerm password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor()
  const view = async () => (await page.request.get(origin + '/captcha-settings/api/limits')).json()
  const before = await view()

  // One address asks for more challenges than its limit allows in a minute.
  const statuses = []
  for (let i = 0; i < 9; i++) statuses.push((await post('127.0.0.2', '/api/login/challenge', {})).status)
  assert.deepEqual(statuses, [200, 200, 200, 200, 200, 200, 429, 429, 429], 'exactly the six a minute that the page shows')
  // Another signs in with a wrong password until it is banned.
  const answers = []
  for (let i = 0; i < 3; i++) {
    const challenge = await post('127.0.0.3', '/api/login/challenge', {})
    assert.equal(challenge.status, 200)
    answers.push((await post('127.0.0.3', '/api/login', { password: 'wrong', captchaId: challenge.data.id, captchaAnswer: 'ABCD2' })).status)
  }
  assert.deepEqual(answers.slice(0, 2), [401, 401])
  assert.notEqual(answers[2], 401, 'the third is refused before the password is looked at')

  const after = await view()
  const grown = (group, name) => after.stats[group][name].last24h - before.stats[group][name].last24h
  assert.equal(grown('received', 'issue'), 12)
  assert.equal(grown('accepted', 'issue'), 9)
  assert.equal(grown('rejected', 'ip'), 3)
  assert.equal(grown('rejected', 'ip-ban'), 1)
  assert.equal(after.utilization.issue.lastMinute - before.utilization.issue.lastMinute, 9, 'what was refused uses nothing')
  assert.equal(after.policy.ip.issue.minute, 6)
  assert.deepEqual(after.bans, { ipBan: { enabled: true, active: 1 }, globalPause: { enabled: true, seconds: 0 } })
  assert.ok(!JSON.stringify(after).includes('127.0.0.'), 'no address')
  // The file for the terminal is the same view.
  const file = JSON.parse(await readFile(join(settings, 'limits-status.json'), 'utf8'))
  for (const key of Object.keys(after)) assert.ok(key in file, key)
  assert.deepEqual(file.policy, after.policy)
  assert.deepEqual(Object.keys(file.utilization), Object.keys(after.utilization))
  assert.deepEqual(Object.keys(file.concurrency), Object.keys(after.concurrency))

  // The page, held to one answer so that both sides show the same moment.
  await page.route('**/captcha-settings/api/limits', route => route.fulfill({ json: after }))
  const nav = page.getByRole('navigation')
  await nav.getByRole('button', { name: 'Rate Limiting & Resource Protection', exact: true }).click()
  await page.getByRole('heading', { name: 'Protection status', exact: true }).waitFor()
  await page.locator('[data-limit="issue"]').waitFor()
  const row = selector => page.locator(selector + ' td').allTextContents()
  const terminal = execFileSync('python3', ['-c', `
import json, sys
sys.path.insert(0, sys.argv[1])
from manager import limits_status
class Ui:
    def write(self, text): print(text)
    warn = write
    def t(self, zh, en): return en
limits_status.render(Ui(), json.load(sys.stdin))
`, join(root, 'scripts')], { input: JSON.stringify({ writtenAt: new Date().toISOString(), ...after }), encoding: 'utf8', env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } })
  const told = (label) => {
    const line = terminal.split('\n').find(text => text.trim().startsWith(label + ': '))
    assert.ok(line, label + ' in the terminal:\n' + terminal)
    return line.slice(line.indexOf(': ') + 2)
  }
  const squeeze = text => text.replaceAll(' ', '')
  const used = item => [item.lastSecond + ' / ' + item.perSecond, item.lastMinute + ' / ' + item.perMinute]
  for (const [name, label] of [['issue', 'Challenge issuance'], ['regenerate', 'Challenge refresh'], ['verify', 'Verification'], ['login', 'Sign-in'], ['render', 'Rendering']]) {
    const cells = await row('[data-limit="' + name + '"]')
    assert.deepEqual(cells.slice(1, 3), used(after.utilization[name]), name)
    // The terminal lists the per-IP limits first, under the same names.
    assert.ok(terminal.split('\n').some(text => squeeze(text) === squeeze(label + ': ' + cells[1] + ' · ' + cells[2])), name + '\n' + terminal)
  }
  for (const [name, label] of [['native', 'Native images'], ['js', 'JS images'], ['slider', 'Local slider'], ['altcha', 'ALTCHA'], ['tianai', 'Tianai']]) {
    const gate = after.concurrency['resource:' + name]
    const cells = await row('[data-limit="' + name + '"]')
    assert.deepEqual(cells.slice(1), [...used(after.utilization.resources[name]), gate.active + ' / ' + gate.limit], name)
    assert.equal(squeeze(told(label)), squeeze(cells.slice(1).join(' · ')))
  }
  for (const [name, label] of [['turnstile', 'Cloudflare Turnstile'], ['hcaptcha', 'hCaptcha'], ['recaptcha', 'Google reCAPTCHA'], ['tencent', 'Tencent Cloud CAPTCHA'], ['geetest', 'GeeTest GT4']]) {
    const gate = after.concurrency['commercial:' + name]
    const cells = await row('[data-limit="' + name + '"]')
    assert.deepEqual(cells.slice(1), [...used(after.utilization.commercialVerify[name]), gate.active + ' / ' + gate.limit], name)
    assert.equal(squeeze(told(label)), squeeze(cells.slice(1).join(' · ')))
  }
  // Received and refused are two lists, each with its own total.
  const sum = (group, span) => String(Object.values(after.stats[group]).reduce((total, item) => total + item[span], 0))
  for (const group of ['received', 'rejected']) assert.deepEqual((await row('[data-counts="' + group + '"] [data-count="total"]')).slice(1), ['lastMinute', 'lastHour', 'last24h'].map(span => sum(group, span)), group)
  assert.equal(await page.locator('[data-counts="rejected"]').getByText(/received|All requests/).count(), 0)
  assert.equal(told('Received (1 min / 1 h / 24 h)'), ['lastMinute', 'lastHour', 'last24h'].map(span => sum('received', span)).join(' / '))
  assert.deepEqual((await row('[data-counts="rejected"] [data-count="ip"]')), ['Per-IP limit', '3', '3', '3'])
  assert.equal(told('per-IP limit'), '3 / 3 / 3')
  assert.deepEqual((await row('[data-counts="rejected"] [data-count="ip-ban"]')), ['IP ban', '1', '1', '1'])
  const facts = await page.locator('[data-limit-facts]').textContent()
  assert.match(facts, /Temporary IP banson · banned now: 1/)
  assert.match(facts, /Global sign-in pauseon · not triggered/)
  assert.equal(told('Temporary bans after failed sign-ins'), 'on, 1 sources now')

  // Both languages on a wide and on a narrow screen: nothing overflows, and
  // the Chinese page has no English code among its words.
  const chinese = await browser.newContext({ locale: 'zh-CN', storageState: { cookies: await context.cookies(), origins: [] } })
  const other = await chinese.newPage()
  await other.route('**/captcha-settings/api/limits', route => route.fulfill({ json: after }))
  // A runtime that belongs to another user, while no CAPTCHA uses Tianai.
  await other.route('**/captcha-settings/api/health', async (route) => {
    const answer = await (await route.fetch()).json()
    const at = Date.now()
    const commercial = {
      geetest: { browser: { state: 'no-answer-yet', at }, server: { state: 'reached', at }, interface: { state: 'unconfirmed' }, verified: { state: 'not-seen' }, fallback: { state: 'not-included' }, advice: 'bypass', lastProblem: { outcome: 'bypass', at } },
      turnstile: { browser: { state: 'answered', at }, server: { state: 'service-error', at }, interface: { state: 'service-error', at }, verified: { state: 'yes', at }, fallback: { state: 'active' }, advice: 'vendor', lastProblem: null }
    }
    await route.fulfill({ json: { ...answer, commercial, tianai: { state: 'disabled', support: { state: 'restricted', reason: 'not-in-policy' }, lastError: { code: 'runtime-wrong-owner', at: Date.now() }, recoveries: { attempts: 1, last: { at: Date.now(), ok: false, code: 'startup-exit' } } } } })
  })
  await other.goto(origin + '/captcha-settings/')
  const menu = other.getByRole('navigation')
  await menu.getByRole('button', { name: '限流与资源保护', exact: true }).click()
  await other.locator('[data-limit="issue"]').waitFor()
  await other.getByRole('heading', { name: '防护状态', exact: true }).waitFor()
  assert.match(await other.locator('[data-counts="received"]').textContent(), /^收到的请求.*全部请求/)
  assert.match(await other.locator('[data-counts="rejected"]').textContent(), /^已拒绝的请求.*单 IP 限制333.*全部拒绝/)
  assert.match(await other.locator('[data-limit-facts]').textContent(), /单 IP 临时封禁已启用 · 当前封禁 1 个来源/)
  const fits = async (page, name) => {
    for (const width of [1200, 390]) {
      await page.setViewportSize({ width, height: 1400 })
      const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)
      assert.ok(over <= 1, name + ' at ' + width + ' px: ' + over + ' px too wide')
      for (const table of await page.locator('.console-scroll').all()) assert.equal(await table.evaluate(el => el.scrollWidth <= el.clientWidth + 1), true, name + ': every column is visible')
      if (process.env.SHOTS) await page.screenshot({ path: join(process.env.SHOTS, name + '-' + width + '.png'), fullPage: true })
    }
    await page.setViewportSize({ width: 1200, height: 1400 })
  }
  await fits(page, 'limits-en')
  await fits(other, 'limits-zh')
  await menu.getByRole('button', { name: '人机验证', exact: true }).click()
  const notice = other.locator('[data-support]')
  await notice.waitFor()
  assert.equal(await notice.locator('.ant-alert-message, .ant-alert-title').first().textContent(), '天爱：登录未选用（当前登录验证码未使用天爱）')
  const list = other.locator('.plus-runtime-status').filter({ hasText: '最近启动' })
  // Until the answer about the runtime is there, the page shows what it was opened with.
  await list.getByText(/运行时属于其他用户/).waitFor()
  assert.match(await list.textContent(), /最近错误运行时属于其他用户，而不是服务的运行用户 · /)
  assert.match(await list.textContent(), /最近一次失败（Java 在启动过程中退出）/)
  assert.doesNotMatch(await list.textContent() + await notice.textContent(), /[a-z]+-[a-z]+/, 'no internal code among the words')
  for (const [width, columns] of [[1200, 2], [390, 1]]) {
    await other.setViewportSize({ width, height: 1400 })
    assert.deepEqual(await list.evaluate(el => [getComputedStyle(el).display, getComputedStyle(el).gridTemplateColumns.split(' ').length]), ['grid', columns])
  }
  await fits(other, 'tianai-zh')
  // Five facts and one next step for each commercial CAPTCHA in use. What
  // nobody has seen is grey: no green for an assumption.
  const diagnosis = other.locator('[data-captcha-diagnosis]')
  const shown = provider => diagnosis.locator('[data-provider="' + provider + '"]')
  assert.match(await shown('geetest').textContent(), /^极验四代验证码浏览器组件已下发，尚无结果.*服务器连接平台可连接.*核验接口无法确认.*真实通过启动以来没有备用验证未包含此平台最近问题容灾放行，未核验 · .*建议极验处于容灾放行状态/)
  assert.match(await shown('turnstile').textContent(), /核验接口返回服务错误.*真实通过有.*备用验证使用中建议平台返回服务错误/)
  assert.deepEqual(await shown('geetest').locator('.ant-tag-green').allTextContents(), ['可连接'])
  assert.doesNotMatch((await diagnosis.textContent()).replaceAll('electerm-captcha recover-captcha', ''), /[a-z]+-[a-z]+/, 'no internal code among the words')
  // The switch for the two that only tell whether they can be reached: it
  // needs the fallback itself, is asked about, and nothing is on before both.
  await nav.getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  const fallback = page.getByRole('switch', { name: 'Fallback to character CAPTCHA', exact: true })
  const reach = page.getByRole('switch', { name: 'Fallback for Tencent and GeeTest', exact: true })
  assert.deepEqual([await fallback.isChecked(), await reach.isChecked(), await reach.isDisabled()], [false, false, true])
  const agree = async (words) => {
    const dialog = page.getByRole('dialog')
    await dialog.getByText(words).last().waitFor()
    await dialog.getByRole('button', { name: 'Confirm', exact: true }).click()
    await dialog.waitFor({ state: 'hidden' })
  }
  await fallback.click()
  await agree(/Enable fallback\?/)
  await page.getByText(/Tencent and GeeTest are not included\./).waitFor()
  await reach.click()
  await agree(/Include Tencent and GeeTest\?/)
  await page.getByText(/Not noticed automatically: a widget that fails only in browsers/).waitFor()
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor({ timeout: 15000 })
  const policy = (await (await page.request.get(origin + '/captcha-settings/api/health')).json()).policy
  assert.deepEqual([policy.failover, policy.failoverReachability], [true, true])
  assert.deepEqual([await fallback.isChecked(), await reach.isChecked(), await reach.isDisabled()], [true, true, false])
})
