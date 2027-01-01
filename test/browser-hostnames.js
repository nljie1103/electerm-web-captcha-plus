// The login hostnames on the console's CAPTCHA page, seen by a real browser
// behind an HTTPS proxy: the name in use is the one in the address bar,
// whatever the proxy passes on as Host. No vendor is contacted.
import assert from 'node:assert/strict'
import { execFileSync, fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises'
import { request as httpRequest } from 'node:http'
import { createServer } from 'node:https'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { host } from './host.js'
import { functionalLimits } from './limits-env.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
const password = 'hostname-test-password'

async function open(t, { publicOrigin, rewriteHost }) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-hostnames-'))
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
  execFileSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', join(dir, 'k'), '-out', join(dir, 'c'), '-days', '2', '-subj', '/CN=app.example.com'], { stdio: 'ignore' })
  let backend = 0
  const seen = new Set()
  const proxy = createServer({ key: await readFile(join(dir, 'k')), cert: await readFile(join(dir, 'c')) }, (req, res) => {
    const headers = { ...req.headers, ...(rewriteHost ? { host: '127.0.0.1:' + backend } : {}), 'x-forwarded-host': 'forged.example.net' }
    seen.add(headers.host)
    const up = httpRequest({ host: '127.0.0.1', port: backend, method: req.method, path: req.url, headers }, (answer) => {
      res.writeHead(answer.statusCode, answer.headers)
      answer.pipe(res)
    })
    up.on('error', () => res.destroy())
    req.pipe(up)
  }).listen(0, '127.0.0.1')
  await once(proxy, 'listening')
  t.after(() => {
    proxy.closeAllConnections()
    proxy.close()
  })
  const at = name => 'https://' + name + ':' + proxy.address().port
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ...functionalLimits, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: join(dir, 'settings'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: publicOrigin ? at(publicOrigin) : '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: 'image' }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited: ' + code)
  })])
  backend = port
  return { at, seen, direct: 'http://127.0.0.1:' + port }
}

async function signIn(context, origin) {
  const page = await context.newPage()
  await page.goto(origin + '/')
  await page.getByRole('textbox', { name: 'Enter the characters in the image' }).fill('ABCD2')
  await page.getByRole('button', { name: 'Verify characters', exact: true }).click()
  await page.locator('[data-captcha="image"][data-state="verified"]').waitFor()
  await page.getByPlaceholder('Password', { exact: true }).fill(password)
  const signedIn = page.waitForResponse(r => r.url() === origin + '/api/get-constants' && r.status() === 200)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await signedIn
  await openConsole(page, origin)
  return page
}
async function openConsole(page, origin) {
  await page.goto(origin + '/captcha-settings/')
  const door = page.getByLabel('Electerm password', { exact: true })
  const inside = page.getByRole('heading', { name: 'Login security', exact: true })
  await door.or(inside).first().waitFor()
  if (await door.isVisible()) {
    await door.fill(password)
    await page.getByRole('button', { name: 'Open the security console', exact: true }).click()
  }
  await inside.waitFor()
}

// What the section says, read as a person would: {name in use, canonical, rows, alert}.
async function shown(page, origin) {
  await openConsole(page, origin)
  await page.getByRole('button', { name: /^CAPTCHA/ }).first().click()
  const section = page.locator('section', { has: page.getByRole('heading', { name: 'Login hostnames', exact: true }) })
  await section.waitFor()
  const facts = await section.locator('dl dd').allInnerTexts()
  const rows = {}
  for (const row of await section.locator('tbody tr[data-row-key]').all()) {
    const cells = await row.locator('td').allInnerTexts()
    rows[await row.getAttribute('data-row-key')] = { expected: cells[1].split('\n').filter(Boolean), source: cells[2], here: cells[3], fallback: cells[4] }
  }
  return { tag: await section.locator('.plus-security-heading .ant-tag').innerText(), current: facts[0], canonical: facts[1], rows, alert: await section.locator('.ant-alert-error').count() }
}

