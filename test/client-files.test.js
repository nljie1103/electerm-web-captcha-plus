// The login page's built files over HTTP: cacheable for good, compressed,
// a fixed list, and nothing that belongs to a visitor.
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, request } from 'node:http'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, test } from 'node:test'
import { brotliDecompressSync, gunzipSync } from 'node:zlib'
import { acceptedEncoding, clientDirectory, inlineScripts, mountClientFiles, readClientFiles } from '../login/client-files.js'
import { fetchChallenge, vendorOrigins } from '../ui/early.js'
import { sdkProviders, sdkUrl } from '../ui/sdk-loader.js'
import { host } from './host.js'

const express = createRequire(join(host, 'package.json'))('express')
const built = readClientFiles()
const form = [...built.files.keys()].find(name => name.startsWith('form-'))
let server
const get = (path, headers = {}) => new Promise((resolve, reject) => {
  request({ port: server.address().port, path, headers }, async (res) => {
    const chunks = []
    for await (const chunk of res) chunks.push(chunk)
    resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) })
  }).on('error', reject).end()
})

before(async () => {
  const app = express()
  mountClientFiles(app, built)
  server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
})
after(() => server.close())

test('a built release has the files by which installers since v0.8 recognize it', () => {
  // scripts/manager/deploy.py, also in the copy of an earlier release that
  // installs this one or that this one rolls back to.
  for (const name of ['form.js', 'settings/native.js', 'settings/isolated-test.js']) assert.ok(existsSync(new URL('../' + name, import.meta.url)), name)
})

test('every built file is immutable, typed and identical in every encoding', async () => {
  for (const name of built.files.keys()) {
    const path = '/api/login/client/' + name
    const plain = await get(path)
    assert.equal(plain.status, 200)
    assert.equal(plain.headers['cache-control'], 'public, max-age=31536000, immutable')
    assert.equal(plain.headers['x-content-type-options'], 'nosniff')
    assert.equal(plain.headers.vary, 'Accept-Encoding')
    assert.match(plain.headers['content-type'], name.endsWith('.js') ? /^text\/javascript/ : /^text\/html/)
    assert.deepEqual(plain.body, readFileSync(join(clientDirectory, name)))
    const br = await get(path, { 'Accept-Encoding': 'gzip, deflate, br' })
    const gzip = await get(path, { 'Accept-Encoding': 'gzip' })
    assert.deepEqual([br.headers['content-encoding'], gzip.headers['content-encoding']], ['br', 'gzip'])
    assert.deepEqual(brotliDecompressSync(br.body), plain.body)
    assert.deepEqual(gunzipSync(gzip.body), plain.body)
    assert.ok(br.body.length < plain.body.length)
    assert.equal(new Set([plain, br, gzip].map(r => r.headers.etag)).size, 3, 'one tag per representation')
    const again = await get(path, { 'Accept-Encoding': 'br', 'If-None-Match': br.headers.etag })
    assert.deepEqual([again.status, again.body.length], [304, 0])
  }
})

test('encodings are chosen as the browser accepts them', () => {
  const file = { br: Buffer.from('b'), gzip: Buffer.from('g') }
  assert.equal(acceptedEncoding('br;q=0, gzip', file), 'gzip')
  assert.equal(acceptedEncoding('gzip;q=0.5, br;q=0.1', file), 'br')
  assert.equal(acceptedEncoding('identity', file), null)
  assert.equal(acceptedEncoding(undefined, file), null)
  assert.equal(acceptedEncoding('br', { gzip: file.gzip }), null)
})

test('only the files of this build are served, whatever the path says', async () => {
  for (const name of ['', '..%2fpackage.json', '../index.js', form + '.br', 'frame.html', form.replace(/-.*/, '-AAAAAAAA.js')]) assert.equal((await get('/api/login/client/' + name)).status, 404, name)
})

