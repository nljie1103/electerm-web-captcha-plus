// The console's Tianai runtime section in a real browser: idle sleep and its
// timeout are saved and take effect, the status reflects a real start of the
// bundled Java runtime, and an unverifiable location shows Tianai as not
// supported without blocking the rest of the console.
import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { host } from './host.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
const password = 'tianai-runtime-browser-fixture'

async function serve(t, extra = {}, before = '') {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-tianai-console-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  const entry = JSON.stringify(new URL('../index.js', import.meta.url).href)
  await writeFile(join(dir, 'config.js'), `${before}const { createExtension } = await import(${entry})\nexport const extensions = [createExtension(process.env)]\n`)
  const child = fork(new URL('./serve.js', import.meta.url), [], {
    cwd: dir,
    env: {
      ...process.env,
      ELECTERM_WEB_DIR: host,
      NODE_ENV: 'production',
      HOST: '127.0.0.1',
      PUBLIC_ORIGIN: '',
      ENABLE_AUTH: '1',
      SERVER_PASS: password,
      HOME: join(dir, 'home'),
      DB_PATH: join(dir, 'db'),
      BASE_PATH: '/terminal',
      DISABLE_LOCAL_TERMINAL: '1',
      CAPTCHA_TYPE: 'none',
      CAPTCHA_SETTINGS_DIR: join(dir, 'private-settings'),
      ENABLE_EMAIL_2FA: '0',
      ENABLE_TOTP: '0',
      TIANAI_URL: '',
      TIANAI_TOKEN: '',
      TIANAI_ALLOW_SYSTEM_JAVA: '',
      ...extra
    },
    stdio: ['ignore', 'inherit', 'inherit', 'ipc']
  })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  return 'http://127.0.0.1:' + port + '/terminal'
}

