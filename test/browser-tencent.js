// Tencent's code 1002 in the browser, on the sign-in page and in the console's
// test window. Tencent documents it as "call to the show method times out"
// (https://cloud.tencent.com/document/product/1110/36841) and says neither why
// nor whether its script goes on. Seen by an administrator: 1002 first, and a
// challenge afterwards.
//
// The vendor's script is a stand-in; Tencent is not asked and no answer of
// Tencent's is imitated outside this page. It is built after what Tencent's
// public script was read to do (December 2026): show() waits in a queue until
// the rest of the script is there; after 20 seconds the caller is told 1002,
// and the load goes on; destroy() has nothing to take away until then. What the
// genuine script draws after that is not known, so the stand-in can do each:
//   'dropped'   nothing for an attempt that was told 1002 (what was read)
//   'late'      its control after all, in the element it was given
//   'layer'     the same, and its challenge as a layer over the whole page
//   'silent'    never 1002 and never a widget
//   'refused'   1006 instead of a widget, a moment later
//   'at-once'   the same while show() is still being called
//   'own-frame' a frame of its own with an error in it, and no word to the page
import assert from 'node:assert/strict'
import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { buildSync } from 'esbuild'
import { lateMs, mostKept } from '../ui/tencent-attempts.js'
import { requireTool } from './tools.js'
import { open as openPage, password } from './widget-page.js'

const sdk = `(() => {
  const state = window.tencent = { kind: window.tencentKind || 'dropped', loaded: false, queue: [], count: 0, log: [], old: [], destroyed: [] }
  state.began = Date.now()
  state.note = text => state.log.push([Math.round((Date.now() - state.began) / 1000), text])
  const error = (code, n) => ({ ret: 0, ticket: 'trerror_' + code + '_1_' + n, randstr: '@r', errorCode: code, errorMessage: 'x' })
  window.TencentCaptcha = function (root, id, done) {
    const n = ++state.count
    let control, layer, timer
    const answer = result => { state.note('callback of attempt ' + n + ': ' + (result.errorCode || (result.ticket ? 'ticket' : 'empty'))); done(result) }
    const draw = () => {
      clearTimeout(timer)
      if (state.kind === 'own-frame') {
        control = document.createElement('iframe')
        control.src = 'https://turing.captcha.qcloud.com/recaptcha/widget'
        root.append(control)
        return
      }
      control = document.createElement('div')
      control.style.cssText = 'width:302px;height:76px'
      control.innerHTML = '<div role="checkbox" tabindex="0" aria-label="tencent" style="width:27px;height:27px;cursor:pointer"></div>'
      control.firstChild.onclick = () => answer({ ret: 0, ticket: 'ticket-of-attempt-' + n + '-' + Math.random(), randstr: 'r' })
      root.append(control)
      state.note('attempt ' + n + ' draws its control')
      if (timer === null && state.kind === 'layer') {
        layer = document.createElement('div')
        layer.className = 'tcaptcha-transform'
        layer.style.cssText = 'position:fixed;left:200px;top:100px;width:360px;height:360px;background:#fff;z-index:99999'
        layer.textContent = 'challenge of attempt ' + n
        document.body.append(layer)
        state.note('attempt ' + n + ' opens a layer over the page')
      }
    }
    state.old.push({ n, error: code => answer(error(code, n)), solve: () => answer({ ret: 0, ticket: 'stale-ticket-' + n, randstr: 'r' }) })
    this.show = () => {
      state.note('show() of attempt ' + n)
      if (state.loaded) {
        if (state.kind === 'refused') return setTimeout(() => answer(error(1006, n)), 300)
        if (state.kind === 'at-once') return answer(error(1006, n))
        return draw()
      }
      const entry = { draw }
      state.queue.push(entry)
      if (state.kind === 'silent') return
      timer = setTimeout(() => {
        timer = null
        if (state.kind === 'dropped') state.queue.splice(state.queue.indexOf(entry), 1)
        answer(error(1002, n))
      }, 20000)
    }
    this.destroy = () => {
      state.destroyed[n] = (state.destroyed[n] || 0) + 1
      control?.remove()
      layer?.remove()
    }
  }
  state.load = () => {
    state.loaded = true
    state.note('the rest of the script has loaded')
    for (const entry of state.queue.splice(0)) entry.draw()
  }
})()`

