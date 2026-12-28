// What a visitor sees when CAPTCHAs expire, are repeated or replaced, on the
// production login page in a real browser. The vendors' scripts are stand-ins
// that behave like the real ones where it matters here: their tokens end by
// a clock of their own, and their widgets then say so. The server's clock is
// moved by the test, the browser's with Playwright's.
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

const playwright = requireTool('playwright')
const password = 'lifecycle-test-password'
const commercial = ['turnstile', 'hcaptcha', 'recaptcha', 'geetest', 'tencent']
// One element, one label for every vendor: "<name> ready" (click to solve),
// "<name> solved", "<name> expired" once the vendor's own token is over.
const vendorScript = `
  window.vendor ??= { live: 0, rendered: {}, removed: {} }
  const widget = (name, root, deliver, expire) => {
    const button = document.createElement('button')
    button.type = 'button'
    // As large as a vendor's widget: smaller things do not count as one.
    button.style.cssText = 'width:300px;height:60px'
    button.textContent = name + ' ready'
    vendor.live++
    vendor.rendered[name] = (vendor.rendered[name] || 0) + 1
    let timer
    button.onclick = () => {
      if (button.textContent !== name + ' ready') return
      button.textContent = name + ' solved'
      deliver(name + '-token-' + Math.random())
      timer = setTimeout(() => {
        button.textContent = name + ' expired'
        expire?.()
      }, 120000)
    }
    root.append(button)
    return () => {
      clearTimeout(timer)
      vendor.live--
      vendor.removed[name] = (vendor.removed[name] || 0) + 1
      button.remove()
    }
  }
  const checkbox = (name) => {
    const widgets = []
    return {
      render: (root, options) => widgets.push(widget(name, root, options.callback, options['expired-callback'])),
      remove: id => widgets[id - 1]?.(),
      reset: id => widgets[id - 1]?.()
    }
  }
`
// Each in a scope of its own, as real SDKs are.
const script = body => '(() => {' + vendorScript + body + '})()'
const sdks = {
  'challenges.cloudflare.com': script('window.turnstile=checkbox("turnstile");window.plusNativeReady_turnstile?.()'),
  'js.hcaptcha.com': script('window.hcaptcha=checkbox("hcaptcha");window.plusNativeReady_hcaptcha?.()'),
  'www.google.com': script('const g=checkbox("recaptcha");delete g.remove;window.grecaptcha={enterprise:g};window.plusNativeReady_recaptcha?.()'),
  'turing.captcha.qcloud.com': script('window.TencentCaptcha=function(root,id,done){let off;this.show=()=>{off=widget("tencent",root,ticket=>done({ret:0,ticket,randstr:"r"}))};this.destroy=()=>off?.()}'),
  'static.geetest.com': script('window.initGeetest4=(options,ready)=>{const on={};let off,token;ready({onError(){},onReady(f){on.ready=f},onSuccess(f){on.success=f},getValidate:()=>({lot_number:token,captcha_output:"o",pass_token:"p",gen_time:"1"}),appendTo(root){off=widget("geetest",root,t=>{token=t;on.success()});on.ready()},destroy(){off?.()}})}')
}

