import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { Secret, TOTP } from 'otpauth'
import { openMailbox } from './mailbox.js'
import { host } from './host.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')

// The sandboxed test frame runs out of process. After Playwright's automatic
// scroll, Chromium can still route a click to the <iframe> element instead of
// into the frame. Only a click the frame never received is sent again.
async function clickInFrame(page, locator) {
  await locator.scrollIntoViewIfNeeded()
  const target = await locator.elementHandle()
  await target.evaluate((element) => {
    element.addEventListener('pointerdown', () => {
      element.dataset.pointer = '1'
    }, { once: true })
  })
  for (let attempt = 0; attempt < 10; attempt++) {
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await target.click()
    await page.waitForTimeout(100)
    // The frame may be gone: the click arrived and ended the test.
    if (await target.evaluate(element => element.dataset.pointer === '1').catch(() => true)) return
  }
  throw new Error('No click reached the frame')
}

for (const type of ['image', 'slider', 'image,altcha']) {
  test(type + ' CAPTCHA, email and TOTP in the production login page', { timeout: 60000 }, async (t) => {
    const dir = await mkdtemp(join(tmpdir(), 'electerm-login-'))
    t.after(() => rm(dir, { recursive: true, force: true }))
    for (const name of ['dist', 'package.json', 'node_modules']) {
      await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
    }
    await mkdir(join(dir, 'home'), { mode: 0o700 })
    await mkdir(join(dir, 'db'), { mode: 0o700 })
    const mail = await openMailbox(dir)
    t.after(mail.close)
    // Capture the generated image answer inside the isolated server. The email
    // code comes from a real message received by the local TLS SMTP fixture.
    const entry = JSON.stringify(new URL('../index.js', import.meta.url).href)
    const renderer = JSON.stringify(new URL('../login/legacy-captcha.js', import.meta.url).href)
    await writeFile(join(dir, 'config.js'), `
      import { createExtension } from ${entry}
      import { makeCaptcha } from ${renderer}
      export const extensions = [createExtension(process.env, {
        async captchaFactory (type) {
          const captcha = await makeCaptcha(type)
          process.send({ answer: captcha.answer })
          return captcha
        }
      })]
    `)
    const secret = new Secret({ size: 20 })
    const password = 'browser-test-password'
    const child = fork(new URL('./serve.js', import.meta.url), [], {
      cwd: dir,
      env: {
        ...process.env,
        ELECTERM_WEB_DIR: host,
        HOME: join(dir, 'home'),
        DB_PATH: join(dir, 'db'),
        NODE_ENV: 'production',
        HOST: '127.0.0.1',
        PUBLIC_ORIGIN: '',
        ENABLE_AUTH: '1',
        SERVER_PASS: password,
        BASE_PATH: '/terminal',
        DISABLE_LOCAL_TERMINAL: '1',
        CAPTCHA_TYPE: type,
        ENABLE_EMAIL_2FA: '1',
        SMTP_HOST: '127.0.0.1',
        SMTP_PORT: String(mail.port),
        SMTP_USER: '',
        SMTP_PASS: '',
        NODE_EXTRA_CA_CERTS: mail.cert,
        SMTP_FROM: 'test@example.invalid',
        AUTH_EMAIL: 'recipient@example.invalid',
        ENABLE_TOTP: '1',
        TOTP_SECRET: secret.base32
      },
      stdio: ['ignore', 'inherit', 'inherit', 'ipc']
    })
    t.after(async () => {
      if (child.exitCode !== null || child.signalCode) return
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    })
    const values = {}
    child.on('message', msg => Object.assign(values, msg))
    const [{ port }] = await Promise.race([
      once(child, 'message'),
      once(child, 'exit').then(([code]) => { throw new Error('Server exited: ' + code) })
    ])
    const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
    t.after(() => browser.close())
    const page = await browser.newPage({ locale: 'en-US', viewport: { width: type === 'slider' ? 390 : 1200, height: 860 } })
    const origin = 'http://127.0.0.1:' + port
    const base = origin + '/terminal'
    await page.route(/^https?:\/\//, (route) => {
      return new URL(route.request().url()).origin === origin ? route.continue() : route.abort()
    })
    await page.goto(base + '/')
    // Password manager-style DOM autofill must be read at submit time.
    await page.getByLabel('Password', { exact: true }).evaluate((element, value) => {
      element.value = value
    }, password)
    if (type.startsWith('image')) {
      const input = page.getByRole('textbox', { name: 'Enter the characters in the image' })
      await input.waitFor()
      await input.fill(values.answer)
      assert.equal(await page.getByRole('button', { name: 'Sign in', exact: true }).isDisabled(), true)
      assert.equal(await page.getByRole('button', { name: 'Refresh verification', exact: true }).count(), 0)
      await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
      if (type.includes('altcha')) {
        await page.getByText('Verification successful', { exact: true }).first().waitFor()
        const widget = page.locator('altcha-widget')
        await widget.waitFor()
        await widget.getByRole('checkbox').click({ timeout: 10000 })
        await page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor({ timeout: 20000 })
      }
    } else {
      const slider = page.getByRole('slider', { name: 'Slide the puzzle piece into the gap' })
      await page.getByText('Click to verify', { exact: true }).click()
      await slider.waitFor()
      const piece = page.getByTestId('slider-piece')
      const box = await piece.boundingBox()
      assert.ok(box && box.width > 0)
      const original = await slider.inputValue()
      assert.equal(original, '0')
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
      await page.mouse.down()
      await page.mouse.move(box.x + box.width / 2 + values.answer * box.width / 44, box.y + box.height / 2, { steps: 20 })
      await page.mouse.up()
      assert.ok(Math.abs(Number(await slider.inputValue()) - values.answer) <= 2)
      await page.getByRole('button', { name: 'Verify slider', exact: true }).click()
      await page.getByText('Verification successful', { exact: true }).waitFor()
    }
    const signIn = page.getByRole('button', { name: 'Sign in', exact: true })
    await signIn.click()
    const email = page.getByLabel('Email verification code')
    await email.waitFor()
    assert.equal(mail.inbox.recipient, 'recipient@example.invalid')
    await email.fill(mail.inbox.code)
    assert.equal((await page.request.get(base + '/api/get-constants')).status(), 401)
    assert.equal((await page.context().cookies()).some(c => c.name === 'electerm_session'), false)
    await page.getByLabel(/^(Authenticator code|Authenticator or recovery code)$/).fill(new TOTP({ secret }).generate())
    const authorized = page.waitForResponse(res => res.url() === base + '/api/get-constants' && res.status() === 200)
    await signIn.click()
    await authorized
    const cookie = (await page.context().cookies()).find(c => c.name === 'electerm_session')
    assert.ok(cookie.httpOnly)
    assert.equal(cookie.path, '/terminal')
  })
}

