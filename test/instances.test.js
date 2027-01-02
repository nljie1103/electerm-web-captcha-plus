// Several processes of one site: what two of them on one settings directory
// share and what they refuse, that the situation is noticed, and the supported
// way to keep a second one ready. Each "worker" here is a complete host with its
// own memory; a visitor goes from one to the other as a load balancer sends him.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, utimesSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { createInstanceWatch, createTurn, leaseMs } from '../runtime/instances.js'
import { createTotp } from '../login/totp.js'
import { openSecurityStore } from '../settings/store.js'
import { statusFileName } from '../limits/status-file.js'
import { fixture, password, temporary } from './console-host.js'

const secret = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
const answer = 'HKMNP'
const known = { characterFactory: async () => ({ answer, publicData: { type: 'image', image: 'data:image/png;base64,AA' } }) }
// Two workers, and a browser whose next request goes where it is told.
async function workers(t, { env = {}, options = {} } = {}) {
  const dir = await temporary(t)
  const [a, b] = [await fixture(t, dir, { ...known, ...options }, env), await fixture(t, dir, { ...known, ...options }, env)]
  const visitor = () => {
    const jar = new Map()
    const send = async (site, path, body) => {
      const response = await site.req(path, body, { cookie: [...jar].map(c => c.join('=')).join('; ') })
      for (const line of response.headers.getSetCookie()) {
        const [name, value] = line.split(';')[0].split('=')
        jar.set(name, value)
      }
      return response
    }
    return { send, login: (site, body) => send(site, '/api/login', { password, ...body }) }
  }
  return { dir, a, b, visitor }
}
const solve = async (visitor, site) => {
  const challenge = await (await visitor.send(site, '/api/login/challenge', { browser: true })).json()
  const verified = await (await visitor.send(site, '/api/login/challenge', { action: 'verify', captchaId: challenge.id, part: 'image', partId: challenge.challenges[0].id, proof: answer })).json()
  return { challenge, verified }
}

test('a challenge, a receipt and a session of one worker are refused by the other, never accepted twice', async (t) => {
  const { a, b, visitor } = await workers(t, { env: { CAPTCHA_TYPE: 'image' } })
  const person = visitor()
  const { challenge, verified } = await solve(person, a)
  assert.ok(verified.receipt)
  const signIn = { captchaId: challenge.id, captchaReceipt: verified.receipt }
  assert.equal((await person.login(b, signIn)).status, 401, 'issued by A, answered at B')
  assert.equal((await person.login(a, signIn)).status, 200)
  assert.equal((await person.login(a, signIn)).status, 401, 'once')
  assert.equal((await person.login(b, signIn)).status, 401)
  // The host's own sessions are in A's memory: this is what rules out two
  // active workers, whatever an extension does.
  assert.equal((await person.send(a, '/captcha-settings/api/session')).status, 200)
  assert.equal((await person.send(b, '/captcha-settings/api/session')).status, 401)
  // An answer to A's challenge at B fails as well.
  const again = visitor()
  const open = await (await again.send(a, '/api/login/challenge', { browser: true })).json()
  const wrong = await again.send(b, '/api/login/challenge', { action: 'verify', captchaId: open.id, part: 'image', partId: open.challenges[0].id, proof: answer })
  assert.ok([401, 410].includes(wrong.status))
})

test('one-time codes are used up for both; an MFA step stays with its worker', async (t) => {
  const { dir, a, b, visitor } = await workers(t)
  const store = openSecurityStore(dir)
  store.save(0, { ENABLE_TOTP: '1', TOTP_SECRET: secret })
  const [recovery] = store.generateRecoveryCodes(1, secret)
  store.close()
  const totpCode = createTotp(secret).generate()
  const step = async (site) => {
    const person = visitor()
    const first = await person.login(site)
    assert.equal(first.status, 202, 'saved elsewhere, and in force at the next sign-in')
    return { person, challengeId: (await first.json()).challengeId }
  }
  const [one, two, three, four] = [await step(a), await step(b), await step(a), await step(b)]
  assert.equal((await one.person.login(b, { challengeId: one.challengeId, totpCode })).status, 401, 'a step begun at A')
  assert.equal((await one.person.login(a, { challengeId: one.challengeId, totpCode })).status, 200)
  assert.equal((await two.person.login(b, { challengeId: two.challengeId, totpCode })).status, 401, 'the same code at the other worker')
  assert.equal((await three.person.login(a, { challengeId: three.challengeId, totpCode: recovery })).status, 200)
  assert.equal((await four.person.login(b, { challengeId: four.challengeId, totpCode: recovery })).status, 401)
})

test('a stricter policy saved at one worker holds at the other, for sign-ins and sessions', async (t) => {
  const { a, b, visitor } = await workers(t)
  const admin = visitor(), other = visitor()
  assert.equal((await admin.login(a)).status, 200)
  assert.equal((await other.login(b)).status, 200)
  assert.equal((await admin.send(a, '/captcha-settings/api/session', { password })).status, 200)
  const saved = await admin.send(a, '/captcha-settings/api/save', { revision: 0, patch: { ENABLE_TOTP: '1', TOTP_SECRET: secret }, totpCode: createTotp(secret).generate() })
  assert.equal(saved.status, 200)
  assert.equal((await visitor().login(b)).status, 202, 'B asks for the code as well')
  // B notices with that sign-in, or within ten seconds without one.
  await new Promise(resolve => setTimeout(resolve, 200))
  assert.equal((await other.send(b, '/captcha-settings/api/session')).status, 401)
  assert.equal((await admin.send(a, '/captcha-settings/api/session')).status, 200)
})