const open = (t, types) => openPage(t, types, {
  sdks: { 'turing.captcha.qcloud.com': sdk },
  frame: () => '<!doctype html><p>1002</p>',
  // Only an answer of an attempt that still counts may reach this server.
  verify: 'async (proof) => { if (!/^ticket-of-attempt-/.test(proof.ticket)) throw new Error(\'a stale or false ticket was sent\'); return true }'
})

// The page's clock is moved second by second, on top of the time that really
// passes; seconds are counted from the start of the vendor's script. What can be
// seen is written down whenever it changes: how the part stands and what is
// really on view.
function watch(page) {
  const seen = []
  let last = ''
  const look = async () => {
    const { second, ...now } = await page.evaluate(() => {
      const visible = element => element.checkVisibility() && element.getBoundingClientRect().width > 0
      return {
        second: Math.round((Date.now() - window.tencent.began) / 1000),
        state: document.querySelector('[data-captcha="tencent"]')?.dataset.state,
        code: /\((10\d\d)\)|（(10\d\d)）/.exec(document.querySelector('[data-captcha="tencent"]')?.textContent || '')?.slice(1).find(Boolean) || null,
        controls: [...document.querySelectorAll('[aria-label="tencent"]')].filter(visible).length,
        layers: [...document.querySelectorAll('.tcaptcha-transform')].filter(visible).length
      }
    })
    const text = JSON.stringify(now)
    if (text !== last) seen.push([second, now])
    last = text
    assert.ok(now.controls <= 1, 'two controls at once: ' + text)
    if (now.state !== 'ready') assert.equal(now.controls, 0, 'a control nobody listens to: ' + text)
    assert.equal(now.layers, 0, 'a challenge nobody listens to: ' + text)
    return { second, ...now }
  }
  const pass = async (seconds) => {
    for (let i = 0; i < seconds; i++) {
      await page.clock.fastForward(1000)
      await look()
    }
  }
  return {
    seen,
    look,
    pass,
    // Until so many seconds after the script started.
    until: async (wanted) => {
      while ((await look()).second < wanted) await pass(1)
      return look()
    }
  }
}

const part = page => page.locator('[data-captcha="tencent"]')
const reaches = (page, state) => page.locator('[data-captcha="tencent"][data-state="' + state + '"]').waitFor()
const retry = page => part(page).getByText(/^(Retry this CAPTCHA|重试此项)$/).click()
const load = page => page.evaluate(() => window.tencent.load())
const solve = page => page.getByRole('checkbox', { name: 'tencent', exact: true }).click()
const attempts = page => page.evaluate(() => window.tencent.count)
const why1002 = 'Tencent\'s CAPTCHA was not shown in time (1002). Retry: every retry gets a new one. If it keeps happening, try again later or contact the administrator.'

async function timeline(name, page, watched) {
  const to = process.env.CAPTCHA_PLUS_TIMELINES
  if (!to) return
  await mkdir(to, { recursive: true })
  await writeFile(join(to, name + '.json'), JSON.stringify({ callbacks: await page.evaluate(() => window.tencent.log), page: watched.seen }, null, 1) + '\n')
}

async function signInPage(t, types, kind) {
  const { context, origin, later } = await open(t, types)
  await context.addInitScript((kind) => {
    window.tencentKind = kind
  }, kind)
  const page = await context.newPage()
  await page.clock.install()
  await page.goto(origin + '/')
  await part(page).waitFor()
  await page.waitForFunction(() => window.tencent?.count)
  return { page, later }
}

