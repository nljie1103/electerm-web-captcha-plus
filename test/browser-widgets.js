// The five commercial widgets in the browser, on the sign-in page and in the
// console's test window: when one counts as shown, as failed and as usable.
// The vendors' scripts are stand-ins; no vendor is asked. They are built as the
// genuine widgets were seen to be (December 2026): Turnstile's frame in a
// closed shadow root, one frame each for hCaptcha and Google, GeeTest's and
// Tencent's controls in the page itself. With unusable keys Turnstile draws and
// then reports 400020, Google draws and reports an error, Tencent answers 1006,
// GeeTest falls back to an offline widget that calls itself ready.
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
const password = 'widgets-test-password'
const vendors = ['turnstile', 'hcaptcha', 'recaptcha', 'geetest', 'tencent']
// window.mode[name]: what the stand-in does; anything else works.
const common = `
  window.mode ??= {}
  const vendor = window.vendor ??= { live: 0, deliver: {} }
  const mode = name => window.mode[name]
  const box = (width, height, cursor) => {
    const element = document.createElement('div')
    element.style.cssText = 'width:' + width + 'px;height:' + height + 'px' + (cursor ? ';cursor:pointer' : '')
    return element
  }
  // Something is on the page, but nothing to verify with.
  const unusable = {
    'blank': () => null,
    'box': () => box(260, 46),
    'placeholder': () => {
      const wrapper = box(260, 46)
      wrapper.innerHTML = '<svg width="24" height="24"><circle cx="12" cy="12" r="10"/></svg><span>Loading</span>'
      return wrapper
    },
    'no-frame': () => {
      const frame = document.createElement('iframe')
      frame.width = 300
      frame.height = 60
      return frame
    }
  }
  const put = (root, element) => {
    if (element) root.append(element)
    vendor.live++
    let gone = false
    return () => {
      if (!gone) vendor.live--
      gone = true
      element?.remove()
    }
  }
  // Google's and hCaptcha's widget is a frame of theirs, Turnstile's as well,
  // in a closed shadow root.
  const framed = (name, origin, deliver) => {
    const id = name + '-' + Math.random()
    vendor.deliver[id] = deliver
    const frame = document.createElement('iframe')
    frame.width = 300
    frame.height = 60
    frame.style.border = '0'
    frame.src = origin + '/recaptcha/widget?' + new URLSearchParams({ name, id, kind: deliver ? 'widget' : 'error' })
    if (name !== 'turnstile') return frame
    const outer = box(300, 60)
    outer.attachShadow({ mode: 'closed' }).append(frame)
    return outer
  }
  window.addEventListener('message', event => vendor.deliver[event.data?.widget]?.(event.data.token))
  const checkbox = (name, origin, code) => {
    const widgets = []
    return {
      render(root, options) {
        const kind = mode(name)
        const off = put(root, unusable[kind] ? unusable[kind]() : framed(name, origin, kind === 'own-error' ? null : token => options.callback(kind === 'empty' ? '' : token)))
        if (kind === 'refused') setTimeout(() => options['error-callback'](code), 400)
        if (kind === 'breaks') setTimeout(() => options['error-callback'](code), 3000)
        return widgets.push(off)
      },
      remove: id => widgets[id - 1]?.(),
      reset: id => widgets[id - 1]?.()
    }
  }
`
const script = body => '(() => {' + common + body + '})()'
const sdks = {
  'challenges.cloudflare.com': script('window.turnstile=checkbox("turnstile","https://challenges.cloudflare.com","400020");window.plusNativeReady_turnstile?.()'),
  'js.hcaptcha.com': script('window.hcaptcha=checkbox("hcaptcha","https://js.hcaptcha.com","invalid-data");window.plusNativeReady_hcaptcha?.()'),
  'www.google.com': script('const g=checkbox("recaptcha","https://www.google.com");delete g.remove;window.grecaptcha={enterprise:g};window.plusNativeReady_recaptcha?.()'),
  'turing.captcha.qcloud.com': script(`window.TencentCaptcha=function(root,id,done){
    let off
    const refuse=()=>done({ret:0,ticket:"trerror_1006_1_1",randstr:"@r",errorCode:1006,errorMessage:"x"})
    this.show=()=>{
      const kind=mode("tencent")
      if(unusable[kind]){off=put(root,unusable[kind]());return}
      const widget=box(302,76),control=box(27,27)
      control.role="checkbox"
      control.tabIndex=0
      control.ariaLabel="tencent"
      control.onclick=()=>{control.ariaChecked="true";done({ret:0,ticket:kind==="empty"?"":"tencent-token-"+Math.random(),randstr:"r"})}
      widget.append(control)
      off=put(root,widget)
      if(kind==="refused")setTimeout(refuse,400)
      if(kind==="breaks")setTimeout(refuse,3000)
    }
    this.destroy=()=>off?.()
  }`),
  'static.geetest.com': script(`window.initGeetest4=(options,callback)=>{
    const kind=mode("geetest"),on={}
    let off,token
    callback({
      isOffline:()=>kind==="refused",
      onError(f){on.error=f},onReady(f){on.ready=f},onSuccess(f){on.success=f},
      getValidate:()=>({lot_number:token,captcha_output:kind==="empty"?"":"o",pass_token:"p",gen_time:"1"}),
      appendTo(root){
        const show=()=>{
          const widget=box(260,50),control=box(260,50,true)
          control.tabIndex=0
          control.ariaLabel="geetest"
          control.className="geetest_btn_click"
          control.onclick=()=>{token="geetest-token-"+Math.random();on.success()}
          widget.append(control)
          off=put(root,widget)
        }
        // Ready before anything is drawn, long after, or again and again.
        if(kind==="slow"){on.ready();setTimeout(show,12000);return}
        if(kind==="late")return setTimeout(()=>on.ready(),25000)
        if(kind==="late-box"){off=put(root,unusable.box());return setTimeout(()=>on.ready(),25000)}
        if(kind==="repeating"){off=put(root,unusable.box());return setInterval(()=>on.ready(),4000)}
        if(unusable[kind])off=put(root,unusable[kind]())
        else show()
        on.ready()
        if(kind==="breaks")setTimeout(()=>on.error({code:"60500"}),3000)
        window.vendor.stale=()=>{on.ready();on.success();on.error({code:"60500"})}
      },
      destroy(){off?.()}
    })
  }`)
}
const frameOf = url => `<!doctype html><button style="width:280px;height:50px"></button><script>
  const q = new URLSearchParams(location.search), button = document.querySelector('button'), name = q.get('name')
  button.textContent = q.get('kind') === 'error' ? 'ERROR for site owner' : name + ' ready'
  button.onclick = () => {
    if (button.textContent !== name + ' ready') return
    button.textContent = name + ' solved'
    parent.postMessage({ widget: q.get('id'), token: name + '-token-' + Math.random() }, ${JSON.stringify(url)})
  }
</script>`

