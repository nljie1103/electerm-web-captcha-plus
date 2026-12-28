// Measures what a visitor waits for on the login page: a real Chromium, the
// official host's production build and this extension, with simulated vendor
// SDKs (local TLS servers under the vendors' names) behind a relay that adds
// round-trip time and limits bandwidth on every connection, TCP and TLS
// handshakes included. No vendor is contacted.
//
// Run: ELECTERM_WEB_DIR=<built host> CHROMIUM_PATH=<chromium> \
//   node tools/bench/login-page.js [--extension DIR] [--runs N]
//     [--profile lan,4g,weak] [--types turnstile,...]
// --extension measures another checkout (its built bundles are used), so two
// releases can be compared under the same conditions.
//
// Times are milliseconds after the host requests the login form
// (/api/login/form): everything before is the host's own page. Prints JSON
// with the median (and p95 for 20 runs or more). Simulated: SDK contents and
// network. Real: browser, host, extension, HTTP, TLS, caching.
import { execFileSync, fork } from 'node:child_process'
import { createHash, X509Certificate } from 'node:crypto'
import { once } from 'node:events'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import https from 'node:https'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'
import { createLink } from './link.js'

const root = fileURLToPath(new URL('../../', import.meta.url))
const { chromium } = createRequire(join(root, 'tools/test/package.json'))('playwright')
const host = resolve(process.env.ELECTERM_WEB_DIR || join(root, '../electerm-web'))
const { values: options } = parseArgs({ options: {
  extension: { type: 'string', default: root },
  runs: { type: 'string', default: '5' },
  profile: { type: 'string', default: '4g,weak' },
  types: { type: 'string', default: 'turnstile;turnstile,hcaptcha,recaptcha;image;altcha;image,turnstile;tianai' }
} })
const profiles = {
  'lan': { rttMs: 2, kbps: 1_000_000 },
  '4g': { rttMs: 80, kbps: 10_000 },
  'weak': { rttMs: 300, kbps: 1500 }
}
const keys = {
  TURNSTILE_SITE_KEY: 'bench-site-key-0001',
  TURNSTILE_SECRET_KEY: 'bench-secret-key-0001',
  TURNSTILE_HOSTNAME: 'login.example.com',
  HCAPTCHA_SITE_KEY: '12345678-1234-1234-1234-123456789abc',
  HCAPTCHA_SECRET_KEY: 'bench-secret-key-000000001',
  RECAPTCHA_PROJECT_ID: 'bench-project',
  RECAPTCHA_SITE_KEY: 'bench-recaptcha-site-key-01',
  RECAPTCHA_API_KEY: 'bench-recaptcha-api-key-01',
  RECAPTCHA_HOSTNAME: 'login.example.com',
  TENCENT_APP_ID: '1234567',
  TENCENT_APP_SECRET: 'bench-secret',
  TENCENT_SECRET_ID: 'bench-id',
  TENCENT_SECRET_KEY: 'bench-key',
  GEETEST_ID: 'bench-geetest-id',
  GEETEST_KEY: 'bench-geetest-key'
}

// The simulated SDKs. Sizes are in the order of the vendors' own compressed
// scripts; reCAPTCHA's loader fetches its script from a second origin.
const pad = bytes => '\n//' + 'x'.repeat(bytes)
const mark = (id, extra = '') => 'function(root){root.append(Object.assign(document.createElement("i"),{textContent:"' + id + '"}));(window.__marks??={})["' + id + '"]??=performance.timeOrigin+performance.now();' + extra + 'return 1}'
const sdks = {
  'challenges.cloudflare.com': () => 'window.turnstile={render:' + mark('turnstile') + ',remove(){},reset(){}};window.plusNativeReady_turnstile?.();' + pad(15_000),
  'js.hcaptcha.com': () => 'window.hcaptcha={render:' + mark('hcaptcha') + ',remove(){},reset(){}};window.plusNativeReady_hcaptcha?.();' + pad(100_000),
  'www.google.com': () => 'var s=document.createElement("script");s.crossOrigin="anonymous";s.src="https://www.gstatic.com/recaptcha/release.js";document.head.append(s);',
  'www.gstatic.com': () => 'window.grecaptcha={enterprise:{render:' + mark('recaptcha') + ',reset(){}}};window.plusNativeReady_recaptcha?.();' + pad(180_000),
  'turing.captcha.qcloud.com': () => 'window.TencentCaptcha=function(root){this.show=()=>(' + mark('tencent') + ')(root);this.destroy=()=>{}};' + pad(20_000),
  'static.geetest.com': () => 'window.initGeetest4=(o,cb)=>cb({onError(){},onSuccess(){},onReady(f){f()},appendTo:' + mark('geetest') + ',destroy(){}});' + pad(12_000)
}

