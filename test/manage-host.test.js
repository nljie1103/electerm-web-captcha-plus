import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { addressOf, createTurn, isWaiting, leaseMs } from '../runtime/instances.js'
const script = fileURLToPath(new URL('../scripts/manage-host.js', import.meta.url))
test('installer registers and unregisters only its own config, preserves unrelated host config and data', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'ext-installer-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  mkdirSync(join(root, 'src/app/lib'), { recursive: true })
  writeFileSync(join(root, 'package.json'), '{"name":"electerm-web"}')
  writeFileSync(join(root, 'src/app/lib/browser-auth.js'), '')
  const config = join(root, 'config.js'), data = join(root, 'private-data.fixture')
  writeFileSync(data, 'preserve')
  const run = action => spawnSync(process.execPath, [script, action, root], { encoding: 'utf8' })
  assert.equal(run('install').status, 0)
  const original = readFileSync(config, 'utf8')
  assert.match(original, /createExtension/)
  assert.equal(run('install').status, 0)
  assert.equal(readFileSync(config, 'utf8'), original)
  assert.match(run('status').stdout, /managed/)
  assert.equal(run('uninstall').status, 0)
  assert.equal(readFileSync(data, 'utf8'), 'preserve')
  // Refused when anything is there: the uninstallation removed it.
  writeFileSync(config, '// custom\n', { flag: 'wx' })
  assert.equal(run('install').status, 1)
  assert.equal(run('uninstall').status, 1)
  assert.equal(readFileSync(config, 'utf8'), '// custom\n')
})

function fixtureHost(root, { hooks = true } = {}) {
  mkdirSync(join(root, 'src/app/lib'), { recursive: true })
  mkdirSync(join(root, 'src/app/server'), { recursive: true })
  writeFileSync(join(root, 'package.json'), '{"name":"electerm-web"}')
  writeFileSync(join(root, 'src/app/lib/browser-auth.js'), hooks ? 'loginExtension.beforePassword(); loginExtension.verify()\n' : '')
  writeFileSync(join(root, 'src/app/lib/extensions.js'), 'export function getLoginExtension (list) { return list[0] }\n')
  writeFileSync(join(root, 'src/app/server/server.js'), 'const loginExtension = getLoginExtension(extensions)\n')
}

test('ensure restores a missing or previous-format registration and refuses unsafe starts', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'ext-ensure-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  fixtureHost(root)
  const config = join(root, 'config.js')
  const run = action => spawnSync(process.execPath, [script, action, root], { encoding: 'utf8' })
  // A fresh clone has no config.js: the start restores it.
  assert.equal(run('ensure').status, 0)
  const managed = readFileSync(config, 'utf8')
  assert.match(managed, /assertCompatibleHost\(new URL\('\.', import\.meta\.url\)\)\n/)
  assert.ok(managed.indexOf('assertCompatibleHost(new URL') < managed.indexOf('createExtension()'))
  // The format releases before 0.9.0 wrote is upgraded in place.
  const entry = new URL('../index.js', import.meta.url).href
  writeFileSync(config, '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.\nimport { createExtension } from ' + JSON.stringify(entry) + '\nexport const extensions = [createExtension()]\n')
  assert.match(run('status').stdout, /managed \(previous format\)/)
  assert.equal(run('ensure').status, 0)
  assert.equal(readFileSync(config, 'utf8'), managed)
  // A config.js that no longer loads CAPTCHA Plus stops the start.
  writeFileSync(config, 'export const extensions = []\n')
  const custom = run('ensure')
  assert.equal(custom.status, 1)
  assert.match(custom.stderr, /refusing to start/)
  assert.equal(readFileSync(config, 'utf8'), 'export const extensions = []\n')
  // So does a host update that would no longer call the extension at sign-in.
  rmSync(config)
  writeFileSync(join(root, 'src/app/lib/browser-auth.js'), 'loginExtension.verify()\n')
  const incompatible = run('ensure')
  assert.equal(incompatible.status, 1)
  assert.match(incompatible.stderr, /before the password/)
  assert.equal(existsSync(config), false)
})