async function open(t, types, { env = {}, browserType = 'chromium', locale = 'en-US' } = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-lifecycle-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    const real = Date.now
    let shift = 0
    Date.now = () => real() + shift
    process.on('message', (message) => { if (message.shift) { shift += message.shift; process.send({ shifted: shift }) } })
    const verify = async () => true
    let images = 0
    export const extensions = [createExtension(process.env, {
      cloudProviders: Object.fromEntries(${JSON.stringify(commercial)}.map(type => [type, { publicConfig: { sitekey: 'fixture', captchaAppId: 'fixture', captchaId: 'fixture', tencentRegion: 'cn' }, verify }])),
      async characterFactory () {
        const answer = 'ABCD' + (2 + images++ % 8)
        process.send({ answer })
        // A different picture each time: one pixel of its own colour.
        const pixel = Buffer.from('R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==', 'base64')
        pixel[13] = images
        return { answer, publicData: { type: 'image', image: 'data:image/gif;base64,' + pixel.toString('base64') } }
      }
    })]
  `)
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ...functionalLimits, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: types.join(','), ...env }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const values = {}
  child.on('message', message => Object.assign(values, message))
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited: ' + code)
  })])
  const browser = await playwright[browserType].launch(browserType === 'chromium' ? { channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH } : { executablePath: process.env.FIREFOX_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage({ locale, viewport: { width: 900, height: 1200 } })
  const origin = 'http://127.0.0.1:' + port
  const asked = []
  await page.route(url => url.origin !== origin, (route) => {
    const { host: name } = new URL(route.request().url())
    return sdks[name] ? route.fulfill({ contentType: 'application/javascript', body: sdks[name] }) : route.abort()
  })
  page.on('request', request => request.url() === origin + '/api/login/challenge' && asked.push(JSON.parse(request.postData())))
  await page.clock.install()
  await page.goto(origin + '/')
  const part = key => page.locator('[data-captcha="' + key + '"]')
  const state = key => part(key).getAttribute('data-state')
  const reaches = async (key, wanted) => page.locator('[data-captcha="' + key + '"][data-state="' + wanted + '"]').waitFor()
  return {
    page,
    origin,
    asked,
    part,
    state,
    reaches,
    values,
    // Both clocks: what a visitor calls "two minutes later".
    later: async (seconds, browserSeconds = seconds) => {
      const shifted = once(child, 'message')
      child.send({ shift: seconds * 1000 })
      await shifted
      if (browserSeconds) await page.clock.fastForward(browserSeconds * 1000)
    },
    solve: async (key) => {
      if (key === 'image') {
        await part(key).getByRole('textbox').fill(values.answer)
        await part(key).getByRole('button', { name: /^(Verify characters|核验字符验证码)$/ }).click()
      } else if (key === 'altcha') await part(key).locator('altcha-widget').getByRole('checkbox').click()
      else await part(key).getByRole('button', { name: key + ' ready', exact: true }).click()
      await reaches(key, 'verified')
    },
    signIn: page.getByRole('button', { name: /^(Sign in|登录)$/ })
  }
}
const cards = page => page.locator('.plus-verification-card')

test('commercial widgets come without a loading card of ours; local ones keep theirs', { timeout: 90000 }, async (t) => {
  const seen = []
  const f = await open(t, [...commercial, 'altcha', 'tianai', 'image'], { env: { TIANAI_URL: 'http://127.0.0.1:9', TIANAI_TOKEN: 'x'.repeat(32) } })
  for (const key of commercial) {
    await f.part(key).getByRole('button', { name: key + ' ready', exact: true }).waitFor()
    seen.push(await f.part(key).locator('.plus-verification-card').count())
    await f.reaches(key, 'ready')
  }
  assert.deepEqual(seen, [0, 0, 0, 0, 0])
  // Tianai waits for a click, then says it is loading, then that it failed:
  // its service does not exist here.
  await f.part('tianai').getByText('Click to verify', { exact: true }).click()
  await f.reaches('tianai', 'unavailable')
  await f.part('tianai').getByText('Retry this CAPTCHA', { exact: true }).waitFor()
  await f.part('tianai').getByText('The verification service did not respond. Try again later.', { exact: true }).waitFor()
  assert.equal(await f.state('altcha'), 'ready')
})

test('a script that cannot be loaded says so and can be retried; nothing stays blank', { timeout: 90000 }, async (t) => {
  const f = await open(t, ['hcaptcha', 'image'])
  await f.page.unrouteAll()
  let blocked = true
  await f.page.route(url => url.origin !== f.origin, route => blocked ? route.abort() : route.fulfill({ contentType: 'application/javascript', body: sdks['js.hcaptcha.com'] }))
  await f.page.reload()
  await f.reaches('hcaptcha', 'initializing')
  await f.page.clock.fastForward(2000)
  await f.reaches('hcaptcha', 'unavailable')
  await f.part('hcaptcha').getByText(/could not be loaded/).waitFor()
  await f.solve('image')
  blocked = false
  await f.part('hcaptcha').getByText('Retry this CAPTCHA', { exact: true }).click()
  await f.page.clock.fastForward(1000)
  await f.solve('hcaptcha')
  await f.page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor()
})

for (const [types, env, seconds] of [[[...commercial, 'altcha', 'image'], {}, 120], [['recaptcha', 'hcaptcha', 'tencent'], { CAPTCHA_VALIDITY_SECONDS: '300' }, 300]]) {
  test('after ' + seconds + ' seconds every part expires, stays on the page and is done again', { timeout: 120000 }, async (t) => {
    const f = await open(t, types, { env })
    const { page } = f
    await page.getByLabel('Password', { exact: true }).fill(password)
    for (const key of types) await f.solve(key)
    const all = 'Complete every CAPTCHA · ' + types.length + '/' + types.length
    await page.getByText(all, { exact: true }).waitFor()
    assert.equal(await f.signIn.isEnabled(), true)
    if (seconds > 120) {
      // The vendors' own tokens are over; the server's verification is not.
      // The page says what counts, not "expired".
      await f.later(150)
      for (const key of types) assert.equal(await f.state(key), 'verified')
      for (const key of ['recaptcha', 'hcaptcha']) {
        await f.part(key).getByText('Verification successful', { exact: true }).waitFor()
        assert.equal(await f.part(key).getByText(key + ' expired', { exact: true }).isVisible(), false)
      }
      assert.equal(await f.signIn.isEnabled(), true)
      await f.later(seconds - 150 + 1)
    } else await f.later(seconds + 1)
    await f.signIn.and(page.locator(':disabled')).waitFor()
    await page.getByText('Complete every CAPTCHA · 0/' + types.length, { exact: true }).waitFor()
    assert.equal(await page.locator('.plus-captcha-part').count(), types.length, 'none of them vanished')
    for (const key of types.filter(type => commercial.includes(type))) {
      await page.clock.runFor(1000)
      await f.reaches(key, 'ready')
      await f.part(key).getByText('This verification has expired. Verify again.', { exact: true }).waitFor()
      assert.equal(await f.part(key).locator('.plus-verification-card').count(), 0)
      assert.equal(await f.part(key).locator('[inert]').count(), 0, key + ' can be clicked')
    }
    for (const key of types.filter(type => !commercial.includes(type))) {
      await f.part(key).getByText('Expired. Click to verify again', { exact: true }).click()
      await page.clock.runFor(1500)
      await f.reaches(key, 'ready')
    }
    for (const key of types) await f.solve(key)
    await page.getByText(all, { exact: true }).waitFor()
    // One live widget per vendor, however often it was replaced.
    const vendor = await page.evaluate(() => window.vendor)
    for (const key of types.filter(type => commercial.includes(type))) assert.equal(vendor.rendered[key] - (vendor.removed[key] || 0), 1, key)
    assert.equal(await page.locator('script[src*="://"]').evaluateAll(list => list.filter(script => !script.src.startsWith(location.origin)).length), types.filter(type => commercial.includes(type)).length, 'each SDK once')
    const signedIn = page.waitForResponse(response => response.url() === f.origin + '/api/login' && response.status() === 200)
    await f.signIn.click()
    await signedIn
  })
}

test('one part expires: only it comes back, the others keep their state and their widgets', { timeout: 90000 }, async (t) => {
  const f = await open(t, ['recaptcha', 'hcaptcha', 'turnstile', 'image'])
  await f.solve('recaptcha')
  await f.later(70)
  for (const key of ['hcaptcha', 'turnstile', 'image']) await f.solve(key)
  await f.later(55)
  await f.reaches('recaptcha', 'ready')
  for (const key of ['hcaptcha', 'turnstile', 'image']) assert.equal(await f.state(key), 'verified')
  assert.deepEqual(await f.page.evaluate(() => window.vendor.rendered), { recaptcha: 2, hcaptcha: 1, turnstile: 1 })
  assert.deepEqual(f.asked.filter(body => body.retryPart).map(body => body.retryPart), ['recaptcha'])
  // Another one goes while this one is being done.
  await f.later(60)
  await f.reaches('hcaptcha', 'ready')
  await f.solve('recaptcha')
  assert.equal(await f.state('recaptcha'), 'verified')
})

test('a character image is replaced by a click on it, by the button and after a wrong answer', { timeout: 90000 }, async (t) => {
  const f = await open(t, ['image', 'hcaptcha'])
  await f.solve('hcaptcha')
  const image = f.part('image')
  const source = () => image.getByRole('img').getAttribute('src')
  const input = image.getByRole('textbox')
  const changed = old => f.page.waitForFunction(src => document.querySelector('[data-captcha="image"] img')?.src !== src && document.querySelector('[data-captcha="image"] img'), old)
  const old = { src: await source(), answer: f.values.answer }
  await input.fill('WRONG')
  await image.getByRole('button', { name: 'Character CAPTCHA image, click for a new one', exact: true }).click()
  await f.page.clock.runFor(1000)
  await changed(old.src)
  assert.equal(await input.inputValue(), '', 'the old text is gone')
  assert.notEqual(f.values.answer, old.answer)
  const second = await source()
  await image.getByRole('button', { name: 'New image', exact: true }).click()
  await f.page.clock.runFor(1000)
  await changed(second)
  assert.equal(await f.state('hcaptcha'), 'verified', 'the other one is not touched')
  // The answer to an image that was replaced is worth nothing.
  await input.fill(old.answer)
  await image.getByRole('button', { name: 'Verify characters', exact: true }).click()
  await f.reaches('image', 'failed')
  await image.getByText('Retry this CAPTCHA', { exact: true }).click()
  await f.page.clock.runFor(1000)
  await f.solve('image')
  await f.page.getByText('Complete every CAPTCHA · 2/2', { exact: true }).waitFor()
  assert.deepEqual(f.asked.filter(body => body.retryPart).map(body => body.retryPart), ['image', 'image', 'image'])
})

test('expired on the server just before the sign-in: the password stays, only that part is repeated', { timeout: 90000 }, async (t) => {
  const f = await open(t, ['recaptcha', 'altcha'])
  const field = f.page.getByLabel('Password', { exact: true })
  await field.fill(password)
  await f.solve('recaptcha')
  await f.later(60)
  await f.solve('altcha')
  // The server's clock is ahead of the page's: the page still shows success.
  await f.later(61, 0)
  assert.equal(await f.signIn.isEnabled(), true)
  const refused = f.page.waitForResponse(response => response.url() === f.origin + '/api/login')
  await f.signIn.click()
  const response = await refused
  assert.equal(response.status(), 401)
  assert.equal((await response.json()).error, 'captcha-expired')
  await f.page.getByText('CAPTCHA incorrect or expired. Complete a new verification.', { exact: true }).waitFor()
  await f.page.clock.runFor(1000)
  await f.reaches('recaptcha', 'ready')
  assert.equal(await f.state('altcha'), 'verified')
  assert.equal(await field.inputValue(), password)
  await f.solve('recaptcha')
  const signedIn = f.page.waitForResponse(answer => answer.url() === f.origin + '/api/login' && answer.status() === 200)
  await f.signIn.click()
  await signedIn
})

test('Chinese: every state of a part has its text', { timeout: 90000 }, async (t) => {
  const f = await open(t, ['image', 'altcha', 'recaptcha'], { locale: 'zh-CN' })
  await f.part('image').getByRole('button', { name: '换一张', exact: true }).waitFor()
  await f.solve('recaptcha')
  await f.part('recaptcha').getByText('服务端验证通过').waitFor()
  await f.solve('altcha')
  await f.part('altcha').getByText('验证成功', { exact: true }).waitFor()
  await f.part('altcha').getByText(/^\d+ 秒内有效$/).waitFor()
  await f.later(121)
  await f.part('altcha').getByText('验证已过期，点击重新验证', { exact: true }).waitFor()
  await f.page.clock.runFor(1000)
  await f.part('recaptcha').getByText('验证已过期，请重新完成此项验证。', { exact: true }).waitFor()
  assert.equal(await cards(f.page).count(), 2)
})