async function open(t, types) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-widgets-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    const real = Date.now
    let shift = 0
    Date.now = () => real() + shift
    process.on('message', (message) => { shift += message.shift; process.send({ shifted: shift }) })
    export const extensions = [createExtension(process.env, {
      cloudProviders: Object.fromEntries(${JSON.stringify(vendors)}.map(type => [type, { publicConfig: { sitekey: 'fixture', captchaAppId: 'fixture', captchaId: 'fixture', tencentRegion: 'cn' }, verify: async () => true }]))
    })]
  `)
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ...functionalLimits, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: join(dir, 'settings'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: types }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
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
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const context = await browser.newContext({ locale: 'en-US', viewport: { width: 900, height: 1300 } })
  const refused = []
  await context.route(url => url.origin !== origin, (route) => {
    const { host: name, pathname } = new URL(route.request().url())
    if (pathname === '/recaptcha/widget') return route.fulfill({ contentType: 'text/html', body: frameOf(origin) })
    return sdks[name] ? route.fulfill({ contentType: 'application/javascript', body: sdks[name] }) : route.abort()
  })
  context.on('page', page => page.on('console', message => /Content Security Policy/.test(message.text()) && refused.push(message.text())))
  const later = async (seconds) => {
    const shifted = once(child, 'message')
    child.send({ shift: seconds * 1000 })
    await shifted
  }
  return { context, origin, later, refused }
}
const mode = (page, name, kind) => page.evaluate(([name, kind]) => {
  window.mode ??= {}
  window.mode[name] = kind
}, [name, kind])

// Time passes in the page, second by second.
async function pass(page, seconds) {
  for (let i = 0; i < seconds; i++) await page.clock.fastForward(1000)
}
// Completes the stand-in the way a visitor would.
async function solve(page, name) {
  if (name === 'geetest') return page.locator('.geetest_btn_click').click()
  if (name === 'tencent') return page.getByRole('checkbox', { name, exact: true }).click()
  for (let i = 0; i < 50; i++) {
    const frame = page.frames().find(f => f.url().includes('/recaptcha/widget?name=' + name))
    if (frame) return frame.getByRole('button', { name: name + ' ready', exact: true }).click()
    await page.waitForTimeout(100)
  }
  assert.fail('no frame of ' + name)
}

const why = {
  turnstile: /The Cloudflare site key is invalid or disabled.*\(400020\)/,
  hcaptcha: /The verification widget reported an error/,
  recaptcha: /Google widget failed to load or initialize/,
  geetest: /GeeTest offers no challenge: it cannot be reached, or it refuses this site's CAPTCHA ID/,
  tencent: /\(1006\).*temporary network or service problem, or a setting of this site.*contact the administrator/
}

test('sign-in page: an unusable widget ends in an explanation and a retry that works', { timeout: 120000 }, async (t) => {
  const { context, origin } = await open(t, vendors.join(','))
  await context.addInitScript((names) => {
    window.mode = Object.fromEntries(names.map(name => [name, 'refused']))
  }, vendors)
  const page = await context.newPage()
  await page.clock.install()
  await page.goto(origin + '/')
  const part = name => page.locator('[data-captcha="' + name + '"]')
  const reaches = (name, state) => page.locator('[data-captcha="' + name + '"][data-state="' + state + '"]').waitFor()
  for (const name of vendors) {
    await part(name).getByText('Retry this CAPTCHA', { exact: true }).waitFor()
    await part(name).getByText(why[name]).waitFor()
  }
  assert.equal(await page.evaluate(() => window.vendor.live), 0, 'nothing of a failed widget stays')
  // Nothing drawn, although the script says it is ready: a bounded wait.
  for (const name of vendors) {
    await mode(page, name, 'blank')
    await part(name).getByText('Retry this CAPTCHA', { exact: true }).click()
    await reaches(name, 'initializing')
  }
  await pass(page, 31)
  for (const name of vendors) await part(name).getByText('The verification widget did not appear. Retry.', { exact: true }).waitFor()
  // Each is retried alone and then works; GeeTest takes 12 seconds to draw.
  for (const name of vendors) {
    await mode(page, name, name === 'geetest' ? 'slow' : 'healthy')
    await part(name).getByText('Retry this CAPTCHA', { exact: true }).click()
    if (name === 'geetest') {
      await reaches(name, 'initializing')
      await pass(page, 13)
    }
    await solve(page, name)
    await reaches(name, 'verified')
  }
  await page.getByText('Complete every CAPTCHA · 5/5', { exact: true }).waitFor()
  assert.equal(await page.evaluate(() => window.vendor.live), 5)
})

test('console test: stages say what is known, for each vendor failing, silent, empty-handed and healthy', { timeout: 240000 }, async (t) => {
  const { context, origin, later, refused } = await open(t, 'none')
  const console_ = await context.newPage()
  await console_.goto(origin + '/')
  await console_.getByPlaceholder('Password', { exact: true }).fill(password)
  const signedIn = console_.waitForResponse(r => r.url() === origin + '/api/get-constants' && r.status() === 200)
  await console_.getByRole('button', { name: 'Sign in', exact: true }).click()
  await signedIn
  await console_.goto(origin + '/captcha-settings/')
  await console_.getByLabel('Electerm password', { exact: true }).fill(password)
  await console_.getByRole('button', { name: 'Open the security console', exact: true }).click()
  await console_.getByRole('heading', { name: 'Login security', exact: true }).waitFor()
  const rows = {
    'Provider\'s script runs in the browser': 'sdk',
    'Widget usable': 'widget',
    'Challenge completed by you': 'challenge',
    'Answer handed over by the widget': 'token',
    'Token accepted by the provider when this server asked': 'verification',
    'Complete end-to-end verification': 'complete'
  }
  const tests = async (name, kind) => {
    const page = await context.newPage()
    await page.addInitScript(([name, kind]) => {
      window.mode = { [name]: kind }
    }, [name, kind])
    await page.clock.install()
    await page.goto(origin + '/captcha-settings/test-window.html#provider=' + name)
    await page.locator('.console-test-stages').waitFor()
    const stages = () => page.locator('.console-policy-row').evaluateAll((list, rows) => Object.fromEntries(list.map((row) => {
      const label = Object.keys(rows).find(text => row.firstChild.textContent.startsWith(text))
      return label ? [rows[label], row.lastChild.textContent] : null
    }).filter(Boolean)), rows)
    return {
      page,
      name,
      stages,
      // The page asks the server every two seconds.
      until: async (wanted) => {
        let now
        for (let i = 0; i < 60; i++) {
          now = Object.values(await stages()).join(' | ')
          if (now === wanted) return
          await page.waitForTimeout(150)
        }
        assert.equal(now, wanted, name + ' ' + kind)
      }
    }
  }
  // GeeTest's and Tencent's controls are in the page; a frame is closed to it.
  const waiting = name => 'Passed | ' + (['geetest', 'tencent'].includes(name) ? 'Shown' : 'On the page, its content cannot be read here') + '; confirmed once completed | Waiting | Waiting | Waiting | Waiting'
  const passed = 'Passed | Passed | Passed | Passed | Passed | Passed'
  const failed = 'Passed | Failed | Waiting | Waiting | Waiting | Failed'
  const advice = { turnstile: /Check the site key and the secret key/, hcaptcha: /hCaptcha/, recaptcha: /reCAPTCHA Enterprise API/, geetest: /Check the CAPTCHA ID and its domain list/, tencent: /CaptchaAppId.*domains allowed.*balance.*encryption/ }
  for (const name of vendors) {
    // The four known false positives, and hCaptcha's error callback.
    const bad = await tests(name, 'refused')
    await bad.until(failed)
    await bad.page.locator('.console-test-stages').getByText(why[name]).waitFor()
    await bad.page.getByRole('alert').getByText(advice[name]).waitFor()
    // Retried in the same window: the transient state is gone, then it works.
    await mode(bad.page, name, 'healthy')
    await bad.page.getByText('Retry this CAPTCHA', { exact: true }).click()
    await bad.until(waiting(name))
    await solve(bad.page, name)
    await bad.until(passed)
    await bad.page.getByText(/Server verification passed/).waitFor()
    await bad.page.close()
    // Completed, but nothing usable was handed over.
    const empty = await tests(name, 'empty')
    await solve(empty.page, name)
    await empty.until('Passed | Passed | Passed | Failed | Waiting | Failed')
    await empty.page.close()
  }
  // The script says it is ready, at once or late, and there is nothing to
  // verify with: thirty seconds, then the same window works again.
  for (const [name, kind] of [['geetest', 'blank'], ['geetest', 'late'], ['geetest', 'repeating'], ['geetest', 'placeholder'], ['hcaptcha', 'no-frame'], ['recaptcha', 'box'], ['tencent', 'placeholder']]) {
    const blank = await tests(name, kind)
    await blank.until('Passed | Waiting | Waiting | Waiting | Waiting | Waiting')
    await pass(blank.page, 15)
    await blank.until('Passed | Waiting | Waiting | Waiting | Waiting | Waiting')
    await pass(blank.page, 16)
    await blank.until(failed)
    await blank.page.getByRole('alert').getByText(/nothing to verify with appeared within 30 seconds/).waitFor()
    await mode(blank.page, name, 'healthy')
    await blank.page.getByText('Retry this CAPTCHA', { exact: true }).click()
    await blank.until(waiting(name))
    await blank.page.close()
  }
  // The widget shows an error of its own, which no page can read (Google):
  // never "passed", and the waiting ends with what to look at.
  const silent = await tests('recaptcha', 'own-error')
  await silent.until(waiting('recaptcha'))
  await later(121)
  await silent.until(waiting('recaptcha').replace(/Waiting$/, 'No progress for 2 minutes'))
  await silent.page.getByText(/if it shows an error of its own, the provider does not accept this site key or this domain/).waitFor()
  // Start again gets another test, and the old state is gone.
  await silent.page.getByRole('button', { name: 'Start again', exact: true }).click()
  await silent.until(waiting('recaptcha'))
  await silent.page.close()
  assert.deepEqual(refused.filter(text => !/livereload/.test(text)), [])
})

// From here on: how long the wait is, and what ends it. An SDK may call itself
// ready late, again and again, or over an empty box.
const missing = 'The verification widget did not appear. Retry.'
const rounds = [
  { turnstile: 'blank', hcaptcha: 'box', recaptcha: 'placeholder', geetest: 'late', tencent: 'box' },
  { turnstile: 'blank', hcaptcha: 'no-frame', recaptcha: 'box', geetest: 'late-box', tencent: 'placeholder' },
  { turnstile: 'blank', hcaptcha: 'placeholder', recaptcha: 'no-frame', geetest: 'repeating', tencent: 'blank' },
  { turnstile: 'blank', hcaptcha: 'blank', recaptcha: 'blank', geetest: 'placeholder', tencent: 'blank' },
  { turnstile: 'blank', hcaptcha: 'blank', recaptcha: 'blank', geetest: 'box', tencent: 'blank' }
]

test('sign-in page: thirty seconds in all, and only something to verify with ends them well', { timeout: 240000 }, async (t) => {
  const { context, origin } = await open(t, vendors.join(','))
  await context.addInitScript((modes) => {
    window.mode ??= modes
  }, rounds[0])
  const page = await context.newPage()
  await page.clock.install()
  await page.goto(origin + '/')
  const part = name => page.locator('[data-captcha="' + name + '"]')
  const reaches = (name, state) => page.locator('[data-captcha="' + name + '"][data-state="' + state + '"]').waitFor()
  const retry = name => part(name).getByText('Retry this CAPTCHA', { exact: true }).click()
  // Each vendor on its own: a wrong answer for one does not hide another's.
  const now = async () => Object.fromEntries(await page.locator('[data-captcha]').evaluateAll(list => list.map(e => [e.dataset.captcha, e.dataset.state])))
  // The one that is ready late has put nothing on the page at all.
  const started = round => round.geetest === 'late' ? 4 : 5
  const all = state => Object.fromEntries(vendors.map(name => [name, state]))
  for (const [i, round] of rounds.entries()) {
    if (i) {
      for (const name of vendors) {
        await mode(page, name, round[name])
        await retry(name)
      }
    }
    for (let n = 0; n < 100 && await page.evaluate(() => window.vendor?.live) !== started(round); n++) await page.waitForTimeout(50)
    assert.equal(await page.evaluate(() => window.vendor.live), started(round))
    // Real time passes as well while the page's clock is moved: room for it.
    await pass(page, 15)
    assert.deepEqual(await now(), all('initializing'), 'after 15 seconds, round ' + i)
    await pass(page, 16)
    assert.deepEqual(await now(), all('failed'), 'after 31 seconds, round ' + i)
    for (const name of vendors) await part(name).getByText(missing, { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => window.vendor.live), 0, 'nothing of a failed widget stays')
  }
  // Time nobody looks at the page, or the computer sleeps, does not count.
  await mode(page, 'geetest', 'box')
  await retry('geetest')
  await reaches('geetest', 'initializing')
  const hidden = value => page.evaluate((value) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => value })
  }, value)
  await pass(page, 10)
  await hidden('hidden')
  await pass(page, 60)
  await page.clock.setSystemTime(await page.evaluate(() => Date.now() + 60000))
  await hidden('visible')
  await pass(page, 15)
  assert.equal((await now()).geetest, 'initializing', '25 of 30 seconds were seen')
  await pass(page, 10)
  assert.equal((await now()).geetest, 'failed')
  // A widget that breaks later: that one alone is over.
  for (const name of vendors) {
    await mode(page, name, name === 'geetest' ? 'breaks' : 'healthy')
    await retry(name)
    await reaches(name, 'ready')
  }
  const others = vendors.filter(name => name !== 'geetest')
  for (const name of others) {
    await solve(page, name)
    await reaches(name, 'verified')
  }
  await pass(page, 3)
  await part('geetest').getByText(/The verification widget reported an error/).waitFor()
  await page.evaluate(() => {
    window.before = window.vendor.stale
  })
  await mode(page, 'geetest', 'healthy')
  await retry('geetest')
  await reaches('geetest', 'ready')
  // What the replaced widget still says changes nothing.
  await page.evaluate(() => window.before())
  await pass(page, 1)
  assert.deepEqual(await now(), { ...all('verified'), geetest: 'ready' })
  await solve(page, 'geetest')
  await reaches('geetest', 'verified')
  await page.getByText('Complete every CAPTCHA · 5/5', { exact: true }).waitFor()
})