// An unavailable Tianai service, confirmed by the health monitor, is served
// by an independent character challenge in its own slot; the configured
// character CAPTCHA stays required beside it.
test('failover replaces only the unavailable slot on the production login page', { timeout: 90000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-failover-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) {
    await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  }
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  const entry = JSON.stringify(new URL('../index.js', import.meta.url).href)
  const renderer = JSON.stringify(new URL('../login/legacy-captcha.js', import.meta.url).href)
  const errors = JSON.stringify(new URL('../captcha/errors.js', import.meta.url).href)
  // The Tianai stand-in is down: every probe and generation fails as a
  // network outage. Answers are reported to the test over IPC.
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${entry}
    import { makeCaptcha } from ${renderer}
    import { ProviderUnavailable } from ${errors}
    let probes = 0
    export const extensions = [createExtension(process.env, {
      async captchaFactory (type) {
        const captcha = await makeCaptcha(type)
        process.send({ answer: captcha.answer })
        return captcha
      },
      fallbackRenderers: {
        async native () {
          const captcha = await makeCaptcha('image')
          process.send({ fallback: captcha.answer })
          return captcha
        },
        async js () { throw new Error('not expected') }
      },
      tianaiProvider: {
        async probe () {
          process.send({ probes: ++probes })
          return { result: 'unavailable', code: 'network' }
        },
        async generate () { throw new ProviderUnavailable('tianai', 'network') },
        async verify () { throw new ProviderUnavailable('tianai', 'network') },
        sleeping: () => false
      }
    })]
  `)
  const password = 'failover-browser-password'
  const child = fork(new URL('./serve.js', import.meta.url), [], {
    cwd: dir,
    env: {
      ...process.env,
      ELECTERM_WEB_DIR: host,
      HOME: join(dir, 'home'),
      DB_PATH: join(dir, 'db'),
      NODE_ENV: 'production',
      HOST: '127.0.0.1',
      PUBLIC_ORIGIN: '',
      ENABLE_AUTH: '1',
      SERVER_PASS: password,
      BASE_PATH: '/terminal',
      DISABLE_LOCAL_TERMINAL: '1',
      CAPTCHA_TYPE: 'image,tianai',
      TIANAI_TYPE: 'SLIDER',
      TIANAI_URL: '',
      TIANAI_TOKEN: '',
      CAPTCHA_FAILOVER: '1',
      CAPTCHA_FAILURE_THRESHOLD: '2',
      CAPTCHA_HEALTH_INTERVAL_SECONDS: '15',
      ENABLE_EMAIL_2FA: '0',
      ENABLE_TOTP: '0'
    },
    stdio: ['ignore', 'inherit', 'inherit', 'ipc']
  })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const values = {}
  let confirmed
  const outage = new Promise((resolve) => {
    confirmed = resolve
  })
  child.on('message', (msg) => {
    Object.assign(values, msg)
    if (msg.probes >= 2) confirmed()
  })
  // Probe reports can arrive before the server announces its port.
  const port = await new Promise((resolve, reject) => {
    child.on('message', msg => msg.port && resolve(msg.port))
    child.once('exit', code => reject(new Error('Server exited: ' + code)))
  })
  // Two consecutive failed probes (15 seconds apart) confirm the outage.
  await Promise.race([outage, new Promise((resolve, reject) => setTimeout(() => reject(new Error('no second probe')), 40000))])
  await new Promise(resolve => setTimeout(resolve, 300))
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1200, height: 900 } })
  const origin = 'http://127.0.0.1:' + port
  const base = origin + '/terminal'
  await page.route(/^https?:\/\//, (route) => {
    return new URL(route.request().url()).origin === origin ? route.continue() : route.abort()
  })
  await page.goto(base + '/')
  await page.getByText('A verification service is temporarily unavailable. An alternative verification method is being used.', { exact: true }).waitFor()
  await page.getByText('Fallback character CAPTCHA (instead of Tianai CAPTCHA)', { exact: true }).waitFor()
  const inputs = page.getByRole('textbox', { name: 'Enter the characters in the image' })
  assert.equal(await inputs.count(), 2)
  await page.getByLabel('Password', { exact: true }).fill(password)
  const buttons = page.getByRole('button', { name: 'Verify characters', exact: true })
  // Slots render in policy order: the configured character CAPTCHA, then
  // the fallback. The configured answer does not open the fallback slot.
  await inputs.nth(1).fill(values.answer)
  await buttons.nth(1).click()
  await page.getByText('This verification failed or expired', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Sign in', exact: true }).isDisabled(), true)
  assert.equal(await inputs.count(), 1)
  // Each slot with its own answer: the fallback again after a retry.
  await inputs.first().fill(values.answer)
  await buttons.first().click()
  await page.getByText('Complete every CAPTCHA · 1/2', { exact: true }).waitFor()
  delete values.fallback
  await page.getByText('Retry this CAPTCHA', { exact: true }).click()
  await inputs.first().waitFor()
  assert.equal(await inputs.count(), 1)
  await expectValue(() => values.fallback)
  await inputs.first().fill(values.fallback)
  await buttons.first().click()
  await page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor()
  const authorized = page.waitForResponse(res => res.url() === base + '/api/get-constants' && res.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await authorized
})

async function expectValue(read, ms = 10000) {
  const end = Date.now() + ms
  while (!read()) {
    if (Date.now() > end) throw new Error('value not received')
    await new Promise(resolve => setTimeout(resolve, 50))
  }
}

test('native host session opens visual settings, saves multiple providers and activates without restart', { timeout: 120000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-captcha-settings-browser-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  const mail = await openMailbox(dir, { allowTest: true })
  t.after(mail.close)
  const entry = JSON.stringify(new URL('../index.js', import.meta.url).href)
  const renderer = JSON.stringify(new URL('../login/legacy-captcha.js', import.meta.url).href)
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${entry}
    import { makeCaptcha } from ${renderer}
    export const extensions=[createExtension(process.env,{
      async captchaFactory(type){const c=await makeCaptcha(type);process.send({answer:c.answer});return c}
    })]
  `)
  const password = 'visual-settings-browser-fixture'
  let child
  const values = {}
  async function stop() {
    if (!child || child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  }
  t.after(stop)
  async function start() {
    child = fork(new URL('./serve.js', import.meta.url), [], {cwd: dir, env: {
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
      SMTP_HOST: '127.0.0.1',
      SMTP_PORT: String(mail.port),
      SMTP_USER: '',
      SMTP_PASS: '',
      SMTP_FROM: 'test@example.invalid',
      AUTH_EMAIL: 'recipient@example.invalid',
      NODE_EXTRA_CA_CERTS: mail.cert
    }, stdio: ['ignore', 'inherit', 'inherit', 'ipc']})
    child.on('message', m => Object.assign(values, m))
    const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
      throw new Error('Host exited ' + code)
    })])
    return 'http://127.0.0.1:' + port + '/terminal'
  }
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1280, height: 900 } })
  const navigate = async (name) => {
    await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name, exact: true }).click()
  }
  const confirm = async () => {
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  }
  let base = await start()
  await page.route(/^https?:\/\//, route => new URL(route.request().url()).origin === new URL(base).origin ? route.continue() : route.abort())
  assert.equal((await page.request.get(base + '/captcha-settings/')).status(), 401)
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const authorized = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  const constants = await (await authorized).json()
  if (process.env.EXPECT_SETTINGS_LINK === '1') {
    assert.deepEqual(constants.settingsLinks, [{ id: 'captcha-plus', title: { en: 'Login Security', zh: '登录安全' }, path: '/captcha-settings/' }])
    await page.waitForFunction(() => window.store?.configLoaded && window.store?.logined)
    await page.locator('.sidebar-bar .anticon-setting').click()
    const link = page.locator('nav.preferences-nav').getByRole('link', { name: /^(Login Security|登录安全)$/ })
    await link.waitFor()
    assert.equal(await link.getAttribute('target'), '_blank')
    assert.equal(await link.evaluate(el => el.href), base + '/captcha-settings/')
    const opened = page.waitForEvent('popup')
    await link.click()
    const popup = await opened
    await popup.getByRole('heading', { name: 'Login security', exact: true }).waitFor({ timeout: 15000 })
    assert.equal(popup.url(), base + '/captcha-settings/')
    assert.equal(page.url(), base + '/')
    assert.ok(await page.evaluate(() => window.store.logined))
    await popup.close()
    console.log('PASS native Settings sidebar, same-session popup and BASE_PATH')
  } else if (process.env.EXPECT_SETTINGS_LINK === '0') {
    assert.equal(constants.settingsLinks, undefined)
    console.log('PASS legacy host ignores settings metadata')
  }
  await page.goto(base + '/captcha-settings/')
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor({ timeout: 15000 })
  await page.locator('.console-metric').first().waitFor()
  assert.equal(await page.locator('.console-metric').count(), 4)
  await navigate('Deployment')
  assert.equal(await page.getByRole('textbox', { name: 'SERVER_PASS', exact: true }).inputValue(), 'Configured (hidden)')
  assert.equal(await page.getByRole('textbox', { name: 'CAPTCHA_SETTINGS_DIR', exact: true }).inputValue(), 'Configured (hidden)')
  assert.equal(await page.getByRole('textbox', { name: 'SERVER_PASS', exact: true }).getAttribute('readonly'), '')
  await page.getByText('Host administrator login password. Hidden by default; view after password verification.', { exact: true }).waitFor()
  assert.equal(await page.locator('section').filter({ has: page.getByRole('heading', { name: 'Host settings', exact: true }) }).locator('.plus-security-field-meta').count(), 14)
  await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
  await page.getByText('宿主管理员登录密码，默认隐藏，验证密码后可查看。', { exact: true }).waitFor()
  await page.getByRole('button', { name: '切换英文', exact: true }).click()

  const adminCredential = page.getByLabel('Current Electerm password', { exact: true })
  const viewDir = page.getByRole('button', { name: 'View CAPTCHA_SETTINGS_DIR', exact: true })
  assert.equal(await viewDir.isDisabled(), true)
  await adminCredential.fill('incorrect-fixture')
  await viewDir.click()
  await page.getByText('Incorrect administrator password. Please try again.', { exact: true }).waitFor()
  await adminCredential.fill(password)
  await viewDir.click()
  await page.getByRole('button', { name: 'Hide CAPTCHA_SETTINGS_DIR', exact: true }).waitFor()
  assert.equal(await page.getByRole('textbox', { name: 'CAPTCHA_SETTINGS_DIR', exact: true }).inputValue(), join(dir, 'private-settings'))
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write'], { origin: new URL(base).origin })
  await page.getByRole('button', { name: 'Copy CAPTCHA_SETTINGS_DIR', exact: true }).click()
  await page.getByText('Copied. Clear your clipboard when finished.', { exact: true }).waitFor()
  assert.equal(await page.evaluate(() => navigator.clipboard.readText()), join(dir, 'private-settings'))
  await page.evaluate(() => navigator.clipboard.writeText(''))
  await page.getByRole('button', { name: 'Hide CAPTCHA_SETTINGS_DIR', exact: true }).click()
  assert.equal(await page.getByRole('textbox', { name: 'CAPTCHA_SETTINGS_DIR', exact: true }).inputValue(), 'Configured (hidden)')
  await viewDir.click()
  await page.getByRole('button', { name: 'Hide CAPTCHA_SETTINGS_DIR', exact: true }).waitFor()
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await viewDir.waitFor()
  assert.equal(await page.getByRole('textbox', { name: 'CAPTCHA_SETTINGS_DIR', exact: true }).inputValue(), 'Configured (hidden)')
  await viewDir.click()
  await page.getByRole('button', { name: 'Hide CAPTCHA_SETTINGS_DIR', exact: true }).waitFor()
  await viewDir.waitFor({ timeout: 35000 })
  assert.equal(await page.getByRole('textbox', { name: 'CAPTCHA_SETTINGS_DIR', exact: true }).inputValue(), 'Configured (hidden)')
  assert.equal(await page.getByRole('button', { name: 'Copy CAPTCHA_SETTINGS_DIR', exact: true }).count(), 0)
  await adminCredential.fill('')
  console.log('PASS individual field, incorrect password, clipboard, manual hide, blur and 30-second timeout')
  // Multiple independent drafts must remain saveable on the same page.
  await navigate('Access protection')
  const repeatedSave = page.getByRole('button', { name: 'Save settings', exact: true })
  const ban = page.getByRole('switch', { name: 'IP temporary ban', exact: true })
  const initialRevision = (await (await page.request.get(base + '/captcha-settings/api')).json()).revision
  const initialBan = await ban.getAttribute('aria-checked')
  for (let i = 1; i <= 2; i++) {
    await ban.click()
    assert.equal(await repeatedSave.isEnabled(), true)
    await repeatedSave.click()
    assert.equal(await adminCredential.evaluate(el => document.activeElement === el), true)
    await adminCredential.fill(password)
    const result = page.waitForResponse(r => r.url() === base + '/captcha-settings/api/save' && r.request().method() === 'POST')
    if (i === 2) await adminCredential.press('Enter')
    else await repeatedSave.click()
    const response = await result
    assert.equal(response.status(), 200)
    assert.equal((await response.json()).revision, initialRevision + i)
    await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
    assert.equal(await adminCredential.inputValue(), '')
    assert.equal(await repeatedSave.isDisabled(), true)
  }
  assert.equal(await ban.getAttribute('aria-checked'), initialBan)
  console.log('PASS consecutive saves with new revisions and no page refresh')

  await navigate('CAPTCHA')
  const providerSelect = page.getByRole('combobox', { name: 'CAPTCHA providers', exact: true })
  await providerSelect.click()
  await page.locator('.ant-select-dropdown:visible').getByText('Character CAPTCHA', { exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('ALTCHA proof of work', { exact: true }).click()
  await page.keyboard.press('Escape')
  await page.getByText('Enter your current login password below to save all changes.', { exact: true }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Save settings', exact: true }).isEnabled(), true)
  const credential = page.getByLabel('Current Electerm password', { exact: true })
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  assert.equal(await credential.evaluate(el => document.activeElement === el), true)
  await credential.fill(password)
  await navigate('Access protection')
  assert.equal(await credential.inputValue(), password)
  await page.getByRole('switch', { name: 'IP temporary ban', exact: true }).click()
  await navigate('CAPTCHA')
  assert.equal(await credential.inputValue(), password)
  assert.match(await page.locator('.ant-select').first().innerText(), /Character CAPTCHA/)
  await page.locator('.ant-collapse-header').filter({ hasText: 'GeeTest GT4' }).click()
  await page.locator('#plus-GEETEST_ID').fill('fixture-provider-id')
  await page.locator('#plus-GEETEST_KEY').fill('fixture-provider-secret')
  await navigate('Overview')
  assert.equal(await credential.inputValue(), password)
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor({ timeout: 15000 })
  const newPolicy = await (await page.request.get(base + '/captcha-settings/api')).json()
  assert.equal(newPolicy.settings.CAPTCHA_TYPE, 'image,altcha')
  assert.equal(newPolicy.settings.ENABLE_LOGIN_IP_BAN, '1')
  assert.equal(newPolicy.settings.GEETEST_ID, 'fixture-provider-id')
  assert.equal(newPolicy.configuredSecrets.GEETEST_KEY, true)
  assert.equal(await credential.inputValue(), '')
  assert.equal(newPolicy.restartRequired, false)
  await navigate('CAPTCHA')
  await credential.fill(password)
  const viewProvider = page.getByRole('button', { name: 'View GEETEST_KEY', exact: true })
  if (!await viewProvider.isVisible()) await page.locator('.ant-collapse-header').filter({ hasText: 'GeeTest GT4' }).click()
  await viewProvider.click()
  const shown = page.getByRole('textbox', { name: 'CAPTCHA secret (revealed)', exact: true })
  await shown.waitFor()
  assert.equal(await shown.inputValue(), 'fixture-provider-secret')
  await navigate('Overview')
  assert.equal(await shown.count(), 0)
  await navigate('CAPTCHA')
  console.log('PASS individual saved provider credential and cross-section hiding')
  await page.getByRole('combobox', { name: 'Provider to test', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('ALTCHA proof of work', { exact: true }).click()
  await page.getByRole('button', { name: 'Test saved CAPTCHA', exact: true }).click()
  const nativeFrame = page.locator('.plus-security-captcha-test')
  await nativeFrame.locator('altcha-widget').getByRole('checkbox').click({ timeout: 15000 })
  await nativeFrame.getByRole('button', { name: 'Verify provider response', exact: true }).click({ timeout: 20000 })
  await nativeFrame.getByText(/Server verification passed, configuration revision /).waitFor()
  await page.getByRole('button', { name: 'Cancel test', exact: true }).click()
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await navigate('Two-factor authentication')
  await page.getByRole('button', { name: 'Send SMTP test email', exact: true }).click()
  await confirm()
  await page.getByText('SMTP accepted the message. Confirm delivery in your inbox.', { exact: true }).waitFor()
  assert.equal(mail.inbox.testReceived, true)
  await page.getByRole('button', { name: 'Generate enrollment QR code', exact: true }).click()
  await page.getByText('1. Scan the QR code', { exact: true }).waitFor()
  const enrollmentName = page.getByTestId('totp-enrollment-name')
  const firstName = await enrollmentName.textContent()
  assert.match(firstName, /^127\.0\.0\.1:Administrator-[a-f0-9]{16}$/)
  await page.getByLabel('Six-digit authenticator code', { exact: true }).fill('123456')
  assert.equal(await enrollmentName.textContent(), firstName)
  await page.getByRole('button', { name: 'Regenerate QR code', exact: true }).click()
  await page.waitForFunction(name => document.querySelector('[data-testid="totp-enrollment-name"]')?.textContent !== name, firstName)
  assert.match(await enrollmentName.textContent(), /^127\.0\.0\.1:Administrator-[a-f0-9]{16}$/)

  await page.getByRole('button', { name: 'Discard changes', exact: true }).click()
  await confirm()
  await navigate('Audit & recovery')
  await page.getByRole('button', { name: 'Recent security audit', exact: true }).click()
  await page.locator('.plus-security-audit').getByText(/settings-save/).first().waitFor()
  await page.getByRole('button', { name: 'Restore previous', exact: true }).click()
  await confirm()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  await navigate('CAPTCHA')
  const chooseProvider = async (name) => {
    await page.getByRole('combobox', { name: 'CAPTCHA providers', exact: true }).click()
    await page.locator('.ant-select-dropdown:visible').getByText(name, { exact: true }).click()
    await page.keyboard.press('Escape')
  }
  const saveSettings = async () => {
    await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
    await page.getByRole('button', { name: 'Save settings', exact: true }).click()
    await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  }
  await chooseProvider('Character CAPTCHA')
  await chooseProvider('ALTCHA proof of work')
  await saveSettings()
  assert.equal((await (await page.request.get(base + '/captcha-settings/api')).json()).restartRequired, false)
  assert.equal((await page.request.get(base + '/api/get-constants')).status(), 200)
  await page.context().clearCookies()
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const characterInput = page.getByRole('textbox', { name: 'Enter the characters in the image' })
  await characterInput.waitFor()
  assert.equal(typeof values.answer, 'string')
  await characterInput.fill(values.answer)
  await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
  await page.getByText('Complete every CAPTCHA · 1/2', { exact: true }).waitFor()
  await page.locator('altcha-widget').getByRole('checkbox').click()
  await page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor({ timeout: 20000 })
  const done = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await done
  await page.goto(base + '/captcha-settings/')
  await page.getByRole('heading', { name: 'Login security', exact: true }).waitFor()
  await navigate('Access protection')
  await page.getByRole('switch', { name: 'IP temporary ban', exact: true }).click()
  await page.getByRole('switch', { name: 'Global login pause', exact: true }).click()
  await navigate('CAPTCHA')
  await chooseProvider('Character CAPTCHA')
  await chooseProvider('Tianai CAPTCHA')
  await page.getByRole('checkbox', { name: 'Rotation', exact: true }).check()
  await page.getByRole('checkbox', { name: 'Word click', exact: true }).check()
  await page.getByRole('checkbox', { name: 'Slider puzzle', exact: true }).uncheck()
  assert.equal(await page.getByRole('checkbox', { name: 'Rotation', exact: true }).isChecked(), true)
  await page.getByRole('checkbox', { name: 'Slider puzzle', exact: true }).check()
  await page.getByRole('checkbox', { name: 'Rotation', exact: true }).uncheck()
  await page.getByRole('checkbox', { name: 'Word click', exact: true }).uncheck()
  await saveSettings()
  const saved = await (await page.request.get(base + '/captcha-settings/api')).json()
  assert.equal(saved.settings.ENABLE_LOGIN_IP_BAN, '1')
  assert.equal(saved.settings.ENABLE_LOGIN_GLOBAL_PAUSE, '1')
  assert.equal(saved.tianaiMode, 'managed')
  assert.equal(saved.restartRequired, false)
  // Responsive navigation, theme persistence, language and layout.
  await navigate('Overview')
  await page.getByRole('button', { name: 'Switch to dark theme', exact: true }).click()
  await page.waitForFunction(() => document.documentElement.dataset.theme === 'dark')
  await page.setViewportSize({ width: 390, height: 844 })
  await navigate('CAPTCHA')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  await navigate('Two-factor authentication')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  await page.getByRole('button', { name: 'Switch to Chinese', exact: true }).click()
  await page.getByRole('heading', { name: '二次验证', exact: true }).waitFor()
  await page.reload()
  await page.getByRole('heading', { name: '登录安全', exact: true }).waitFor()
  assert.equal(await page.evaluate(() => document.documentElement.dataset.theme), 'dark')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  const guest = await browser.newPage({ locale: 'en-US', viewport: { width: 390, height: 844 } })
  try {
    await guest.goto(base + '/')
    const waiting = guest.getByText('Click to verify', { exact: true })
    await waiting.waitFor()
    const input = guest.getByLabel('Password', { exact: true })
    const arrow = guest.getByRole('button', { name: 'Sign in', exact: true })
    const a = await arrow.boundingBox(), p = await input.boundingBox()
    assert.ok(a && p && a.x > p.x && Math.abs(a.y - p.y) < 10)
    assert.equal(await arrow.isDisabled(), true)
    await waiting.click()
    const puzzle = guest.frameLocator('iframe[title="Tianai CAPTCHA"]')
    await puzzle.locator('#tac-root').waitFor({ timeout: 15000 })
    await guest.locator('altcha-widget').getByRole('checkbox').click()
    await guest.getByText('Complete every CAPTCHA · 1/2', { exact: true }).waitFor()
    assert.equal(await arrow.isDisabled(), true)
  } finally { await guest.close() }
})

test('TOTP QR names are unique per draft and stable during editing on HTTP', { timeout: 30000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-totp-label-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions=[createExtension()]')
  const password = 'totp-label-fixture-password'
  const child = fork(new URL('./serve.js', import.meta.url), [], {cwd: dir, env: {
    ...process.env,
    ELECTERM_WEB_DIR: host,
    NODE_ENV: 'production',
    HOST: '127.0.0.1',
    PUBLIC_ORIGIN: '',
    ENABLE_AUTH: '1',
    SERVER_PASS: password,
    HOME: join(dir, 'home'),
    DB_PATH: join(dir, 'db'),
    CAPTCHA_SETTINGS_DIR: join(dir, 'private-settings'),
    BASE_PATH: '/terminal',
    DISABLE_LOCAL_TERMINAL: '1',
    CAPTCHA_TYPE: 'none',
    ENABLE_EMAIL_2FA: '0',
    ENABLE_TOTP: '0'
  }, stdio: ['ignore', 'inherit', 'inherit', 'ipc']})
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  const base = 'http://127.0.0.1:' + port + '/terminal'
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US' })
  await page.route(/^https?:\/\//, route => new URL(route.request().url()).origin === new URL(base).origin ? route.continue() : route.abort())
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const authorized = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await authorized
  await page.goto(base + '/captcha-settings/')
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'Two-factor authentication', exact: true }).click()
  await page.getByRole('switch', { name: 'Enable two-factor authentication', exact: true }).click()
  await page.getByRole('switch', { name: 'Authenticator (TOTP)', exact: true }).click()
  await page.getByRole('button', { name: 'Generate enrollment QR code', exact: true }).click()
  const name = page.getByTestId('totp-enrollment-name')
  await name.waitFor()
  const first = await name.textContent()
  assert.match(first, /^127\.0\.0\.1:Administrator-[a-f0-9]{16}$/)
  const qr = page.locator('.plus-security-qr canvas')
  const firstQR = await qr.evaluate(el => el.toDataURL())
  await page.getByLabel('Six-digit authenticator code', { exact: true }).fill('123456')
  assert.equal(await name.textContent(), first)
  assert.equal(await qr.evaluate(el => el.toDataURL()), firstQR)
  await page.getByRole('button', { name: 'Regenerate QR code', exact: true }).click()
  await page.waitForFunction(old => document.querySelector('[data-testid="totp-enrollment-name"]')?.textContent !== old, first)
  const second = await name.textContent()
  assert.match(second, /^127\.0\.0\.1:Administrator-[a-f0-9]{16}$/)
  assert.notEqual(await qr.evaluate(el => el.toDataURL()), firstQR)
  await page.getByRole('button', { name: 'Manual secret entry', exact: true }).click()
  await page.getByLabel('Authenticator Base32 secret', { exact: true }).fill(new Secret({ size: 20 }).base32)
  await page.waitForFunction(old => document.querySelector('[data-testid="totp-enrollment-name"]')?.textContent !== old, second)
  assert.match(await name.textContent(), /^127\.0\.0\.1:Administrator-[a-f0-9]{16}$/)
  const snap = await (await page.request.get(base + '/captcha-settings/api')).json()
  assert.equal(snap.revision, 0)
  assert.equal(snap.configuredSecrets.TOTP_SECRET, false)
})

test('commercial test is isolated from admin form and permits saving without reload', { timeout: 45000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-isolated-test-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; const vendorRequest=async(url,options)=>{if(url!=="https://challenges.cloudflare.com/turnstile/v0/siteverify")throw new Error("Unexpected vendor request");return new Response(JSON.stringify({success:true,hostname:"127.0.0.1",action:"login",cdata:options.body.get("response")}))};export const extensions=[createExtension(process.env,{vendorRequest})]')
  const password = 'isolated-test-fixture-password'
  const child = fork(new URL('./serve.js', import.meta.url), [], {cwd: dir, env: {
    ...process.env,
    ELECTERM_WEB_DIR: host,
    NODE_ENV: 'production',
    HOST: '127.0.0.1',
    PUBLIC_ORIGIN: '',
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
    TURNSTILE_SITE_KEY: 'fixture-site-key',
    TURNSTILE_SECRET_KEY: 'fixture-secret-key',
    TURNSTILE_HOSTNAME: '127.0.0.1'
  }, stdio: ['ignore', 'inherit', 'inherit', 'ipc']})
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  const base = 'http://127.0.0.1:' + port + '/terminal'
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US' })
  await page.route(/^https?:\/\//, (route) => {
    const url = route.request().url()
    if (url.startsWith('https://challenges.cloudflare.com/turnstile/v0/api.js')) {
      return route.fulfill({contentType: 'application/javascript', body:
        'window.turnstile={render(root,o){let inaccessible=false;try{parent.document.querySelector("#global-admin-password")}catch{inaccessible=true}const b=document.createElement("button");b.textContent=inaccessible?"Isolated vendor widget":"UNSAFE";b.onclick=()=>o.callback(o.cData);root.append(b);return 1},remove(){}};window.plusNativeReady_turnstile?.()'})
    }
    return new URL(url).origin === new URL(base).origin ? route.continue() : route.abort()
  })
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const authorized = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await authorized
  await page.goto(base + '/captcha-settings/')
  const nav = page.getByRole('navigation', { name: 'Settings navigation' })
  await nav.getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  await page.getByRole('combobox', { name: 'Provider to test', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible').getByText('Cloudflare Turnstile', { exact: true }).click()
  await page.getByRole('button', { name: 'Test saved CAPTCHA', exact: true }).click()
  const frame = page.frameLocator('iframe[title="Isolated commercial CAPTCHA test"]')
  await clickInFrame(page, frame.getByRole('button', { name: 'Isolated vendor widget' }))
  await clickInFrame(page, frame.getByRole('button', { name: 'Verify provider response', exact: true }))
  await page.getByText(/Server verification passed, configuration revision /).waitFor()
  assert.equal(await page.evaluate(() => typeof window.turnstile), 'undefined')
  await page.getByRole('button', { name: 'Cancel test', exact: true }).click()
  await nav.getByRole('button', { name: 'Access protection', exact: true }).click()
  await page.getByRole('switch', { name: 'IP temporary ban', exact: true }).click()
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  assert.equal((await (await page.request.get(base + '/captcha-settings/api')).json()).revision, 1)
  // v0.12.0: the rate limiting page validates like the server, saves
  // without a restart and shows the live protection status. It runs on
  // this host because saves share a limit of ten a minute per process.
  await nav.getByRole('button', { name: 'Rate Limiting & Resource Protection', exact: true }).click()
  await page.getByRole('heading', { name: 'Protection status', exact: true }).waitFor()
  await page.getByText(/^Tracked visitors: \d+\/8192$/).waitFor()
  const issuePerSecond = page.getByRole('spinbutton', { name: 'Per IP · CAPTCHA issuance · Per second', exact: true })
  const save = page.getByRole('button', { name: 'Save settings', exact: true })
  assert.equal(await issuePerSecond.inputValue(), '2')
  await issuePerSecond.fill('9')
  await page.getByText('Correct the highlighted limit in Rate Limiting & Resource Protection.', { exact: true }).waitFor()
  assert.equal(await save.isDisabled(), true, 'a per-second limit above its per-minute limit is not saved')
  await issuePerSecond.fill('3')
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await save.click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  assert.equal((await (await page.request.get(base + '/captcha-settings/api')).json()).settings.RL_IP_ISSUE_PER_SECOND, '3')
  const limits = await (await page.request.get(base + '/captcha-settings/api/limits')).json()
  assert.equal(limits.enabled, true)
  assert.equal(limits.policy.ip.issue.second, 3)
  assert.equal(limits.scope, 'process')
  await page.getByRole('button', { name: 'Restore recommended defaults', exact: true }).click()
  assert.equal(await issuePerSecond.inputValue(), '2')
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await save.click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  assert.equal((await (await page.request.get(base + '/captcha-settings/api')).json()).settings.RL_IP_ISSUE_PER_SECOND, '2')
  console.log('PASS rate limiting page: validation, save, defaults and live status')
})

test('Google checkbox test accepts absent action and default score', { timeout: 25000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-recaptcha-test-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; const vendorRequest=async(url)=>{if(url!=="https://recaptchaenterprise.googleapis.com/v1/projects/fixture-project/assessments")throw new Error("Unexpected vendor request");return new Response(JSON.stringify({tokenProperties:{valid:true,hostname:"127.0.0.1"},riskAnalysis:{score:0.5}}))};export const extensions=[createExtension(process.env,{vendorRequest})]')
  const password = 'isolated-test-fixture-password'
  const child = fork(new URL('./serve.js', import.meta.url), [], {cwd: dir, env: {
    ...process.env,
    ELECTERM_WEB_DIR: host,
    NODE_ENV: 'production',
    HOST: '127.0.0.1',
    PUBLIC_ORIGIN: '',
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
    RECAPTCHA_PROJECT_ID: 'fixture-project',
    RECAPTCHA_SITE_KEY: 'fixture-public-recaptcha-key',
    RECAPTCHA_API_KEY: 'fixture-private-api-key',
    RECAPTCHA_HOSTNAME: '127.0.0.1'
  }, stdio: ['ignore', 'inherit', 'inherit', 'ipc']})
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  const base = 'http://127.0.0.1:' + port + '/terminal'
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US' })
  await page.route(/^https?:\/\//, (route) => {
    const url = route.request().url()
    if (url.startsWith('https://www.google.com/recaptcha/enterprise.js')) {
      return route.fulfill({contentType: 'application/javascript', body:
        'window.grecaptcha={enterprise:{render(root,o){if(o.action!==undefined)throw Error("Unexpected action");let inaccessible=false;try{parent.document.querySelector("#global-admin-password")}catch{inaccessible=true}const b=document.createElement("button");b.textContent=inaccessible?"Isolated vendor widget":"UNSAFE";b.onclick=()=>o.callback("fixture-google-token");root.append(b);return 1},reset(){}}};window.plusNativeReady_recaptcha?.()'})
    }
    return new URL(url).origin === new URL(base).origin ? route.continue() : route.abort()
  })
  await page.goto(base + '/')
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const authorized = page.waitForResponse(r => r.url() === base + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await authorized
  await page.goto(base + '/captcha-settings/')
  const nav = page.getByRole('navigation', { name: 'Settings navigation' })
  await nav.getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  await page.getByRole('combobox', { name: 'Provider to test', exact: true }).click()
  await page.locator('.ant-select-dropdown:visible .rc-virtual-list-holder').evaluate((el) => {
    el.scrollTop = el.scrollHeight
  })
  await page.locator('.ant-select-dropdown:visible').getByText('Google reCAPTCHA', { exact: true }).click()
  await page.getByRole('button', { name: 'Test saved CAPTCHA', exact: true }).click()
  const frame = page.frameLocator('iframe[title="Isolated commercial CAPTCHA test"]')
  await clickInFrame(page, frame.getByRole('button', { name: 'Isolated vendor widget' }))
  await clickInFrame(page, frame.getByRole('button', { name: 'Verify provider response', exact: true }))
  await page.getByText(/Server verification passed, configuration revision /).waitFor()
  assert.equal(await page.evaluate(() => typeof window.grecaptcha), 'undefined')
  await page.getByRole('button', { name: 'Cancel test', exact: true }).click()
  await nav.getByRole('button', { name: 'Access protection', exact: true }).click()
  await page.getByRole('switch', { name: 'IP temporary ban', exact: true }).click()
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Save settings', exact: true }).click()
  await page.getByText('Saved and active. The next login uses the new policy.', { exact: true }).waitFor()
  assert.equal((await (await page.request.get(base + '/captcha-settings/api')).json()).revision, 1)
})

test('authorized web IP repair button submits only a fixed job', { timeout: 45000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-web-repair-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await mkdir(join(dir, 'db'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions=[createExtension()]')
  const password = 'repair-fixture-password'
  const origin = 'https://fixture.example'
  const child = fork(new URL('./serve.js', import.meta.url), [], {cwd: dir, env: {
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
    ENABLE_TOTP: '0'
  }, stdio: ['ignore', 'inherit', 'inherit', 'ipc']})
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  const local = 'http://127.0.0.1:' + port
  const login = await fetch(local + '/terminal/api/login', { method: 'POST', headers: { 'Origin': origin, 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) })
  assert.equal(login.status, 200)
  const [name, value] = login.headers.get('set-cookie').split(';')[0].split('=')
  const queue = join(dir, 'private-settings', 'online-update')
  await mkdir(queue, { mode: 0o700 })
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'idle', updatedAt: Date.now(), repairDomain: 'fixture.example' }), { mode: 0o600 })
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale: 'en-US' })
  await page.context().addCookies([{ name, value, domain: 'fixture.example', path: '/terminal', secure: true }])
  await page.route(/^https?:\/\//, async (route) => {
    const url = new URL(route.request().url())
    if (url.origin !== origin) return route.abort()
    const response = await route.fetch({ url: local + url.pathname + url.search })
    return route.fulfill({ response })
  })
  await page.goto(origin + '/terminal/captcha-settings/')
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'Access protection', exact: true }).click()
  await page.getByText('Host authorized', { exact: true }).waitFor()
  const repair = page.getByRole('button', { name: 'Repair now', exact: true })
  assert.equal(await repair.isDisabled(), true)
  await page.getByRole('checkbox', { name: /Visitors reach this Nginx directly/ }).check()
  await page.getByLabel('Current Electerm password', { exact: true }).fill(password)
  await repair.click()
  await page.getByText('Repair queued', { exact: true }).waitFor()
  const { readFile } = await import('node:fs/promises')
  const job = JSON.parse(await readFile(join(queue, 'request.json'), 'utf8'))
  assert.deepEqual(Object.keys(job).sort(), ['action', 'id'])
  assert.equal(job.action, 'repair-ip')
  assert.equal(await page.getByLabel('Current Electerm password', { exact: true }).inputValue(), '')
  await rm(join(queue, 'request.json'))
  const refreshed = page.waitForResponse(r => r.url() === origin + '/terminal/captcha-settings/api' && r.status() === 200)
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'succeeded', updatedAt: Date.now(), operation: 'repair-ip', repairDomain: 'fixture.example', phase: 'health' }))
  await page.getByText('Host repair completed; reconnect and verify your IP.', { exact: true }).waitFor()
  await refreshed
  // A worker restarted mid-repair reports the automatic rollback.
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'failed', updatedAt: Date.now(), operation: 'repair-ip', repairDomain: 'fixture.example', errorCode: 'interrupted', error: 'interrupted', notice: 'repair-recovered' }))
  await page.getByText(/Recovered: the Nginx site and \.env were restored automatically/).waitFor()
  // The stage, the domain and the cause of a failure; an outdated helper works on.
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'failed', updatedAt: Date.now(), operation: 'repair-ip', phase: 'health', repairDomain: 'fixture.example', repairDomains: ['fixture.example', 'www.fixture.example'], helper: 'outdated', failedDomain: 'www.fixture.example', errorCode: 'proof-connect-failed', error: 'proof-connect-failed' }))
  await page.getByText(/Failed at: Verifying HTTPS client IP · Domain: www\.fixture\.example/).waitFor()
  await page.getByText('The repair helper on the host is from an earlier release', { exact: true }).waitFor()
  await page.getByText('fixture.example, www.fixture.example').waitFor()
  assert.equal(await repair.count(), 1)
  // A helper from an earlier release: repair unavailable until re-authorized.
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'idle', updatedAt: Date.now(), notice: 'helper-upgrade-required' }))
  await page.getByText('Host re-authorization required', { exact: true }).waitFor()
  await page.getByText('Host authorization required', { exact: true }).waitFor()
  await page.unrouteAll({ behavior: 'wait' })
  await page.close()
})