for (const kind of ['dropped', 'late', 'layer']) {
  test('sign-in page: 1002 ends the attempt, whatever is drawn after it (' + kind + ')', { timeout: 90000 }, async (t) => {
    const { page } = await signInPage(t, 'tencent', kind)
    const watched = watch(page)
    const waiting = await watched.until(17)
    if (waiting.second < 20) assert.equal(waiting.state, 'initializing')
    await watched.until(22)
    await part(page).getByText(why1002, { exact: true }).waitFor()
    // Two seconds later the script is there after all.
    await load(page)
    await watched.pass(5)
    assert.deepEqual([(await watched.look()).state, (await watched.look()).code], ['failed', '1002'])
    // What the old attempt still says does not count.
    await page.evaluate(() => {
      window.tencent.old[0].solve()
      window.tencent.old[0].error(1006)
    })
    await watched.pass(1)
    assert.equal((await watched.look()).code, '1002')
    // The visitor's retry is a new attempt with a new challenge, and it works.
    await retry(page)
    await reaches(page, 'ready')
    await watched.look()
    assert.equal(await attempts(page), 2)
    await page.evaluate(() => window.tencent.old[0].solve())
    await watched.pass(1)
    assert.equal((await watched.look()).state, 'ready', 'an old answer verifies nothing')
    await solve(page)
    await reaches(page, 'verified')
    await timeline('sign-in-1002-' + kind, page, watched)
  })
}

test('sign-in page: another language or a retry while the script still loads leaves one widget', { timeout: 90000 }, async (t) => {
  const { page } = await signInPage(t, 'tencent', 'late')
  const watched = watch(page)
  await watched.until(12)
  // The host's own language picker: the widget is made again in place.
  await page.getByRole('button', { name: '中文', exact: false }).click()
  await page.waitForFunction(() => window.tencent.count === 2)
  const { second } = await watched.look()
  await watched.until(21)
  // The first attempt's 1002 is nobody's any more.
  assert.ok((await page.evaluate(() => window.tencent.log)).some(([, text]) => text === 'callback of attempt 1: 1002'))
  if ((await watched.look()).second < second + 19) assert.equal((await watched.look()).state, 'initializing')
  await watched.until(second + 22)
  assert.equal((await watched.look()).code, '1002')
  await part(page).getByText('腾讯验证码没有在规定时间内显示（1002）', { exact: false }).waitFor()
  await retry(page)
  await page.waitForFunction(() => window.tencent.count === 3)
  // All three are drawn when the script arrives; one is on view, and it works.
  await load(page)
  await reaches(page, 'ready')
  await watched.pass(2)
  assert.equal((await watched.look()).controls, 1)
  await page.evaluate(() => window.tencent.old[1].error(1002))
  assert.equal((await watched.look()).state, 'ready')
  await solve(page)
  await reaches(page, 'verified')
  await timeline('sign-in-language-and-retry', page, watched)
})

test('sign-in page: a widget made again in another language replaces the one still loading', { timeout: 90000 }, async (t) => {
  const { page } = await signInPage(t, 'tencent', 'late')
  const watched = watch(page)
  await page.getByRole('button', { name: '中文', exact: false }).click()
  await page.waitForFunction(() => window.tencent.count === 2)
  // Both were asked for and both are drawn: one is on view, the one that counts.
  await load(page)
  await reaches(page, 'ready')
  await watched.pass(2)
  assert.equal((await watched.look()).controls, 1)
  assert.equal(await page.evaluate(() => window.tencent.log.filter(([, text]) => /draws its control$/.test(text)).length), 2)
  await page.evaluate(() => window.tencent.old[0].solve())
  await watched.pass(1)
  assert.equal((await watched.look()).state, 'ready')
  await solve(page)
  await reaches(page, 'verified')
  await timeline('sign-in-language', page, watched)
})

