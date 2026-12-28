// Stopping the real official host with the extension: SIGTERM ends it soon,
// instead of leaving it to the service manager's kill, but not before the
// host's own components, the answers on their way and the extension's writes
// are finished. The component that takes its time is a real user component of
// the host, the terminal a real shell over the host's WebSocket.
import assert from 'node:assert/strict'
import { fork, spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, readFile, rename, rm, symlink, writeFile } from 'node:fs/promises'
import { request } from 'node:http'
import { createRequire } from 'node:module'
import { connect } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { hostComponents } from '../runtime/graceful-stop.js'
import { openSecurityStore } from '../settings/store.js'
import { host } from './host.js'

const WebSocket = createRequire(join(host, 'package.json'))('ws')
const password = 'graceful-stop-password'
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))

// A component as an administrator installs one. When it is asked to stop it
// writes down that it began, waits, and writes down that it is through.
const component = {
  'package.json': JSON.stringify({ name: 'slow-stop', version: '1.0.0', main: 'main.js', electerm: { type: 'instance' } }),
  'main.js': `
    const { appendFileSync } = require('node:fs')
    exports.widgetInfo = { name: 'Slow stop', type: 'instance' }
    exports.widgetRun = ({ file, ms }) => ({
      instanceId: 'slow-stop-' + ms,
      start: async () => ({ success: true }),
      stop: async () => {
        appendFileSync(file, 'began ')
        await new Promise(resolve => setTimeout(resolve, ms))
        appendFileSync(file, 'finished')
      }
    })
  `
}