test('the Tianai document runs only its own scripts, in an opaque origin without network', async () => {
  const { headers, body } = await get('/api/login/client/' + built.frame)
  const policy = headers['content-security-policy']
  assert.match(policy, /^sandbox allow-scripts; default-src 'none'; script-src 'sha256-[^']+' 'sha256-[^']+' 'wasm-unsafe-eval';/)
  assert.match(policy, /connect-src 'none'/)
  assert.match(policy, /frame-ancestors 'self'/)
  const html = body.toString('utf8')
  assert.equal(html.split('<script>').length - 1, 2)
  assert.equal(inlineScripts(html).length, 2)
  assert.throws(() => inlineScripts('<script>let a'), /npm run build/)
  assert.deepEqual(inlineScripts('<p></p><script>a</script><script>b</script>'), ['a', 'b'])
  // Everything outside its own scripts and styles.
  const outside = tag => text => text.split('<' + tag + '>').map((piece, i) => i ? piece.slice(piece.indexOf('</' + tag + '>') + tag.length + 3) : piece).join('')
  const markup = outside('style')(outside('script')(html)).replace(/ data-logo="data:[^"]*"/, '')
  assert.ok(markup.length < 500 && !/<(?:link|img|iframe)\b|\son[a-z]+=|https?:/.test(markup), 'nothing else to load')
  const old = await get('/api/login/captcha-assets/frame.html')
  assert.deepEqual([old.status, old.headers['cache-control'], old.headers['content-security-policy']], [200, 'no-cache', policy])
})

test('a missing or incomplete build is an error at startup, never a page without a form', () => {
  const dir = mkdtempSync(join(tmpdir(), 'client-files-'))
  try {
    assert.throws(() => readClientFiles(join(dir, 'missing')), /npm run build/)
    writeFileSync(join(dir, 'frame-0123456789abcdef.html'), '')
    assert.throws(() => readClientFiles(dir), /npm run build/)
    for (const name of readdirSync(clientDirectory)) writeFileSync(join(dir, name), readFileSync(join(clientDirectory, name)))
    writeFileSync(join(dir, 'secret.json'), '{}')
    rmSync(join(dir, 'frame-0123456789abcdef.html'))
    assert.deepEqual([...readClientFiles(dir).files.keys()].toSorted(), [...built.files.keys()].toSorted())
  } finally { rmSync(dir, { recursive: true, force: true }) }
})

test('the login form the host serves is the small loader of this build', () => {
  const loader = readFileSync(new URL('../form.js', import.meta.url), 'utf8')
  assert.ok(loader.length < 4096, 'the host sends it uncompressed on every visit: ' + loader.length)
  assert.ok(loader.includes('client/' + form))
  for (const [name, { body }] of built.files) assert.doesNotMatch(body.toString('utf8'), /\/captcha-settings\/api/, name + ' holds no console code')
})

test('connections are opened in advance only to the vendors of the challenge, where their SDK is', () => {
  const part = type => ({ type, tencentRegion: 'cn' })
  for (const type of sdkProviders) {
    const origins = vendorOrigins(part(type)).map(o => o.href)
    assert.equal(origins[0], new URL(sdkUrl(type, { region: 'cn', lang: 'en' })).origin, type)
    assert.deepEqual(vendorOrigins({ type: 'multiple', challenges: [{ type: 'image' }, part(type), { type: 'tianai' }] }).map(o => o.href), origins)
    assert.deepEqual(vendorOrigins({ ...part(type), fallback: true }), [])
  }
  assert.equal(vendorOrigins({ type: 'tencent', tencentRegion: 'intl' })[0].href, new URL(sdkUrl('tencent', { region: 'intl' })).origin)
  for (const local of [null, undefined, {}, { type: 'none' }, { type: 'image' }, { type: 'altcha' }, { type: 'multiple' }, { type: 'constructor' }]) assert.deepEqual(vendorOrigins(local), [])
})

test('the first challenge request asks for a new challenge, uncached, with a deadline', async (t) => {
  const seen = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    seen.push([url, options])
    return new Response('{"error":"rate-limited"}', { status: 429, headers: { 'Retry-After': '7' } })
  })
  assert.deepEqual(await fetchChallenge('/api/login/challenge'), { status: 429, ok: false, data: { error: 'rate-limited' }, retryAfter: 7 })
  const [[url, options]] = seen
  assert.equal(url, '/api/login/challenge')
  assert.deepEqual([options.method, options.cache, JSON.parse(options.body)], ['POST', 'no-store', { browser: true, refresh: true }])
  assert.ok(options.signal instanceof AbortSignal)
  t.mock.method(globalThis, 'fetch', (_url, { signal }) => new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(signal.reason))))
  const keep = setTimeout(() => {}, 1000)
  await assert.rejects(fetchChallenge('/x', 20), { name: 'TimeoutError' })
  clearTimeout(keep)
})