const quantile = (list, q) => list.slice().sort((a, b) => a - b)[Math.min(list.length - 1, Math.floor(q * list.length))]
const summary = (list) => {
  const known = list.filter(n => Number.isFinite(n))
  if (!known.length) return null
  return known.length >= 20 ? { median: Math.round(quantile(known, 0.5)), p95: Math.round(quantile(known, 0.95)) } : Math.round(quantile(known, 0.5))
}

async function vendors(dir) {
  execFileSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', join(dir, 'k.pem'), '-out', join(dir, 'c.pem'), '-days', '2', '-subj', '/CN=bench.example', '-addext', 'subjectAltName=' + Object.keys(sdks).map(h => 'DNS:' + h).join(',')], { stdio: 'ignore' })
  const log = []
  const cert = readFileSync(join(dir, 'c.pem'))
  // Trusted by key: Chromium never caches answers it has a certificate error for.
  const spki = createHash('sha256').update(new X509Certificate(cert).publicKey.export({ type: 'spki', format: 'der' })).digest('base64')
  const server = https.createServer({ key: readFileSync(join(dir, 'k.pem')), cert }, (req, res) => {
    const name = String(req.headers.host).split(':')[0]
    const sdk = Object.hasOwn(sdks, name) ? sdks[name] : null
    const body = typeof sdk === 'function' ? sdk() : ''
    log.push({ url: 'https://' + name + req.url.split('?')[0], bytes: body.length })
    res.writeHead(sdk ? 200 : 404, { 'Content-Type': 'text/javascript', 'Cache-Control': 'public, max-age=3600', 'Access-Control-Allow-Origin': '*' })
    res.end(body)
  }).listen(0, '127.0.0.1')
  await once(server, 'listening')
  return { server, log, spki }
}

async function startHost(dir, types) {
  for (const name of ['dist', 'package.json', 'node_modules']) symlinkSync(join(host, name), join(dir, name))
  for (const name of ['home', 'db']) mkdirSync(join(dir, name), { mode: 0o700 })
  const entry = pathToFileURL(join(resolve(options.extension), 'index.js')).href
  writeFileSync(join(dir, 'config.js'), 'import { createExtension } from ' + JSON.stringify(entry) + '\nexport const extensions = [createExtension()]\n')
  const child = fork(join(root, 'test/serve.js'), [], {
    cwd: dir,
    env: { ...process.env, ...keys, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: 'bench-password', DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: types, TIANAI_TYPE: 'SLIDER', TIANAI_ALLOW_SYSTEM_JAVA: '1', RATE_LIMIT_ENABLED: '0' },
    stdio: ['ignore', 'pipe', 'inherit', 'ipc']
  })
  // The host logs every request it answers: method, URL, status, length.
  const log = []
  createInterface({ input: child.stdout }).on('line', (line) => {
    const match = /^(GET|POST) (\S+) (\d+) (\d+|-)/.exec(line)
    if (match) log.push({ url: match[1] + ' ' + match[2], bytes: Number(match[4]) || 0 })
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(() => Promise.reject(new Error('the host exited')))])
  return { child, port, log }
}

