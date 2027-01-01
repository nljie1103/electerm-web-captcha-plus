// The vendor-login scenarios in the browser (proxy-browser.js): every vendor on
// the sign-in page and in the console's test window. The page, the sign-in, the
// sessions, Nginx and the extension are real; the widgets and the vendors'
// services are SIMULATED (vendor-widgets.js, vendor-server.js). Each vendor and
// surface gets a line of its own beginning with "ROW".
import { widgets } from './vendor-widgets.js'

const vendors = ['turnstile', 'recaptcha', 'hcaptcha', 'tencent', 'geetest']
const must = (ok, what) => {
  if (!ok) throw new Error(what)
}
export async function simulateWidgets(context) {
  await context.route(url => Object.hasOwn(widgets, url.host), route => route.fulfill({ contentType: 'application/javascript', body: widgets[new URL(route.request().url()).host] }))
}

const part = (page, vendor) => page.locator('[data-captcha="' + vendor + '"]')
const reaches = (page, vendor, state, timeout = 20000) => page.locator('[data-captcha="' + vendor + '"][data-state="' + state + '"]').waitFor({ timeout })
const press = (page, vendor, outcome) => page.getByRole('button', { name: vendor + ' ' + outcome, exact: true }).click()
// What the visitor reads there, without the names and the buttons.
const says = async (page, vendor) => (await part(page, vendor).locator('.plus-captcha-expired, .plus-captcha-status, .ant-alert, small').allInnerTexts()).concat(await part(page, vendor).innerText()).map(text => text.replace(/\s+/g, ' ').trim()).find(text => /[a-z]\.|failed|Failed/.test(text)) || ''
const states = page => page.locator('[data-captcha]').evaluateAll(list => Object.fromEntries(list.map(el => [el.dataset.captcha, el.dataset.state])))

/** A sign-in page with every vendor: the right answer for each. */
export async function solveAll(page) {
  for (const name of vendors) {
    await reaches(page, name, 'ready')
    await press(page, name, 'right')
    await reaches(page, name, 'verified')
  }
}

// Every vendor is needed at once. `early` are solved first and expire while the
// others still hold; each comes back alone, and the sign-in then succeeds.
async function login(page, r, early, seconds) {
  await simulateWidgets(page.context())
  await page.goto(r.origin + '/')
  const late = vendors.filter(name => !early.includes(name))
  const told = {}
  for (const name of vendors) await reaches(page, name, 'ready')
  const solve = async (name) => {
    for (const outcome of ['wrong', 'stale']) {
      const others = await states(page)
      await press(page, name, outcome)
      // An answer that is too old may bring the next challenge by itself.
      const again = part(page, name).getByText('Retry this CAPTCHA', { exact: true })
      const renewed = part(page, name).locator('.plus-captcha-expired')
      await again.or(renewed).first().waitFor({ timeout: 20000 })
      told[outcome + ':' + name] = (await says(page, name)).replace(' Retry this CAPTCHA', '')
      const now = await states(page)
      for (const other of vendors) if (other !== name) must(now[other] === others[other], other + ' changed from ' + others[other] + ' to ' + now[other] + ' when ' + name + ' failed')
      if (await again.count()) await again.click()
      await reaches(page, name, 'ready')
    }
    await press(page, name, 'right')
    await reaches(page, name, 'verified')
  }
  for (const name of early) await solve(name)
  const first = Date.now()
  await page.waitForTimeout(Math.min(25000, seconds * 400))
  must(await page.getByRole('button', { name: 'Sign in', exact: true }).isDisabled(), 'the sign-in is open before every CAPTCHA is done')
  for (const name of late) await solve(name)
  for (const name of early) {
    await page.locator('[data-captcha="' + name + '"]:not([data-state="verified"])').waitFor({ timeout: seconds * 1000 + 15000 })
    must(Date.now() - first >= (seconds - 12) * 1000, name + ' expired too early')
  }
  const now = await states(page)
  for (const name of late) must(now[name] === 'verified', name + ' lost its verification with the others: ' + now[name])
  for (const name of early) {
    const retry = part(page, name).getByText('Retry this CAPTCHA', { exact: true })
    if (await retry.count()) await retry.click()
    await reaches(page, name, 'ready')
    await press(page, name, 'right')
    await reaches(page, name, 'verified')
  }
  await page.getByText('Complete every CAPTCHA · 5/5', { exact: true }).waitFor()
  await page.getByLabel('Password', { exact: true }).fill(r.password)
  const signedIn = page.waitForResponse(res => res.url() === r.origin + '/api/get-constants' && res.status() === 200, { timeout: 60000 })
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await signedIn
  return early.map(name => `ROW ${r.visitor} login ${name}: shown; refused answer told "${told['wrong:' + name]}"; old answer told "${told['stale:' + name]}"; retried alone and verified; expired after ${seconds} s while ${late.join(', ')} held; verified again; signed in [SIMULATED vendor]`)
}