async function prepare(t, config, { source = true } = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-stop-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules', ...(source ? ['src'] : [])]) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir').catch(() => {})
  for (const name of ['home', 'db', 'db/widgets', 'db/widgets/slow-stop']) await mkdir(join(dir, name), { mode: 0o700 })
  for (const [name, text] of Object.entries(component)) await writeFile(join(dir, 'db/widgets/slow-stop', name), text)
  if (config) await writeFile(join(dir, 'config.js'), config)
  return dir
}
async function run(t, dir) {
  const child = fork(new URL('./serve.js', import.meta.url), [], {
    cwd: dir,
    env: { ...process.env, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), DATA_PATH: '', CAPTCHA_SETTINGS_DIR: join(dir, 'db', 'captcha-plus'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '', CAPTCHA_TYPE: 'none' },
    stdio: ['ignore', 'pipe', 'pipe', 'ipc']
  })
  t.after(() => child.kill('SIGKILL'))
  let output = ''
  for (const stream of [child.stdout, child.stderr]) {
    stream.on('data', (data) => {
      output += data
    })
  }
  const [{ port }] = await once(child, 'message')
  // The parent's IPC channel would keep a real service's process alive as
  // little as systemd does: close it, as nothing in production has one.
  child.disconnect()
  const origin = 'http://127.0.0.1:' + port
  const signIn = (password, more) => fetch(origin + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Origin': origin }, body: JSON.stringify({ password }), ...more })
  return {
    child,
    origin,
    signIn,
    output: () => output,
    /** Asks it to stop; how it ended and after how many milliseconds. */
    async stop() {
      const at = performance.now()
      const ended = once(child, 'exit')
      child.kill('SIGTERM')
      const [code, signal] = await ended
      return { code, signal, ms: performance.now() - at }
    },
    /** Signs in and opens the socket the page uses. */
    async page() {
      const answer = await signIn(password)
      assert.equal(answer.status, 200)
      const cookie = answer.headers.getSetCookie().map(text => text.split(';')[0]).join('; ')
      const open = async (path) => {
        const socket = new WebSocket('ws://127.0.0.1:' + port + path, { headers: { cookie }, origin })
        socket.on('error', () => {})
        t.after(() => socket.terminate())
        await once(socket, 'open')
        return socket
      }
      const common = await open('/common/s')
      let last = 0
      const ask = message => new Promise((resolve, reject) => {
        const id = 'ask-' + ++last
        common.on('message', function read(data) {
          const answer = JSON.parse(String(data))
          if (answer.id !== id) return
          common.off('message', read)
          if (answer.error) reject(new Error(answer.error.message))
          else resolve(answer.data)
        })
        common.send(JSON.stringify({ id, ...message }))
      })
      return { cookie, open, ask, start: (file, ms) => ask({ action: 'runSync', func: 'runWidget', args: ['slow-stop', { file, ms }] }) }
    }
  }
}
const start = async (t, text, options) => {
  const dir = await prepare(t, text, options)
  return { dir, ...await run(t, dir) }
}
const config = (extra = '') => `
  import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
  const extension = createExtension()
  const extend = extension.appExtend
  extension.appExtend = async (app, session) => {
    await extend(app, session)
    ${extra}
  }
  export const extensions = [extension]
`
const slowAnswer = 'app.get(\'/slow\', (_req, res) => setTimeout(() => res.json({ done: true }), 1600))'
const noAnswer = 'app.get(\'/never\', () => {})'
const audits = (dir) => {
  const store = openSecurityStore(join(dir, 'db', 'captcha-plus'))
  try {
    return store.listAudit(100)
  } finally { store.close() }
}

// The rules for what is called a clean end, with a real signal and a real exit
// code, in processes that do nothing else. first and last: what the extension
// has to finish when the signal comes and at the end; a number is the time it
// takes, 'error' a rejection, 'throw' an error before any await, 'never' work
// without an end. component: how long the host's one takes, null if the host
// keeps no list.
const outcomes = [
  { name: 'all of it', code: 0, says: /its components, its answers and the writes of CAPTCHA Plus are finished$/ },
  { name: 'the last writes take a moment', last: 450, code: 0, from: 1450, says: /its answers and the writes of CAPTCHA Plus are finished$/ },
  { name: 'an error at first, none at the end', first: 'error', code: 1, says: /failed, see the log above$/ },
  { name: 'an error before any await', first: 'throw', code: 1, says: /failed, see the log above$/ },
  { name: 'an error at the end alone', last: 'error', code: 1, says: /failed, see the log above$/ },
  { name: 'an error while a component stops', first: 'error', component: 1800, code: 1, from: 1800, says: /failed, see the log above$/ },
  { name: 'an error, and a host without a list', first: 'error', component: null, code: 1, says: /failed, see the log above; whether its components are cannot be seen with this version$/ },
  { name: 'a host without a list', component: null, code: 0, says: /the writes of CAPTCHA Plus are finished; whether its components are cannot be seen with this version$/ },
  { name: 'no end at first', first: 'never', code: 1, from: 8000, says: /not finished in time and given up$/ },
  { name: 'no end of the last writes', last: 'never', code: 1, from: 8000, says: /not finished in time and given up$/ },
  { name: 'nearly all of the time at first, no end of the last writes', first: 7500, last: 'never', code: 1, from: 8000, says: /not finished in time and given up$/ },
  { name: 'a component beyond the time, then the last writes', component: 8500, last: 450, code: 0, from: 8950, to: 10500, says: /its components, its answers and the writes of CAPTCHA Plus are finished$/ }
]
const worker = `
  import { installGracefulStop } from ${JSON.stringify(new URL('../runtime/graceful-stop.js', import.meta.url).href)}
  const { first = 0, last = 0, component = 0 } = JSON.parse(process.env.CASE)
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
  const work = (kind) => {
    const error = Object.assign(new Error('fixture-secret'), { code: 'E_FIXTURE' })
    if (kind === 'throw') throw error
    if (kind === 'error') return pause(20).then(() => Promise.reject(error))
    return kind === 'never' ? new Promise(() => {}) : pause(kind)
  }
  let stopped = false
  process.on('SIGTERM', () => setTimeout(() => { stopped = true }, component))
  let calls = 0
  installGracefulStop(async () => {
    const call = ++calls
    await work(call === 1 ? first : last)
    console.log('finished ' + call)
  }, { components: async () => component === null ? null : () => stopped ? [] : ['one'] })
  installGracefulStop(() => console.log('the other one too'))
  setInterval(() => {}, 1000)
  setImmediate(() => console.log('ready'))
`
test('a clean end is one where nothing failed, was given up or is unknown', { timeout: 60000 }, async (t) => {
  await Promise.all(outcomes.map(async ({ name, code, from = 1000, to = from + 1500, says, ...rest }) => {
    const child = spawn(process.execPath, ['--input-type=module', '-e', worker], { env: { ...process.env, CASE: JSON.stringify(rest) }, stdio: ['ignore', 'pipe', 'pipe'] })
    t.after(() => child.kill('SIGKILL'))
    let output = ''
    for (const stream of [child.stdout, child.stderr]) {
      stream.on('data', (data) => {
        output += data
      })
    }
    while (!output.includes('ready\n')) await once(child.stdout, 'data')
    const at = performance.now()
    child.kill('SIGTERM')
    const [exitCode] = await once(child, 'close')
    const ms = performance.now() - at
    const lines = output.trim().split('\n')
    assert.equal(exitCode, code, name + '\n' + output)
    assert.match(lines.at(-1), /Electerm Web stopped after SIGTERM: /, name)
    assert.match(lines.at(-1), says, name)
    if (code) assert.doesNotMatch(lines.at(-1), /are finished/, name)
    else if (rest.last) assert.ok(lines.includes('finished 2'), name + ': it ended before its last writes')
    assert.equal(lines.filter(line => line === 'the other one too').length, 2, name + ': one failure keeps nothing else from being finished')
    assert.equal(output.includes('[CAPTCHA Plus] shutdown cleanup-failed: Error E_FIXTURE'), ['error', 'throw'].includes(rest.first) || rest.last === 'error', name)
    assert.doesNotMatch(output, /fixture-secret/, name)
    assert.ok(ms >= from && ms < to, name + ': ' + Math.round(ms) + ' ms')
  }))
})

test('the official host alone does not end on SIGTERM', { timeout: 30000 }, async (t) => {
  const { child } = await start(t, 'export const extensions = []\n')
  child.kill('SIGTERM')
  await pause(2500)
  assert.equal(child.exitCode, null, 'only a kill ends it: the reason for runtime/graceful-stop.js')
})

test('it ends when the host, the answers and the writes are through, and says so', { timeout: 60000 }, async (t) => {
  const { dir, origin, stop, page, output } = await start(t, config(slowAnswer))
  const { ask, open, start: startComponent } = await page()
  const mark = join(dir, 'component.txt')
  await startComponent(mark, 3000)
  // Someone's shell, in use until the end.
  const { pid } = await ask({ action: 'create-terminal', body: { uid: 'one', type: 'local', termType: 'local', term: 'xterm-256color', cols: 80, rows: 24, execLinux: '/bin/sh', execLinuxArgs: [], execMac: '/bin/sh', execMacArgs: [] } })
  const terminal = await open('/terminals/' + pid)
  let shown = ''
  terminal.on('message', data => shown += data)
  terminal.send('echo $((40+2))\r')
  for (let i = 0; i < 50 && !/42/.test(shown); i++) await pause(100)
  assert.match(shown, /42/)
  const slow = fetch(origin + '/slow').then(r => r.json())
  // A sign-in that began before and is refused while it stops: its entry in
  // the security record is queued then.
  const before = audits(dir).length
  const late = request(origin + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json', origin } })
  const refused = once(late, 'response')
  late.write('{"password":')
  await pause(200)
  const ended = stop()
  await pause(300)
  await assert.rejects(once(connect(Number(new URL(origin).port), '127.0.0.1'), 'connect'), { code: 'ECONNREFUSED' }, 'no new connection while it stops')
  late.end('"wrong"}')
  assert.equal((await refused)[0].statusCode, 401)
  assert.deepEqual(await slow, { done: true })
  const { code, signal, ms } = await ended
  assert.deepEqual([code, signal], [0, null])
  assert.equal(await readFile(mark, 'utf8'), 'began finished', 'the component was cut off')
  assert.ok(ms >= 3000 && ms < 6000, 'as long as the component needs, no longer: ' + Math.round(ms) + ' ms')
  assert.match(output(), /Received SIGTERM, cleaning up widgets[\s\S]*GET \/slow 200[\s\S]*All widget instances have been stopped[\s\S]*Electerm Web stopped after SIGTERM: its components, its answers and the writes of CAPTCHA Plus are finished\n/)
  assert.equal(audits(dir).length - before, 1, 'the refused sign-in is on record')
  // The next start finds everything, and signs in.
  assert.equal((await readFile(join(dir, 'db', 'captcha-plus', 'settings.key'))).length, 32)
  const again = await run(t, dir)
  assert.equal((await again.signIn(password)).status, 200)
  assert.deepEqual([(await again.stop()).code, audits(dir).length > before], [0, true])
})

test('an entry of the security record that cannot be written is no clean end', { timeout: 40000 }, async (t) => {
  const { dir, origin, stop, output } = await start(t, config())
  const key = join(dir, 'db', 'captcha-plus', 'settings.key')
  const before = audits(dir).length
  const late = request(origin + '/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json', origin } })
  const refused = once(late, 'response')
  late.write('{"password":')
  await pause(200)
  const ended = stop()
  await pause(200)
  // The store cannot be opened for a moment. The write that is lost is the
  // one queued by the request itself; the last pass has nothing left to do.
  await rename(key, key + '.away')
  late.end('"wrong"}')
  await refused
  await pause(100)
  await rename(key + '.away', key)
  assert.equal((await ended).code, 1)
  assert.equal(audits(dir).length, before)
  assert.match(output(), /finishing the writes or child processes of CAPTCHA Plus failed, see the log above\n/)
  assert.match(output(), /settings audit-write-failed: Error\n[\s\S]*shutdown cleanup-failed: Error audit-write-failed\n/)
  assert.doesNotMatch(output(), /are finished|Missing security store key/)
})