test('a policy that cannot be read or used elsewhere leaves the one in force', async (t) => {
  t.mock.method(console, 'error', () => {})
  const { dir, a, visitor } = await workers(t)
  const store = openSecurityStore(dir)
  store.save(0, { CAPTCHA_TYPE: 'turnstile' })
  store.close()
  assert.equal((await visitor().login(a)).status, 200, 'as a restart would refuse to start with it')
  writeFileSync(join(dir, 'settings.key'), Buffer.alloc(32))
  utimesSync(join(dir, 'settings.sqlite'), new Date(), new Date())
  assert.equal((await visitor().login(a)).status, 200)
})

test('another live process on the directory is noticed; a restart is not one', async (t) => {
  const dir = await temporary(t)
  let now = 1e12
  const processOf = id => ({ watch: createInstanceWatch(dir, { id, now: () => now }), write() {
    const several = this.watch.look()
    writeFileSync(join(dir, statusFileName), JSON.stringify({ instance: id }))
    now += 15_000
    return several
  } })
  const first = processOf('a'), second = processOf('b')
  assert.deepEqual([first.write(), first.write(), first.write()], [false, false, false])
  // A is replaced by B.
  assert.deepEqual([second.write(), second.write(), second.write()], [false, false, false])
  // Both at once: each finds the other's name, and the second time it counts.
  const seen = []
  for (let i = 0; i < 3; i++) seen.push(first.write(), second.write())
  assert.deepEqual(seen, [false, false, true, true, true, true])
  now += 200_000
  assert.equal(second.write(), false, 'and it is over some minutes later')
})

test('a real process says so in its status', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval'] })
  t.mock.method(console, 'error', () => {})
  const { dir } = await workers(t)
  for (let i = 0; i < 3; i++) t.mock.timers.tick(30_000)
  const status = JSON.parse(readFileSync(join(dir, statusFileName), 'utf8'))
  assert.equal(status.severalProcesses, true)
  assert.match(status.instance, /^[0-9a-f-]{36}$/)
})

test('one turn for all: taken over when it is released or runs out, never shared', async (t) => {
  const dir = await temporary(t)
  let now = 1e12
  const intervals = []
  const timers = { setInterval: fn => intervals.push(fn), clearInterval: (id) => {
    intervals[id - 1] = () => {}
  } }
  const lost = []
  const make = id => createTurn(dir, { id, now: () => now, lost: () => lost.push(id), timers, pause: async () => {
    now += 1000
    if (now > 1e12 + 120_000) throw new Error('waited too long')
  } })
  t.mock.method(console, 'log', () => {})
  const a = make('a'), b = make('b')
  await a.wait()
  assert.deepEqual([a.held(), b.held()], [true, false])
  // A renews; B, who asks all the time, does not get it.
  let gone = false
  const waiting = b.wait().then(() => {
    gone = true
  })
  for (let i = 0; i < 5; i++) {
    intervals[0]()
    await new Promise(resolve => setImmediate(resolve))
  }
  // A is paused or killed: its time runs out.
  await waiting
  assert.equal(gone, true)
  assert.equal(b.held(), true)
  assert.equal(a.held(), false, 'A knows without asking that it may not answer')
  intervals[0]()
  assert.deepEqual(lost, ['a'])
  // A clean end hands it over at once.
  b.release()
  const begin = now
  const c = make('c')
  await c.wait()
  assert.equal(now, begin)
  // Nobody else took it while the process was paused: it is still its own.
  now += leaseMs + 1
  assert.equal(c.held(), false)
  intervals.at(-1)()
  assert.equal(c.held(), true)
  c.release()
})

test('with PLUS_SINGLE_ACTIVE a second process does not listen before its turn', async (t) => {
  const dir = await temporary(t)
  t.mock.method(console, 'log', () => {})
  const env = { PLUS_SINGLE_ACTIVE: '1' }
  const ended = []
  const first = await fixture(t, dir, { ...known, endProcess: () => ended.push('first') }, env)
  assert.equal((await first.browser().login()).status, 200)
  let second = null
  const starting = fixture(t, dir, { ...known, endProcess: () => ended.push('second') }, env).then((site) => {
    second = site
  })
  await new Promise(resolve => setTimeout(resolve, 1500))
  assert.equal(second, null, 'its port stays closed, so a load balancer does not use it')
  // Settings change meanwhile. The first one ends without a goodbye.
  const store = openSecurityStore(dir)
  store.save(0, { CAPTCHA_TYPE: 'image' })
  store.close()
  const turn = createTurn(dir, { id: 'test', now: () => Date.now() + 2 * leaseMs })
  // (its time is over for everybody who looks at a later clock)
  await turn.wait()
  turn.release()
  await starting
  assert.equal((await second.browser().login()).status, 401, 'the policy of now, not of when it began to wait')
  // The first one finds out with its next look, and then ends.
  for (let i = 0; i < 60 && !ended.length; i++) await new Promise(resolve => setTimeout(resolve, 100))
  assert.deepEqual(ended, ['first'])
  assert.equal((await first.browser().login()).status, 503, 'and it answers no sign-in any more')
})