test('sign-in page: 1002 again and again never retries by itself, and touches no other CAPTCHA', { timeout: 120000 }, async (t) => {
  const { page, later } = await signInPage(t, 'image,tencent', 'late')
  const watched = watch(page)
  const other = () => page.locator('[data-captcha="image"]').evaluate(element => [element.dataset.state, element.querySelector('img')?.src.length > 100])
  const before = await other()
  for (let round = 1; round <= 3; round++) {
    await watched.pass(22)
    assert.deepEqual([(await watched.look()).state, (await watched.look()).code], ['failed', '1002'])
    // Left alone it stays as it is.
    await watched.pass(20)
    assert.equal(await attempts(page), round)
    assert.deepEqual(await other(), before)
    if (round < 3) {
      await retry(page)
      await page.waitForFunction(n => window.tencent.count === n, round + 1)
    }
  }
  await load(page)
  await retry(page)
  await reaches(page, 'ready')
  await solve(page)
  await reaches(page, 'verified')
  // Its own end after that is an end like every other provider's.
  await later(121)
  await page.clock.fastForward(121_000)
  await page.waitForFunction(() => ['initializing', 'ready'].includes(document.querySelector('[data-captcha="tencent"]').dataset.state))
  await part(page).getByText('This verification has expired. Verify again.', { exact: true }).waitFor()
  assert.equal(await attempts(page), 5)
  await timeline('sign-in-repeated', page, watched)
})

test('sign-in page: a script that says nothing at all ends after thirty seconds, and 1006 is told apart', { timeout: 90000 }, async (t) => {
  const { page } = await signInPage(t, 'tencent', 'silent')
  const watched = watch(page)
  const waiting = await watched.until(27)
  if (waiting.second < 30) assert.equal(waiting.state, 'initializing')
  await watched.until(33)
  await part(page).getByText('The verification widget did not appear. Retry.', { exact: true }).waitFor()
  await page.evaluate(() => {
    window.tencent.kind = 'refused'
    window.tencent.loaded = true
  })
  for (const count of [2, 3, 4]) {
    if (count === 4) {
      await page.evaluate(() => {
        window.tencent.kind = 'at-once'
      })
    }
    await retry(page)
    await page.waitForFunction(count => window.tencent.count === count, count)
    await watched.pass(1)
    await part(page).getByText(/\(1006\).*temporary network or service problem, or a setting of this site/).waitFor()
    assert.equal((await watched.look()).code, '1006')
  }
  assert.deepEqual(await page.evaluate(() => window.tencent.destroyed.slice(1)), [1, 1, 1, 1], 'each ended once')
  await timeline('sign-in-silent-and-1006', page, watched)
})

test('sign-in page: what a frame of Tencent shows is neither read nor taken for an answer', { timeout: 60000 }, async (t) => {
  const { page } = await signInPage(t, 'tencent', 'own-frame')
  const watched = watch(page)
  await load(page)
  await reaches(page, 'ready')
  await watched.pass(5)
  const now = await watched.look()
  // The page cannot know the 1002 in there: it claims neither an error nor
  // success, and sign-in still waits for a genuine answer.
  assert.deepEqual([now.state, now.code], ['ready', null])
  assert.equal(await part(page).getByText(/Verified|1002/).count(), 0)
  await timeline('sign-in-error-inside-a-frame', page, watched)
})

test('console test: 1002, a late challenge and a fresh attempt are three different things', { timeout: 120000 }, async (t) => {
  const { context, origin } = await open(t, 'none')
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
  for (const kind of ['late', 'layer']) {
    const page = await context.newPage()
    await page.addInitScript((kind) => {
      window.tencentKind = kind
    }, kind)
    await page.clock.install()
    await page.goto(origin + '/captcha-settings/test-window.html#provider=tencent')
    await page.waitForFunction(() => window.tencent?.count)
    const watched = watch(page)
    const stages = () => page.locator('.console-policy-row').evaluateAll(list => list.map(row => row.lastChild.textContent).slice(-6).join(' | '))
    const until = async (wanted) => {
      let now
      for (let i = 0; i < 60; i++) {
        now = await stages()
        if (now === wanted) return
        await page.waitForTimeout(150)
      }
      assert.equal(now, wanted)
    }
    await watched.until(22)
    await until('Passed | Failed | Waiting | Waiting | Waiting | Failed')
    await part(page).getByText(why1002, { exact: true }).waitFor()
    await page.getByRole('alert').getByText(/"the call to show\(\) timed out" and gives no cause; it is not proof of a wrong key/).waitFor()
    await load(page)
    await watched.pass(4)
    await page.evaluate(() => window.tencent.old[0].solve())
    await watched.pass(2)
    await until('Passed | Failed | Waiting | Waiting | Waiting | Failed')
    await retry(page)
    await until('Passed | Shown; confirmed once completed | Waiting | Waiting | Waiting | Waiting')
    await watched.look()
    await solve(page)
    await until('Passed | Passed | Passed | Passed | Passed | Passed')
    await timeline('console-1002-' + kind, page, watched)
    await page.close()
  }
})