async function openConsole(t, base) {
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1280, height: 900 } })
  await page.route(/^https?:\/\//, route => new URL(route.request().url()).origin === new URL(base).origin ? route.continue() : route.abort())
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const authorized = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await authorized
  await page.goto(base + '/captcha-settings/')
  await page.getByLabel('Electerm password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor({ timeout: 15000 })
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  const section = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Tianai runtime', exact: true }) })
  await section.waitFor()
  const field = name => section.locator('dt', { hasText: new RegExp('^' + name + '$') }).locator('xpath=following-sibling::dd[1]')
  const save = async () => {
    await page.getByRole('button', { name: 'Save settings', exact: true }).click()
    await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  }
  const settings = async () => (await (await page.request.get(base + '/captcha-settings/api')).json()).settings
  return { browser, page, section, field, save, settings }
}

test('Tianai runtime section: idle settings, real runtime status, Chinese labels', { timeout: 180000 }, async (t) => {
  const base = await serve(t)
  const { browser, page, section, field, save, settings } = await openConsole(t, base)
  await page.getByText('Tianai is not selected for login, so the service is not started.', { exact: true }).waitFor()
  await page.getByRole('combobox', { name: 'CAPTCHA providers', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('Tianai CAPTCHA', { exact: true }).click()
  await page.keyboard.press('Escape')
  await save()
  assert.match((await settings()).CAPTCHA_TYPE, /tianai/)
  await page.reload()
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  await section.waitFor()
  await field('Support').getByText('Supported', { exact: true }).waitFor()
  assert.match(await field('Java').innerText(), /^Java 21[.\d+]* · bundled · (x64|aarch64|arm64)$/)
  // Idle sleep on by default; every documented timeout is offered.
  const sleep = page.getByRole('switch', { name: 'Idle sleep', exact: true })
  const timeout = page.getByRole('combobox', { name: 'Idle time before sleep', exact: true })
  assert.equal(await sleep.getAttribute('aria-checked'), 'true')
  await timeout.click()
  const menu = page.locator('.ant-select-dropdown:visible')
  for (const m of ['5', '10', '15', '30', '60', '120']) await menu.getByText(m + ' minutes', { exact: true }).waitFor()
  await menu.getByText('30 minutes', { exact: true }).click()
  await save()
  assert.equal((await settings()).TIANAI_IDLE_MINUTES, '30')
  // Sleep off: the timeout is disabled and the console says the service stays up.
  await sleep.click()
  await page.getByText('Sleep off: the service stays running and is restarted automatically if it exits.', { exact: true }).waitFor()
  assert.equal(await timeout.isDisabled(), true)
  await save()
  assert.equal((await settings()).TIANAI_IDLE_SLEEP, '0')
  await sleep.click()
  assert.equal(await timeout.isDisabled(), false)
  await save()
  assert.equal((await settings()).TIANAI_IDLE_SLEEP, '1')
  // A login page asks for a Tianai challenge: the bundled Java really starts.
  const guest = await browser.newPage({ locale: 'en-US' })
  await guest.goto(base + '/')
  await guest.getByText('Click to verify', { exact: true }).click()
  await guest.frameLocator('iframe[title="Tianai CAPTCHA"]').locator('#tac-root').waitFor({ timeout: 60000 })
  await guest.close()
  await page.reload()
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  await section.getByText('Running', { exact: true }).waitFor({ timeout: 20000 })
  for (const name of ['Last start', 'Last ready', 'Last CAPTCHA generated', 'Last activity']) assert.notEqual((await field(name).innerText()).trim(), '—', name)
  assert.match(await field('Memory').innerText(), /^\d+ MiB$/)
  assert.equal((await field('Last error').innerText()).trim(), '—')
  assert.equal((await field('Recovery attempts').innerText()).trim(), '0')
  await page.setViewportSize({ width: 390, height: 844 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
  await page.getByRole('heading', { name: '天爱运行时', exact: true }).waitFor()
  await page.getByText('运行中', { exact: true }).first().waitFor()
  await page.getByRole('switch', { name: '空闲休眠', exact: true }).waitFor()
  assert.match(await page.locator('dt', { hasText: /^支持情况$/ }).locator('xpath=following-sibling::dd[1]').innerText(), /^支持$/)
})

test('Tianai in an unsupported location: it cannot be enabled, the console says why and other settings still save', { timeout: 120000 }, async (t) => {
  const base = await serve(t, { PLUS_DEPLOYMENT_DIR: '/nonexistent/captcha-plus-location-check' })
  const { page, section, field, save, settings } = await openConsole(t, base)
  await field('Support').getByText('Environment not verified', { exact: true }).waitFor({ timeout: 20000 })
  // Choosing Tianai explains at once why it cannot be used here.
  await page.getByRole('combobox', { name: 'CAPTCHA providers', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('Tianai CAPTCHA', { exact: true }).click()
  await page.keyboard.press('Escape')
  await page.locator('.ant-alert').filter({ hasText: /^Whether this deployment directory supports the built-in Tianai cannot be determined/ }).waitFor()
  assert.equal(await page.getByText('The Tianai runtime cannot be used', { exact: true }).count(), 0)
  // Saving with Tianai is refused with that reason, and nothing is enabled.
  const refused = page.waitForResponse(r => r.url().endsWith('/captcha-settings/api/save'))
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  assert.equal((await refused).status(), 422)
  await page.getByText(/^The built-in Tianai cannot be used in this deployment directory \(see Tianai runtime below\)/).first().waitFor()
  assert.doesNotMatch((await settings()).CAPTCHA_TYPE || '', /tianai/)
  // Without Tianai, an unrelated change is saved and takes effect.
  await page.reload()
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  await section.waitFor()
  await page.getByRole('heading', { name: 'Availability and fallback', exact: true }).waitFor()
  await page.getByRole('switch', { name: 'Idle sleep', exact: true }).click()
  await save()
  const saved = await settings()
  assert.equal(saved.TIANAI_IDLE_SLEEP, '0')
  assert.doesNotMatch(saved.CAPTCHA_TYPE || '', /tianai/)
})

// This process believes that BaoTa is installed and that the deployment is in
// a directory whose permissions the panel resets.
const panel = `import fs from 'node:fs'
import { syncBuiltinESMExports } from 'node:module'
const place = '/www/server/panel/data/compose/example'
const { statSync, realpathSync } = fs
fs.statSync = (path, ...more) => path === '/www/server/panel/class/jobs.py' ? { isFile: () => true } : statSync(path, ...more)
fs.realpathSync = Object.assign((path, ...more) => path === place ? place : realpathSync(path, ...more), realpathSync)
syncBuiltinESMExports()
`

test('Tianai in a directory the panel resets: information, nothing to repair, the same words as in the terminal', { timeout: 120000 }, async (t) => {
  const base = await serve(t, { PLUS_DEPLOYMENT_DIR: '/www/server/panel/data/compose/example' }, panel)
  const { page, section } = await openConsole(t, base)
  const notice = section.locator('.ant-alert')
  await notice.filter({ hasText: 'Not supported in this deployment directory; skipped' }).waitFor({ timeout: 20000 })
  assert.match(await notice.getAttribute('class'), /ant-alert-info/)
  const text = await section.innerText()
  assert.match(text, /No repair is needed\./)
  // Nothing of a service that is not there: no idle time, no history, no fault.
  assert.equal(await section.getByRole('switch').count(), 0)
  assert.equal(await section.locator('dt').count(), 0)
  assert.doesNotMatch(text, /Install or Repair|missing|damaged|Idle sleep|electerm-captcha/i)
  // Chosen all the same, it is said at once what is wrong with that.
  await page.getByRole('combobox', { name: 'CAPTCHA providers', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('Tianai CAPTCHA', { exact: true }).click()
  await page.keyboard.press('Escape')
  await page.locator('.ant-alert-warning').filter({ hasText: /^The built-in Tianai is not supported in this deployment directory.*Choose another CAPTCHA; the others are not affected\.$/s }).waitFor()
  await page.reload()
  await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
  await page.locator('h3', { hasText: '部署位置' }).waitFor({ state: 'attached' })
  for (const words of ['当前部署目录不支持内置天爱，已跳过，无需修复。', '可能导致内置 Java 无法运行。其他验证码不受此限制。']) {
    assert.ok((await page.locator('body').textContent()).includes(words), words)
  }
})
