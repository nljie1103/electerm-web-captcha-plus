// The download of the Java runtime (scripts/download.js) and its installation
// (scripts/install-runtime.js) through a server that behaves badly in every way
// this can be seen in the field. Real HTTPS with a certificate that is checked.
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { chmodSync, cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, symlinkSync, utimesSync, writeFileSync } from 'node:fs'
import https from 'node:https'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { download, DownloadError } from '../scripts/download.js'

const root = fileURLToPath(new URL('..', import.meta.url))
const body = randomBytes(3 * 1024 * 1024)
const sha256 = createHash('sha256').update(body).digest('hex')
const etag = '"fixture"'
let dir, server, port, cert
// One entry per request: what the server does; the last one stays.
let script = []
// The file of a single download, where the test knows it.
let target = null
let seen = []
// The parts of a file server that matter here.
const serve = (res, req, content = body, more = {}) => {
  const from = Number(/^bytes=(\d+)-$/.exec(req.headers.range || '')?.[1] || 0)
  const resumed = from > 0 && req.headers['if-range'] === etag
  res.writeHead(resumed ? 206 : 200, { 'content-length': content.length - (resumed ? from : 0), etag, ...(resumed && { 'content-range': `bytes ${from}-${content.length - 1}/${content.length}` }), ...more })
  return content.subarray(resumed ? from : 0)
}
const behave = {
  ok: (req, res) => res.end(serve(res, req)),
  // The connection ends at once behind the last byte.
  close: (req, res) => res.end(serve(res, req, body, { connection: 'close' })),
  // Broken after one more megabyte, and not before that has been saved: what
  // the next request asks for is then known exactly.
  cut: (req, res) => {
    const rest = serve(res, req)
    const saved = body.length - rest.length + 1024 * 1024
    const end = () => !target || res.destroyed || (existsSync(target) && statSync(target).size >= saved) ? res.socket.destroy() : setTimeout(end, 5)
    res.write(rest.subarray(0, 1024 * 1024), () => setTimeout(end, 20))
  },
  reset: req => req.socket.destroy(),
  stall: (req, res) => res.write(serve(res, req).subarray(0, 1000)),
  silent: () => {},
  other: (req, res) => res.end(serve(res, req, Buffer.from('<html>a captive portal</html>'))),
  redirect: (req, res) => res.writeHead(302, { location: '/asset' }).end(),
  plain: (req, res) => res.writeHead(302, { location: 'http://localhost:1/' }).end(),
  loop: (req, res) => res.writeHead(302, { location: '/again' }).end(),
  large: (req, res) => res.writeHead(200, { 'content-length': 5e9 }).flushHeaders(),
  endless: (req, res) => {
    res.writeHead(200)
    const more = () => res.destroyed || req.socket.destroyed || res.write(body, () => setImmediate(more))
    more()
  },
  later: (req, res) => res.writeHead(429, { 'retry-after': '7' }).end()
}
before(async () => {
  dir = mkdtempSync(join(tmpdir(), 'java-download-'))
  execFileSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', join(dir, 'k'), '-out', join(dir, 'c'), '-days', '2', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], { stdio: 'ignore' })
  cert = readFileSync(join(dir, 'c'))
  server = https.createServer({ key: readFileSync(join(dir, 'k')), cert }, (req, res) => {
    seen.push(req.headers.range || null)
    const next = script.length > 1 ? script.shift() : script[0]
    if (typeof next === 'number') res.writeHead(next).end()
    else if (Buffer.isBuffer(next)) res.end(serve(res, req, next))
    else behave[next](req, res)
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  port = server.address().port
})
after(() => {
  server.closeAllConnections()
  server.close()
  rmSync(dir, { recursive: true, force: true })
})

let files = 0
async function get(steps, options = {}) {
  script = steps
  seen = []
  const file = target = join(dir, 'file' + files++)
  const waits = []
  const run = { file, waits, url: `https://localhost:${port}/file` }
  try {
    run.size = await download({ url: run.url, file, sha256, maxBytes: 8 * 1024 * 1024, stallMs: 300, request: (url, opts, cb) => https.request(url, { ...opts, ca: cert, family: 4, agent: false }, cb), pause: async ms => waits.push(ms), ...options })
  } catch (error) { run.error = error }
  return run
}
const failed = (run, kind, status) => {
  assert.ok(run.error instanceof DownloadError, String(run.error))
  assert.deepEqual([run.error.kind, run.error.status], [kind, status])
}

test('a good server, a redirect and a connection that ends with the last byte', async () => {
  for (const steps of [['ok'], ['redirect', 'ok'], ['close']]) {
    const run = await get(steps)
    assert.equal(run.size, body.length, String(run.error))
    assert.deepEqual(readFileSync(run.file), body)
    assert.equal(statSync(run.file).mode & 0o777, 0o600)
    assert.deepEqual(run.waits, [])
  }
  // The crash of Node's fetch (see scripts/download.js) came with a disk slower
  // than the network: one large file, many times.
  for (let i = 0; i < 20; i++) assert.equal((await get(['close'])).size, body.length)
})

test('what passes by itself is tried again, and a file goes on where it ended', async () => {
  for (const [steps, waits, ranges] of [
    [['cut', 'cut', 'ok'], [2000, 4000], [null, 'bytes=1048576-', 'bytes=2097152-']],
    [['reset', 503, 'silent', 'ok'], [2000, 4000, 8000], [null, null, null, null]],
    [['stall', 'ok'], [2000], [null, 'bytes=1000-']],
    [['later', 'ok'], [7000], [null, null]],
    [[500, 502, 504, 408, 'ok'], [2000, 4000, 8000, 16000], [null, null, null, null, null]]
  ]) {
    const run = await get(steps)
    assert.equal(run.size, body.length, steps.join() + ': ' + run.error)
    assert.deepEqual(readFileSync(run.file), body, steps.join())
    assert.deepEqual([run.waits, seen], [waits, ranges], steps.join())
  }
  // A server that does not continue sends it again from the start.
  const again = await get(['cut', body, 'ok'], { request: (url, opts, cb) => {
    delete opts.headers['If-Range']
    return https.request(url, { ...opts, ca: cert, family: 4, agent: false }, cb)
  } })
  assert.deepEqual([again.size, readFileSync(again.file).equals(body)], [body.length, true])
})

test('attempts and time are bounded', async () => {
  for (const [step, kind, status] of [['reset', 'network'], ['silent', 'timeout'], [503, 'http', 503], [429, 'http', 429], ['cut', 'network']]) {
    const run = await get([step], step === 'cut' ? { attempts: 2 } : {})
    failed(run, kind, status)
    assert.equal(seen.length, step === 'cut' ? 2 : 5, String(step))
  }
  // All of it together: also when something always arrives, or the server asks
  // for more patience than there is.
  const begin = Date.now()
  failed(await get(['endless'], { deadlineMs: 700, maxBytes: 1e12 }), 'timeout')
  assert.ok(Date.now() - begin < 3000)
  const asked = await get(['later'], { deadlineMs: 5000 })
  failed(asked, 'http', 429)
  assert.deepEqual([asked.waits, seen.length], [[], 1])
})

test('what does not pass by itself ends it at once', async () => {
  for (const [step, kind, status] of [[404, 'http', 404], [403, 'http', 403], ['other', 'checksum'], ['plain', 'redirect'], ['loop', 'redirect'], ['large', 'too-large'], ['endless', 'too-large']]) {
    const run = await get([step])
    failed(run, kind, status)
    assert.deepEqual(run.waits, [], String(step))
  }
  failed(await get(['ok'], { request: (url, opts, cb) => https.request(url, { ...opts, family: 4, agent: false }, cb) }), 'certificate')
  assert.equal(seen.length, 0, 'nothing was asked for over that connection')
  failed(await get(['ok'], { url: 'http://localhost/' }), 'redirect')
  const there = join(dir, 'there')
  writeFileSync(there, 'x')
  assert.equal((await get(['ok'], { file: there })).error.code, 'EEXIST')
  assert.equal(readFileSync(there, 'utf8'), 'x')
})

// An extension with a Java runtime of its own, and the installer's program with
// this server in the place of GitHub and the fixture's checksum.
const java = version => `#!/bin/sh\necho 'openjdk version "${version}"' >&2\n`
function extension(archive) {
  const own = mkdtempSync(join(dir, 'extension-'))
  for (const name of ['package.json', 'captcha', 'failure-log.js', 'runtime', 'scripts']) cpSync(join(root, name), join(own, name), { recursive: true })
  symlinkSync(join(root, 'node_modules'), join(own, 'node_modules'))
  const program = join(own, 'scripts/install-runtime.js')
  writeFileSync(program, readFileSync(program, 'utf8').replace(/'[a-f0-9]{64}'/g, `'${createHash('sha256').update(archive).digest('hex')}'`))
  writeFileSync(join(own, 'server.mjs'), `import https from 'node:https'\nconst real = https.request\nhttps.request = (url, options, cb) => real('https://localhost:${port}/file', { ...options, agent: false, family: 4 }, cb)\n`)
  const jre = join(own, '.runtime/jre')
  mkdirSync(join(jre, 'bin'), { recursive: true })
  // Works and has no record: kept until a new one is in its place.
  writeFileSync(join(jre, 'bin/java'), java('21.0.1'))
  chmodSync(join(jre, 'bin/java'), 0o755)
  const start = (env = {}) => {
    const child = spawn(process.execPath, ['--import', join(own, 'server.mjs'), program], { cwd: own, env: { PATH: '/usr/bin:/bin', CAPTCHA_PLUS_LANG: 'zh', NODE_EXTRA_CA_CERTS: join(dir, 'c'), ...env } })
    let text = ''
    for (const stream of [child.stdout, child.stderr]) stream.on('data', data => text += data)
    return { child, text: () => text, done: new Promise(resolve => child.on('close', (status, signal) => resolve({ status, signal, text }))) }
  }
  return { own, jre, start, java: () => existsSync(join(jre, 'bin/java')) ? readFileSync(join(jre, 'bin/java'), 'utf8') : null, left: () => readdirSync(join(own, '.runtime')).filter(name => name.startsWith('install-')) }
}
function archiveOf(files) {
  const from = mkdtempSync(join(dir, 'archive-'))
  for (const [name, content] of Object.entries(files)) {
    mkdirSync(join(from, name, '..'), { recursive: true })
    writeFileSync(join(from, name), content, { mode: 0o755 })
  }
  return execFileSync('tar', ['-czf', '-', '-C', from, '.'], { maxBuffer: 1e8 })
}

test('the installation: interrupted, continued, and in every failure the previous runtime as it was', async (t) => {
  const good = archiveOf({ 'jdk/bin/java': java('21.0.13'), 'jdk/release': 'x' })
  const f = extension(good)
  script = ['reset', good]
  const installed = await f.start().done
  assert.equal(installed.status, 0, installed.text)
  assert.match(installed.text, /正在下载 Java 运行时（约 50 MB）\n天爱：下载中断（无法连接），2 秒后重试\n天爱：已校验并安装私有 Java 运行时/)
  assert.equal(f.java(), java('21.0.13'))
  script = ['reset']
  assert.match((await f.start().done).text, /Java 运行时已就绪/, 'a second run asks nobody')

  const cases = {
    'another file': [Buffer.from('not the archive'), 76, /校验值不符.*原有文件保持不变/],
    'not found': [404, 76, /下载服务器返回 HTTP 404/, 69],
    'not runnable': [archiveOf({ 'jdk/bin/java': '#!/bin/sh\nexit 1\n' }), 1, /not runnable/],
    'not an archive': [Buffer.from('correct checksum, no archive'), 1, /tar/]
  }
  for (const [name, [answer, status, words, real]] of Object.entries(cases)) {
    await t.test(name, async () => {
      const broken = extension(Buffer.isBuffer(answer) && name !== 'another file' ? answer : good)
      script = [answer]
      const result = await broken.start().done
      assert.equal(result.status, real ?? status, result.text)
      assert.match(result.text, words)
      assert.equal(broken.java(), java('21.0.1'))
      assert.deepEqual(broken.left(), [])
    })
  }
  await t.test('a directory that cannot be written', { skip: process.getuid() === 0 && 'root writes anywhere' }, async () => {
    const closed = extension(good)
    chmodSync(join(closed.own, '.runtime'), 0o500)
    script = [good]
    const result = await closed.start().done
    chmodSync(join(closed.own, '.runtime'), 0o700)
    assert.deepEqual([result.status, /无法安装 Java；请以部署的所属用户运行安装器/.test(result.text)], [77, true], result.text)
    assert.equal(closed.java(), java('21.0.1'))
  })
  await t.test('ended while it downloads', async () => {
    for (const [signal, status] of [['SIGTERM', 143], ['SIGINT', 130]]) {
      const stopped = extension(good)
      script = ['silent']
      seen = []
      const run = stopped.start()
      while (!seen.length) await new Promise(resolve => setTimeout(resolve, 20))
      assert.equal(stopped.left().length, 1)
      run.child.kill(signal)
      const result = await run.done
      assert.equal(result.status, status, result.text)
      assert.equal(stopped.java(), java('21.0.1'))
      assert.deepEqual(stopped.left(), [])
    }
  })
  await t.test('killed in the middle of the exchange: the next run puts the previous runtime back first', async () => {
    const killed = extension(good)
    const left = join(killed.own, '.runtime/install-AbC123')
    mkdirSync(left)
    cpSync(killed.jre, join(left, 'previous-jre'), { recursive: true })
    rmSync(killed.jre, { recursive: true })
    utimesSync(left, new Date(0), new Date(0))
    script = [404]
    const result = await killed.start().done
    assert.equal(result.status, 69)
    assert.equal(killed.java(), java('21.0.1'))
    assert.deepEqual(killed.left(), [])
  })
})