// The module that ends the attempts, alone in a page: how often an ended SDK
// object is still spoken to, and what is left of it later. Counted on stand-in
// objects; which elements the genuine script adds, and where, is not known
// beyond the class name Tencent documents.
async function alone(t) {
  const browser = await requireTool('playwright').chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const page = await browser.newPage()
  await page.clock.install()
  await page.setContent('<main><div class="plus-tencent-embed"></div></main><div id="there-before"></div><iframe id="other"></iframe>')
  await page.evaluate(() => {
    window.count = { timers: 0, observers: 0 }
    const { setTimeout: set, clearTimeout: clear, MutationObserver: Observer } = window
    const mine = new Set()
    window.setTimeout = (fn, ms, ...more) => {
      const id = set((...a) => {
        mine.delete(id) && window.count.timers--
        fn(...a)
      }, ms, ...more)
      if (ms > 1000) mine.add(id) && window.count.timers++
      return id
    }
    window.clearTimeout = (id) => {
      if (mine.delete(id)) window.count.timers--
      clear(id)
    }
    window.MutationObserver = class extends Observer {
      observe(...a) {
        window.count.observers++
        super.observe(...a)
      }

      disconnect() {
        window.count.observers--
        super.disconnect()
      }
    }
    window.calls = []
    // An ended attempt; own(): the layer it opens later, if it ever does.
    window.ended = (answered) => {
      const n = window.calls.push(0) - 1
      const own = { layer: null }
      attempts.endAttempt({
        destroy() {
          window.calls[n]++
          own.layer?.remove()
        }
      }, answered)
      return own
    }
    window.layer = (where = document.body) => {
      const element = document.createElement('div')
      element.className = 'tcaptcha-transform'
      where.append(element)
      return element
    }
  })
  const root = fileURLToPath(new URL('../ui/tencent-attempts.js', import.meta.url))
  await page.addScriptTag({ content: buildSync({ entryPoints: [root], bundle: true, format: 'iife', globalName: 'attempts', write: false }).outputFiles[0].text })
  // The test's own tools watch the page as well.
  await page.evaluate(() => Object.assign(window.count, { timers: 0, observers: 0 }))
  const spoken = async (action) => {
    const before = await page.evaluate(() => window.calls.reduce((a, b) => a + b, 0))
    await page.evaluate(action)
    await page.clock.runFor(1)
    return await page.evaluate(() => window.calls.reduce((a, b) => a + b, 0)) - before
  }
  return { page, spoken, left: () => page.evaluate(() => window.count) }
}

test('ended attempts are let go: no replay over the history of the page', { timeout: 60000 }, async (t) => {
  const { page, spoken, left } = await alone(t)
  assert.equal(await spoken(() => {
    for (let i = 0; i < 100; i++) window.ended()
  }), 100, 'each is ended once')
  assert.deepEqual(await left(), { timers: mostKept, observers: 1 })
  // The challenge of the attempt that counts opens three times.
  for (let i = 0; i < 3; i++) {
    assert.equal(await spoken(() => {
      window.current = window.layer()
    }), mostKept)
    assert.equal(await page.evaluate(() => window.current.isConnected), true, 'it is not theirs')
  }
  // Later nothing is kept, spoken to or watched, however long the page stays.
  await page.clock.runFor(lateMs)
  assert.deepEqual(await left(), { timers: 0, observers: 0 })
  assert.equal(await spoken(() => {
    window.layer()
    window.layer()
  }), 0)
  assert.equal(await page.evaluate(() => Math.max(...window.calls)), 4)
  // One that was answered was complete: it is not waited for at all.
  assert.equal(await spoken(() => window.ended(true)), 1)
  assert.deepEqual(await left(), { timers: 0, observers: 0 })
  assert.equal(await page.evaluate(() => document.querySelectorAll('.tcaptcha-transform, #other').length), 6, 'nothing of others was taken away')
})

