import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { chromium } from 'playwright'
import { Secret, TOTP } from 'otpauth'
import { openMailbox } from './mailbox.js'
import { host } from './host.js'

for (const type of ['image', 'slider', 'image,altcha']) {
  test(type + ' CAPTCHA, email and TOTP in the production login page', { timeout: 60000 }, async t => {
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
    const renderer = JSON.stringify(new URL('../login-captcha.js', import.meta.url).href)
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
    await page.route(/^https?:\/\//, route => {
      return new URL(route.request().url()).origin === origin ? route.continue() : route.abort()
    })
    await page.goto(base + '/')
    await page.getByLabel('Password', { exact: true }).fill(password)
    if (type.startsWith('image')) {
      const input = page.getByRole('textbox', { name: 'Enter the characters in the image' })
      await input.waitFor()
      await input.fill(values.answer)
      if (type.includes('altcha')) {
        await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
        await page.getByText('Verified', { exact: false }).first().waitFor()
        const widget = page.locator('altcha-widget')
        await widget.waitFor()
        await widget.getByRole('checkbox').click({ timeout: 10000 })
        await page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor({ timeout: 20000 })
      }
    } else {
      const slider = page.getByRole('slider', { name: 'Slide the puzzle piece into the gap' })
      await slider.focus()
      await slider.press('Home')
      for (let i = 0; i < values.answer; i++) await slider.press('ArrowRight')
    }
    const signIn = page.getByRole('button', { name: 'Sign in', exact: true })
    await signIn.click()
    const email = page.getByLabel('Email verification code')
    await email.waitFor()
    assert.equal(mail.inbox.recipient, 'recipient@example.invalid')
    await email.fill(mail.inbox.code)
    assert.equal((await page.request.get(base + '/api/get-constants')).status(), 401)
    assert.equal((await page.context().cookies()).some(c => c.name === 'electerm_session'), false)
    await page.getByLabel('Authenticator code').fill(new TOTP({ secret }).generate())
    const authorized = page.waitForResponse(res => res.url() === base + '/api/get-constants' && res.status() === 200)
    await signIn.click()
    await authorized
    const cookie = (await page.context().cookies()).find(c => c.name === 'electerm_session')
    assert.ok(cookie.httpOnly)
    assert.equal(cookie.path, '/terminal')
  })
}