test('verify fails the start unless CAPTCHA Plus answers on its management route', async (t) => {
  const { createServer } = await import('node:http')
  const { spawn } = await import('node:child_process')
  const root = mkdtempSync(join(tmpdir(), 'ext-verify-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  fixtureHost(root)
  const verify = status => new Promise((resolve, reject) => {
    const server = createServer((req, res) => {
      res.statusCode = req.url === '/captcha-settings/' ? status : 200
      res.end()
    })
    server.listen(0, '127.0.0.1', () => {
      writeFileSync(join(root, '.env'), 'PORT=' + server.address().port + '\n')
      const child = spawn(process.execPath, [script, 'verify', root], { env: { ...process.env, MAINPID: '' } })
      child.on('error', reject)
      child.on('exit', (code) => {
        server.close()
        resolve(code)
      })
    })
  })
  assert.equal(await verify(401), 0)
  assert.equal(await verify(403), 0)
  assert.equal(await verify(404), 1)
})

test('verify asks the service at its own address, never its neighbour on the same port', async (t) => {
  const { createServer } = await import('node:http')
  const { spawn } = await import('node:child_process')
  const root = mkdtempSync(join(tmpdir(), 'ext-verify-address-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  fixtureHost(root)
  const listen = (status, address, port = 0) => new Promise((resolve, reject) => {
    const server = createServer((req, res) => {
      res.statusCode = status
      res.end()
    })
    t.after(() => server.close())
    server.on('error', reject)
    server.listen(port, address, () => resolve(server))
  })
  const verify = env => new Promise((resolve, reject) => {
    writeFileSync(join(root, '.env'), env)
    const child = spawn(process.execPath, [script, 'verify', root], { env: { ...process.env, MAINPID: '' } })
    child.on('error', reject)
    child.on('exit', resolve)
  })
  // One without CAPTCHA Plus on 127.0.0.2; the protected one on 127.0.0.1.
  const protectedOne = await listen(401, '127.0.0.1')
  const port = protectedOne.address().port
  await listen(200, '127.0.0.2', port)
  assert.equal(await verify('HOST=127.0.0.2\nPORT=' + port + '\n'), 1)
  for (const own of ['', 'HOST=\n', 'HOST=127.0.0.1\n', 'HOST=0.0.0.0\n']) assert.equal(await verify(own + 'PORT=' + port + '\n'), 0, own)
  // The other way round, also without any neighbour.
  const alone = await listen(403, '127.0.0.2')
  assert.equal(await verify('HOST=127.0.0.2\nPORT=' + alone.address().port + '\n'), 0)
})

test('verify accepts a closed port only while that very process waits for its turn', async (t) => {
  const { createServer } = await import('node:http')
  const { spawn } = await import('node:child_process')
  const root = mkdtempSync(join(tmpdir(), 'ext-verify-waiting-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  fixtureHost(root)
  const dir = join(root, 'db/captcha-plus')
  mkdirSync(dir, { recursive: true })
  // Ports nobody listens on: bound once by the system, then closed.
  const ports = []
  for (let i = 0; i < 2; i++) {
    const server = createServer(() => {})
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
    ports.push(server.address().port)
    await new Promise(resolve => server.close(resolve))
  }
  const active = createTurn(dir, { address: addressOf({ PORT: ports[0] }) })
  await active.wait()
  t.after(() => active.release())
  let pauses = 0, turn
  const waiting = new Promise((resolve) => {
    turn = createTurn(dir, { address: addressOf({ PORT: ports[1] }), pause: () => {
      if (!pauses++) resolve()
      return new Promise(done => setTimeout(done, 50))
    } })
  })
  t.mock.method(console, 'log', () => {})
  const over = turn.wait()
  await waiting
  const verify = (port, one) => {
    writeFileSync(join(root, '.env'), `PORT=${port}\nDB_PATH=db\n${one ? 'PLUS_SINGLE_ACTIVE=1\n' : ''}`)
    return new Promise((resolve) => {
      const child = spawn(process.execPath, [script, 'verify', root], { env: { ...process.env, MAINPID: '' } })
      const timer = setTimeout(() => child.kill('SIGKILL'), 4000)
      child.on('exit', (code) => {
        clearTimeout(timer)
        resolve(code)
      })
    })
  }
  assert.equal(await verify(ports[1], true), 0)
  // Still looking when the time is up: the active one that does not listen, and
  // a process that is not meant to wait.
  assert.equal(await verify(ports[0], true), null)
  assert.equal(await verify(ports[1], false), null)
  assert.equal(isWaiting(dir, addressOf({ PORT: ports[1] }), Date.now() + leaseMs + 1000), false, 'one that died does not wait')
  active.release()
  await over
  assert.equal(isWaiting(dir, addressOf({ PORT: ports[1] })), false)
  turn.release()
})