test('a late layer goes with its own attempt, and only with that', { timeout: 60000 }, async (t) => {
  const { page, spoken, left } = await alone(t)
  await page.evaluate(() => {
    window.first = window.ended()
    window.second = window.ended()
  })
  // Asked from the latest on; the owner is let go with it.
  assert.equal(await spoken(() => {
    window.first.layer = window.layer()
  }), 2)
  assert.equal(await page.evaluate(() => window.first.layer.isConnected), false)
  assert.deepEqual(await left(), { timers: 1, observers: 1 })
  // The widget in its own place in the form is not a layer over the page.
  assert.equal(await spoken(() => window.layer(document.querySelector('.plus-tencent-embed'))), 0)
  // A made-up layout: the layer inside an element that was there before.
  assert.equal(await spoken(() => {
    window.second.layer = window.layer(document.getElementById('there-before'))
  }), 1)
  assert.equal(await page.evaluate(() => window.second.layer.isConnected), false)
  assert.deepEqual(await left(), { timers: 0, observers: 0 })
})

test('sign-in page: ten failed attempts, one late script, one answer', { timeout: 180000 }, async (t) => {
  const { page } = await signInPage(t, 'tencent', 'layer')
  const sent = []
  page.on('request', request => /login\/challenge$/.test(request.url()) && /"action":"verify"/.test(request.postData() || '') && sent.push(request.postData()))
  const watched = watch(page)
  for (let round = 1; round <= 10; round++) {
    await watched.pass(22)
    assert.equal((await watched.look()).code, '1002')
    // Failed: ended once, and left alone after that.
    assert.deepEqual(await page.evaluate(() => window.tencent.destroyed.slice(1)), Array(round).fill(1))
    await retry(page)
    await page.waitForFunction(n => window.tencent.count === n, round + 1)
  }
  // Everything arrives at once: ten old layers, and the control that counts.
  await load(page)
  await reaches(page, 'ready')
  await watched.pass(1)
  assert.deepEqual([(await watched.look()).controls, (await watched.look()).layers], [1, 0])
  const after = await page.evaluate(() => window.tencent.destroyed.slice(1))
  assert.deepEqual(after, Array(10).fill(2), 'each told once more; the current one was not ended')
  // The current attempt's own layer, five times: nobody is left to be told.
  for (let i = 0; i < 5; i++) {
    await page.evaluate(() => {
      const element = document.createElement('div')
      element.className = 'tcaptcha-transform'
      document.body.append(element)
    })
    assert.equal(await page.locator('.tcaptcha-transform').count(), 1)
    await page.evaluate(() => document.querySelector('.tcaptcha-transform').remove())
  }
  assert.deepEqual(await page.evaluate(() => window.tencent.destroyed.slice(1)), after)
  // Every old callback speaks once more; only the answer of the new one is sent.
  await page.evaluate(() => window.tencent.old.slice(0, 10).forEach(old => old.solve()))
  await watched.pass(1)
  assert.deepEqual([(await watched.look()).state, sent.length], ['ready', 0])
  await solve(page)
  await reaches(page, 'verified')
  await page.evaluate(() => window.tencent.old[10].solve())
  await page.clock.fastForward(1000)
  assert.equal(sent.length, 1)
  assert.match(sent[0], /ticket-of-attempt-11-/)
  await timeline('sign-in-ten-attempts', page, watched)
})