test('what the extension itself has to end is waited for as well', { timeout: 40000 }, async (t) => {
  // Its Java runtime: stop() settles when the process is gone.
  const dir = await prepare(t, `
    import { appendFileSync } from 'node:fs'
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    import { createManagedTianai } from ${JSON.stringify(new URL('../runtime/managed-tianai.js', import.meta.url).href)}
    const runtime = createManagedTianai()
    let gone
    const stop = () => gone ??= runtime.stop().then(() => new Promise(resolve => setTimeout(resolve, 2500))).then(() => appendFileSync('runtime.txt', 'gone'))
    export const extensions = [createExtension(process.env, { managedTianai: { ...runtime, stop } })]
  `)
  const { stop } = await run(t, dir)
  const { code, ms } = await stop()
  assert.equal(code, 0)
  assert.ok(ms >= 2500 && ms < 5000, Math.round(ms) + ' ms')
  assert.equal(await readFile(join(dir, 'runtime.txt'), 'utf8'), 'gone')
})

test('a request that is never answered is given up after eight seconds, which is not a clean end', { timeout: 40000 }, async (t) => {
  const { dir, origin, stop, page, output } = await start(t, config(noAnswer))
  const mark = join(dir, 'component.txt')
  await (await page()).start(mark, 500)
  fetch(origin + '/never').catch(() => {})
  await pause(200)
  const { code, signal, ms } = await stop()
  assert.deepEqual([code, signal], [1, null])
  assert.ok(ms >= 8000 && ms < 9500, 'below Docker\'s ten seconds: ' + Math.round(ms) + ' ms')
  assert.equal(await readFile(mark, 'utf8'), 'began finished')
  assert.match(output(), /Electerm Web stopped after SIGTERM: 1 unanswered request\(s\) given up after 8 seconds\n/)
})