// The section "Login hostnames" of the console: {current, canonical, alert,
// here: {vendor: whether the name in use is on its list}}.
async function hostnames(page, r) {
  await page.reload()
  const inside = page.getByRole('heading', { name: 'Login security', exact: true })
  const door = page.getByLabel('Electerm password', { exact: true })
  await inside.or(door).first().waitFor()
  if (await door.isVisible()) {
    await door.fill(r.password)
    await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
  }
  await inside.waitFor()
  await page.getByRole('navigation', { name: 'Settings navigation' }).getByRole('button', { name: 'CAPTCHA', exact: true }).click()
  const section = page.locator('section', { has: page.getByRole('heading', { name: 'Login hostnames', exact: true }) })
  await section.waitFor()
  const [current, canonical] = await section.locator('dl dd').allInnerTexts()
  const here = await section.locator('tbody tr[data-row-key]').evaluateAll(list => Object.fromEntries(list.map(row => [row.dataset.rowKey, row.cells[3].innerText])))
  return { current, canonical, here, alert: await section.locator('.ant-alert-error').count() > 0 }
}

// Google and hCaptcha first, then the other three.
export const vendorActions = {
  'vendor-login': async (page, r) => [
    ...await login(page, r, ['recaptcha', 'hcaptcha'], Number(r.expect)),
    ...await (async () => {
      await page.context().clearCookies()
      return login(page, r, ['turnstile', 'tencent', 'geetest'], Number(r.expect))
    })()
  ],
  // The console's list of login hostnames, whatever Nginx passes on as Host.
  async 'vendor-hostnames'(page, r, { signIn, openConsole }) {
    await simulateWidgets(page.context())
    await signIn(page, r)
    await openConsole(page, r)
    const { current, canonical, alert, here } = await hostnames(page, r)
    must(current === r.domain && canonical === r.domain, 'the console names ' + current + ', canonical ' + canonical)
    must(!alert && vendors.every(name => here[name] === 'Listed'), 'the console calls this hostname not authorized: ' + JSON.stringify(here))
    return ['the console shows ' + current + ', listed for all five [SIMULATED vendors]']
  },
  // Three names of one deployment without PUBLIC_ORIGIN, with ALTCHA until
  // everybody is signed in: the first is listed for every vendor, the second
  // for Turnstile only, the third for none.
  async hostnames(page, r, { signIn, openConsole }) {
    const names = [r.domain, ...r.other.split(',')]
    const pages = []
    for (const domain of names) {
      const own = domain === r.domain ? page : await (await page.context().browser().newContext({ locale: 'en-US', ignoreHTTPSErrors: true, viewport: { width: 1280, height: 900 } })).newPage()
      const at = { ...r, domain, origin: 'https://' + domain }
      await signIn(own, at)
      await openConsole(own, at)
      pages.push([own, at])
    }
    const saved = await page.evaluate(async (CAPTCHA_TYPE) => {
      const { revision } = await (await fetch('/captcha-settings/api')).json()
      return (await fetch('/captcha-settings/api/save', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ revision, patch: { CAPTCHA_TYPE } }) })).status
    }, vendors.join(','))
    must(saved === 200, 'the console did not save the five vendors: ' + saved)
    const done = []
    for (const [i, [own, at]] of pages.entries()) {
      const { current, canonical, alert, here } = await hostnames(own, at)
      const listed = vendors.filter(name => here[name] === 'Listed')
      const wanted = [vendors, ['turnstile'], []][i]
      must(current === at.domain && canonical === 'Not set', at.domain + ': the console names ' + current + ', canonical ' + canonical)
      must(listed.join() === wanted.join() && vendors.every(name => wanted.includes(name) || here[name] === 'Not listed'), at.domain + ': ' + JSON.stringify(here))
      must(alert === (i > 0), at.domain + ': the warning is ' + (alert ? '' : 'not ') + 'shown')
      done.push(at.domain + ': shown as itself, listed for ' + (listed.join(', ') || 'none') + (alert ? ', with the warning' : ''))
    }
    return done
  },
  async 'vendor-console'(page, r, { signIn, openConsole }) {
    const done = []
    await simulateWidgets(page.context())
    await signIn(page, r)
    await openConsole(page, r)
    const open = async (name) => {
      const tab = await page.context().newPage()
      await tab.goto(r.origin + '/captcha-settings/test-window.html#provider=' + name)
      await reaches(tab, name, 'ready')
      return tab
    }
    const verdict = tab => tab.locator('.console-test-stages').innerText().then(text => text.replace(/\s+/g, ' '))
    // The stage "Token accepted by the provider when this server asked", with
    // the reason that stands behind it.
    const ends = async (tab, wanted) => {
      let text
      for (let i = 0; i < 80; i++) {
        text = await verdict(tab)
        const [, reason, state] = /Token accepted by the provider when this server asked(?: · (.*?))? (Waiting|Failed|Passed) Complete/.exec(text) || []
        if (state === wanted) return reason || ''
        await tab.waitForTimeout(250)
      }
      throw new Error('the test did not end with "' + wanted + '": ' + text)
    }
    for (const [i, name] of vendors.entries()) {
      // A second window with another vendor: what happens in one stays in it.
      const neighbour = await open(vendors[(i + 1) % vendors.length])
      const before = await verdict(neighbour)
      const tab = await open(name)
      const told = {}
      for (const outcome of ['wrong', 'stale']) {
        await press(tab, name, outcome)
        const renewed = part(tab, name).locator('.plus-captcha-expired')
        const failed = tab.locator('.console-test-stages').getByText('Failed', { exact: true }).first()
        await failed.or(renewed).first().waitFor({ timeout: 20000 })
        must(!/Server verification passed/.test(await verdict(tab)), name + ': success is shown for a refused answer')
        if (await renewed.count()) told[outcome] = await says(tab, name)
        else {
          told[outcome] = await ends(tab, 'Failed') || await says(tab, name)
          await tab.waitForTimeout(1500)
          await tab.getByRole('button', { name: 'Start again', exact: true }).click()
        }
        await reaches(tab, name, 'ready')
      }
      await press(tab, name, 'right')
      await tab.getByText(/Server verification passed, configuration revision /).waitFor({ timeout: 20000 })
      await ends(tab, 'Passed')
      must(await verdict(neighbour) === before, 'the other test window changed')
      done.push(`ROW ${r.visitor} console ${name}: shown; refused answer told "${told.wrong}"; old answer told "${told.stale}"; started again and passed; a second window unaffected [SIMULATED vendor]`)
      await tab.close()
      await neighbour.close()
      await page.waitForTimeout(1500)
    }
    return done
  }
}