const keys = { TURNSTILE_SITE_KEY: 'fixture-site-key', TURNSTILE_SECRET_KEY: 'fixture-secret-key', GEETEST_ID: 'fixture', GEETEST_KEY: 'fixture-geetest-key' }
// Asked by the page itself: only the browser knows these names.
const ask = (page, path, data) => page.evaluate(async ([path, data]) => {
  const answer = await fetch(path, data && { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(data) })
  return { status: answer.status, data: await answer.json() }
}, [path, data])
async function choose(page, settings) {
  const { data: { revision } } = await ask(page, '/captcha-settings/api')
  const answer = await ask(page, '/captcha-settings/api/save', { revision, patch: { CAPTCHA_TYPE: 'image,turnstile,geetest', ...keys, ...settings } })
  assert.equal(answer.status, 200, JSON.stringify(answer.data))
}

async function browse(t) {
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH, args: ['--no-proxy-server', '--host-resolver-rules=MAP *.example.com 127.0.0.1, MAP *.example.net 127.0.0.1, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] })
  t.after(() => browser.close())
  return () => browser.newContext({ locale: 'en-US', ignoreHTTPSErrors: true, viewport: { width: 1200, height: 1400 } })
}

test('a proxy that rewrites Host: the public name is shown and judged, not the upstream address', { timeout: 120000 }, async (t) => {
  const site = await open(t, { publicOrigin: 'app.example.com', rewriteHost: true })
  const context = await browse(t)
  const origin = site.at('app.example.com')
  const page = await signIn(await context(), origin)
  await choose(page, { TURNSTILE_HOSTNAME: 'app.example.com' })
  const view = await shown(page, origin)
  assert.deepEqual([...site.seen].map(name => name.split(':')[0]), ['127.0.0.1'], 'the proxy did rewrite it')
  assert.deepEqual([view.tag, view.current, view.canonical, view.alert], ['app.example.com', 'app.example.com', 'app.example.com', 0])
  assert.deepEqual(view.rows.turnstile, { expected: ['app.example.com · not confirmed yet'], source: 'login hostnames setting', here: 'Listed', fallback: 'Turned off' })
  assert.deepEqual([view.rows.geetest.source, view.rows.geetest.here], ['PUBLIC_ORIGIN', 'Listed'])
  // A list without this name: now it is this name that is told, and truly refused.
  await choose(page, { TURNSTILE_HOSTNAME: 'login.example.com' })
  const refused = await shown(page, origin)
  assert.deepEqual([refused.current, refused.rows.turnstile.here, refused.rows.turnstile.fallback, refused.alert], ['app.example.com', 'Not listed', 'Prohibited: this hostname is not listed', 1])
  const visitor = await (await context()).newPage()
  await visitor.goto(origin + '/')
  assert.equal((await ask(visitor, '/api/login/challenge', {})).status, 403)
})

test('a proxy that keeps Host: an alias, a name nobody listed and the address itself', { timeout: 120000 }, async (t) => {
  const site = await open(t, { rewriteHost: false })
  const context = await browse(t)
  const pages = {}
  for (const origin of [site.at('app.example.com'), site.at('alias.example.com'), site.at('other.example.net'), site.direct]) pages[origin] = await signIn(await context(), origin)
  await choose(pages[site.direct], { TURNSTILE_HOSTNAME: 'app.example.com alias.example.com' })
  for (const [origin, name, here] of [
    [site.at('app.example.com'), 'app.example.com', 'Listed'],
    [site.at('alias.example.com'), 'alias.example.com', 'Listed'],
    [site.at('other.example.net'), 'other.example.net', 'Not listed'],
    [site.direct, '127.0.0.1', 'Not listed']
  ]) {
    const view = await shown(pages[origin], origin)
    assert.deepEqual([view.tag, view.current, view.canonical], [name, name, 'Not set'], origin)
    assert.equal(view.rows.turnstile.here, here, origin)
    assert.equal(view.alert, here === 'Listed' ? 0 : 1)
    // Nothing says which hostname the other one may be solved on.
    assert.deepEqual([view.rows.geetest.expected, view.rows.geetest.here], [['Not configured'], 'Cannot be decided'])
    assert.ok(view.rows.turnstile.expected.every(line => line.endsWith('not confirmed yet')))
  }
})