test('a component that needs longer is waited for; its limit is the service manager\'s', { timeout: 60000 }, async (t) => {
  const { dir, stop, page, output } = await start(t, config())
  const mark = join(dir, 'component.txt')
  await (await page()).start(mark, 11000)
  const { code, ms } = await stop()
  assert.equal(await readFile(mark, 'utf8'), 'began finished')
  assert.ok(ms >= 11000 && ms < 13000, Math.round(ms) + ' ms')
  assert.equal(code, 0)
  assert.match(output(), /still stopping: slow-stop-11000\. The stop limit of the service manager applies\n[\s\S]*its components, its answers and the writes of CAPTCHA Plus are finished\n/)
  assert.equal(output().match(/still stopping/g).length, 1)
})

test('a host whose components cannot be seen: a second for them, and no claim about them', { timeout: 40000 }, async (t) => {
  const { stop, output } = await start(t, config(), { source: false })
  const { code, ms } = await stop()
  assert.equal(code, 0)
  assert.ok(ms >= 1000 && ms < 3000, Math.round(ms) + ' ms')
  assert.match(output(), /whether its components are cannot be seen with this version\n/)
})

test('only the instance the host uses counts as its list of components', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-stop-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  await mkdir(join(dir, 'src/app/widgets'), { recursive: true })
  assert.equal(await hostComponents(dir), null, 'no such file')
  const file = join(dir, 'src/app/widgets/load-widget.js')
  await writeFile(join(dir, 'package.json'), '{"type":"module"}')
  await writeFile(file, 'const own = () => {}; process.on("SIGTERM", own); globalThis.cleanUp = () => process.off("SIGTERM", own); export const listWidgetInstances = () => []')
  t.after(() => globalThis.cleanUp())
  assert.equal(await hostComponents(dir), null, 'loaded here first: it would always be empty')
  // Loaded before, as by the host.
  assert.deepEqual((await hostComponents(dir))(), [])
})