async function visit(page, url, types, logs) {
  for (const log of logs) log.length = 0
  const cdp = await page.context().newCDPSession(page)
  await cdp.send('Network.enable')
  const requests = new Map()
  cdp.on('Network.requestWillBeSent', (e) => {
    requests.set(e.requestId, { url: e.request.url, start: e.wallTime * 1000, mono: e.timestamp })
  })
  cdp.on('Network.loadingFinished', (e) => {
    const r = requests.get(e.requestId)
    if (r) r.end = r.start + (e.timestamp - r.mono) * 1000
  })
  await page.goto(url)
  const wait = { timeout: 45_000, polling: 10 }
  const ids = types.split(',')
  const failed = async (e) => {
    console.error(url, await page.evaluate(() => [JSON.stringify(window.__marks), document.querySelector('.plus-captcha-group')?.outerHTML.slice(0, 2000)]), logs.flat().filter(r => r.url.includes('login')))
    throw e
  }
  await page.waitForFunction((ids) => {
    const now = () => performance.timeOrigin + performance.now()
    const marks = window.__marks ??= {}
    if (document.querySelector('input[name=password]')) marks.form ??= now()
    const image = document.querySelector('.plus-character-row img')
    if (image?.complete && image.naturalWidth) marks.image ??= now()
    if (document.querySelector('altcha-widget input[type=checkbox]')) marks.altcha ??= now()
    if (document.querySelector('.plus-verification-waiting:enabled')) marks.tianai ??= now()
    return marks.form && ids.every(id => marks[id])
  }, ids, wait).catch(failed)
  let click = null
  if (ids.includes('tianai')) {
    click = await page.evaluate(() => {
      // The frame says when its widget can be used, in every version.
      addEventListener('message', (e) => {
        // Its origin is opaque, or the page's own in old versions.
        if (e.origin !== 'null' && e.origin !== location.origin) return
        if (e.data?.kind === 'ready') window.__marks.tianaiReady ??= performance.timeOrigin + performance.now()
      })
      window.__marks.click = performance.timeOrigin + performance.now()
      document.querySelector('.plus-verification-waiting').click()
      return window.__marks.click
    })
    await page.waitForFunction(() => window.__marks.tianaiReady, null, wait).catch(failed)
  }
  await page.waitForTimeout(100)
  const marks = await page.evaluate(() => window.__marks)
  const list = [...requests.values()]
  const form = list.find(r => r.url.endsWith('/api/login/form'))
  const sdk = list.filter(r => r.url.startsWith('https://') && r.end)
  // What reached a server because of the login form, in every frame.
  const served = logs.flat().filter(r => r.url.includes('/api/login') || r.url.startsWith('https://'))
  const assets = served.filter(r => !r.url.startsWith('POST'))
  const out = {
    formMs: marks.form - form.start,
    ...Object.fromEntries(ids.map(id => [id + 'Ms', marks[id] - form.start])),
    ...(ids.length > 1 ? { allMs: Math.max(...ids.map(id => marks[id])) - form.start } : {}),
    ...(click ? { clickToReadyMs: marks.tianaiReady - click } : {}),
    ...(sdk.length ? { sdkStartMs: Math.min(...sdk.map(r => r.start)) - form.start, sdkDownloadMs: Math.max(...sdk.map(r => r.end - r.start)) } : {}),
    requests: served.length,
    duplicates: assets.length - new Set(assets.map(r => r.url)).size,
    kilobytes: served.reduce((sum, r) => sum + r.bytes, 0) / 1000
  }
  await cdp.detach()
  return out
}

const report = { extension: JSON.parse(readFileSync(join(resolve(options.extension), 'package.json'), 'utf8')).version, runs: Number(options.runs), results: {} }
const work = mkdtempSync(join(tmpdir(), 'captcha-plus-page-'))
const link = createLink()
const vendor = await vendors(work)
const vendorRelay = await link.listen(vendor.server.address().port)
try {
  for (const types of options.types.split(';')) {
    const dir = mkdtempSync(join(work, 'host-'))
    const { child, port, log } = await startHost(dir, types)
    const relay = await link.listen(port)
    const browser = await chromium.launch({
      executablePath: process.env.CHROMIUM_PATH,
      // The host's 3D logo renders in software here and blocks the page for
      // over a second; real visitors have a GPU.
      args: ['--disable-3d-apis', '--ignore-certificate-errors-spki-list=' + vendor.spki, '--host-resolver-rules=' + Object.keys(sdks).map(h => 'MAP ' + h + ':443 127.0.0.1:' + vendorRelay.address().port).join(','), '--no-proxy-server']
    })
    try {
      for (const name of options.profile.split(',')) {
        Object.assign(link.state, profiles[name])
        const cold = []
        const warm = []
        for (let i = 0; i < report.runs; i++) {
          const context = await browser.newContext({ locale: 'en-US' })
          const url = 'http://127.0.0.1:' + relay.address().port + '/'
          for (const target of [cold, warm]) {
            const page = await context.newPage()
            target.push(await visit(page, url, types, [log, vendor.log]))
            await page.close()
          }
          await context.close()
        }
        const table = rows => Object.fromEntries(Object.keys(rows[0]).map(key => [key, summary(rows.map(r => r[key]))]))
        const scenario = report.results[types] ??= {}
        scenario[name] = { cold: table(cold), warm: table(warm) }
        console.error(report.extension, types, name, JSON.stringify(scenario[name]))
      }
    } finally {
      await browser.close()
      relay.close()
      child.kill('SIGKILL')
    }
  }
} finally {
  vendorRelay.close()
  vendor.server.close()
  rmSync(work, { recursive: true, force: true })
}
console.log(JSON.stringify(report, null, 2))
process.exit(0)
