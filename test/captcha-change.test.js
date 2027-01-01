// Changes of the sign-in CAPTCHAs from the host terminal: which are allowed
// (settings/host-captcha.js) and how a temporary one ends
// (settings/captcha-change.js), on the
// real settings store. In the real host: login-captcha.test.js.
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { DatabaseSync } from 'node:sqlite'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { endDueChange, isDue, restorable, temporaryMinutes, watchCaptchaChange } from '../settings/captcha-change.js'
import { fixture as consoleHost, password, temporary } from './console-host.js'
import { createHostCaptcha } from '../settings/host-captcha.js'
import { inspectSecurityStore, openSecurityStore } from '../settings/store.js'
import { statusFileName } from '../limits/status-file.js'

const commercial = ['turnstile', 'recaptcha', 'hcaptcha', 'tencent', 'geetest']
const local = type => ['altcha', 'image', 'slider'].includes(type)
// Fixtures: well-formed, and no vendor knows them.
const credentials = {
  TURNSTILE_SITE_KEY: 'fixture-site',
  TURNSTILE_SECRET_KEY: 'fixture-turnstile',
  TURNSTILE_HOSTNAME: 'login.example.com',
  RECAPTCHA_PROJECT_ID: 'fixture-project',
  RECAPTCHA_SITE_KEY: 'fixture-recaptcha',
  RECAPTCHA_API_KEY: 'fixture-recaptcha-key',
  RECAPTCHA_HOSTNAME: 'login.example.com',
  HCAPTCHA_SITE_KEY: '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0',
  HCAPTCHA_SECRET_KEY: 'fixture-hcaptcha-secret-key',
  TENCENT_APP_ID: '190000001',
  TENCENT_APP_SECRET: 'fixture-app',
  TENCENT_SECRET_ID: 'fixture-id',
  TENCENT_SECRET_KEY: 'fixture-key',
  GEETEST_ID: 'fixture-geetest',
  GEETEST_KEY: 'fixture-geetest-key'
}
const minute = 60_000

async function fixture(t, types, more = credentials) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-change-'))
  const store = openSecurityStore(join(dir, 'settings'))
  t.after(async () => {
    store.close()
    await rm(dir, { recursive: true, force: true })
  })
  store.save(0, { CAPTCHA_TYPE: types, ...more })
  const unready = {}
  const request = async (name, asked = {}, at = null) => {
    const actions = createHostCaptcha({ store, env: {}, local, by: 'root', readiness: async type => unready[type] || { state: 'ready' } })
    try {
      return await actions.act(name, asked, at)
    } catch (error) {
      if (!error.answer) throw error
      return error.answer
    }
  }
  return {
    dir: join(dir, 'settings'),
    store,
    unready,
    request,
    // As the terminal does it: look, then confirm exactly that.
    async apply(name, asked) {
      const planned = await request(name, asked)
      return planned.error || planned.nothing ? planned : request(name, asked, { revision: planned.revision, expect: planned.after.join(',') })
    },
    undo: revision => createHostCaptcha({ store, env: {}, local, readiness: async () => ({ state: 'ready' }) }).undo(revision),
    types: () => store.read().value.CAPTCHA_TYPE
  }
}
// The record of the last change, moved in time.
function shift(dir, patch) {
  const db = new DatabaseSync(join(dir, 'settings.sqlite'))
  const { seq, data } = db.prepare('SELECT seq,data FROM captcha_changes ORDER BY seq DESC LIMIT 1').get()
  db.prepare('UPDATE captcha_changes SET data=? WHERE seq=?').run(JSON.stringify({ ...JSON.parse(data), ...patch }), seq)
  db.close()
}

test('recovery: 222 combinations of the commercial providers, each through the real store', async (t) => {
  const f = await fixture(t, 'none')
  const counts = { default: 0, single: 0, retained: 0 }
  for (let bits = 1; bits < 1 << commercial.length; bits++) {
    const chosen = commercial.filter((_, i) => bits & 1 << i)
    for (const types of [chosen, ['altcha', ...chosen]]) {
      for (const remove of [null, ...chosen]) {
        const { revision, value } = f.store.read()
        f.store.save(revision, { CAPTCHA_TYPE: types.join(',') })
        const done = await f.apply('recover', { remove: remove ? [remove] : [] })
        const kept = remove ? types.filter(type => type !== remove) : types.filter(type => type === 'altcha')
        const expected = kept.includes('altcha') ? kept : [...kept, 'altcha']
        const name = types.join(',') + ' - ' + (remove || 'all')
        assert.equal(done.error, undefined, name)
        assert.equal(f.types(), expected.join(','), name)
        // Everything but the choice itself is as it was.
        assert.deepEqual({ ...f.store.read().value, CAPTCHA_TYPE: '' }, { ...value, CAPTCHA_TYPE: '' }, name)
        counts[!remove ? 'default' : chosen.length === 1 ? 'single' : 'retained']++
      }
    }
  }
  assert.deepEqual(counts, { default: 62, single: 10, retained: 150 })
})

test('recovery changes what was named and says what else is in the way', async (t) => {
  const f = await fixture(t, 'image,turnstile,altcha,hcaptcha,slider')
  assert.deepEqual((await f.request('recover', { remove: ['hcaptcha'] })).after, ['image', 'turnstile', 'altcha', 'slider'])
  f.unready.recaptcha = { state: 'none' }
  f.unready.turnstile = { state: 'incomplete', missing: ['TURNSTILE_SECRET_KEY'] }
  f.unready.slider = { state: 'failed' }
  const before = f.store.read()
  assert.deepEqual(await f.apply('recover', { remove: ['hcaptcha'] }), { error: 'others-unusable', others: [{ provider: 'turnstile', state: 'incomplete', missing: ['TURNSTILE_SECRET_KEY'] }, { provider: 'slider', state: 'failed' }] })
  for (const [asked, error] of [[['recaptcha'], 'not-selected'], [['bogus'], 'unknown-provider'], [['hcaptcha', 'hcaptcha'], 'duplicate-provider']]) assert.equal((await f.apply('recover', { remove: asked })).error, error)
  f.unready.altcha = { state: 'failed' }
  assert.equal((await f.apply('recover', {})).error, 'self-test-failed')
  assert.deepEqual(f.store.read(), before)
  delete f.unready.altcha
  // All of them named, or nothing named: the documented way out.
  assert.deepEqual((await f.request('recover', { remove: ['hcaptcha', 'turnstile', 'slider'] })).after, ['image', 'altcha'])
  assert.deepEqual((await f.apply('recover', {})).after, ['image', 'altcha'])
  assert.deepEqual(await f.apply('recover', {}).then(({ nothing }) => nothing), 'nothing-to-replace')
  // Written only for the settings and the result that were confirmed.
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'turnstile,hcaptcha' })
  delete f.unready.turnstile
  const { revision } = f.store.read()
  assert.equal((await f.request('recover', { remove: ['hcaptcha'] }, { revision, expect: 'altcha' })).error, 'plan-changed')
  assert.equal((await f.request('recover', { remove: ['hcaptcha'] }, { revision: revision - 1, expect: 'turnstile,altcha' })).error, 'settings-changed')
  assert.equal(f.types(), 'turnstile,hcaptcha')
})

test('switching one provider on or off, and taking the last change back', async (t) => {
  const f = await fixture(t, 'turnstile,hcaptcha')
  const value = f.store.read().value
  for (const [asked, error] of [
    [{ enable: ['altcha'], disable: ['hcaptcha'] }, 'invalid-request'],
    [{ enable: ['altcha'], minutes: '30' }, 'invalid-request'],
    [{ enable: ['altcha', 'image'] }, 'invalid-request'],
    [{}, 'invalid-request'],
    [{ disable: ['hcaptcha', 'turnstile'] }, 'one-at-a-time'],
    [{ disable: ['hcaptcha', 'hcaptcha'], minutes: '30' }, 'duplicate-provider'],
    [{ disable: ['hcaptcha', 'turnstile'], minutes: '30' }, 'last-captcha'],
    [{ disable: ['nobody'] }, 'unknown-provider'],
    ...['0', '4', '1441', '1.5', '-5', 'soon', '', '1e2', ' 30'].map(minutes => [{ disable: ['hcaptcha'], minutes }, 'invalid-minutes'])
  ]) assert.equal((await f.apply('change', asked)).error, error, JSON.stringify(asked))
  assert.deepEqual(temporaryMinutes, { min: 5, max: 1440 })
  f.unready.recaptcha = { state: 'none', missing: ['RECAPTCHA_API_KEY'] }
  assert.deepEqual(await f.apply('change', { enable: ['recaptcha'] }), { error: 'not-ready', provider: 'recaptcha', state: 'none', missing: ['RECAPTCHA_API_KEY'] })
  assert.equal((await f.apply('change', { enable: ['turnstile'] })).nothing, 'already-enabled')
  assert.equal((await f.apply('change', { disable: ['geetest'] })).nothing, 'already-disabled')
  assert.equal((await f.apply('restore')).nothing, 'no-change')
  assert.equal(f.store.read().revision, 1, 'none of these wrote anything')

  assert.deepEqual((await f.apply('change', { enable: ['geetest'] })).after, ['turnstile', 'hcaptcha', 'geetest'])
  await f.apply('change', { disable: ['turnstile'] })
  assert.equal(f.types(), 'hcaptcha,geetest')
  // Back once, to before the last change, in the original order; never further.
  assert.deepEqual((await f.apply('restore')).after, ['turnstile', 'hcaptcha', 'geetest'])
  assert.equal(f.types(), 'turnstile,hcaptcha,geetest')
  const { revision } = f.store.read()
  assert.equal((await f.apply('restore')).nothing, 'already-restored')
  assert.equal(f.store.read().revision, revision)
  // A choice made in the console since is not replaced.
  await f.apply('change', { disable: ['geetest'] })
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'altcha' })
  assert.equal((await f.apply('restore')).error, 'superseded')
  assert.deepEqual({ ...f.store.read().value, CAPTCHA_TYPE: '' }, { ...value, CAPTCHA_TYPE: '' })
  // Neither the last one nor a way back to none.
  assert.equal((await f.apply('change', { disable: ['altcha'] })).error, 'last-captcha')
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'none' })
  await f.apply('change', { enable: ['altcha'] })
  assert.equal((await f.apply('restore')).error, 'last-captcha')
  // A recovery is not something to go back to: the provider was unusable.
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'turnstile' })
  await f.apply('recover', {})
  assert.equal((await f.apply('restore')).nothing, 'no-change')
  const events = f.store.listAudit(undefined, 100).map(entry => entry.event)
  for (const event of ['captcha-host-enabled:geetest', 'captcha-host-disabled:turnstile', 'captcha-host-restored', 'captcha-host-recovery']) assert.ok(events.includes(event), event)
})

test('a temporary change: one at a time, back at its deadline, never over a newer choice', async (t) => {
  const f = await fixture(t, 'turnstile,hcaptcha,altcha')
  const done = await f.apply('change', { disable: ['hcaptcha', 'altcha'], minutes: '30' })
  assert.deepEqual([done.after, done.change.state, done.change.minutes, done.change.by, done.change.before], [['turnstile'], 'active', 30, 'root', ['turnstile', 'hcaptcha', 'altcha']])
  assert.equal(done.change.expiresAt - done.change.at, 30 * minute)
  for (const asked of [{ disable: ['turnstile'] }, { enable: ['altcha'] }, { enable: ['geetest'] }, { disable: ['turnstile'], minutes: '5' }]) assert.equal((await f.apply('change', asked)).error, 'temporary-active', JSON.stringify(asked))
  assert.equal((await f.apply('change', { disable: ['hcaptcha'], minutes: '5' })).nothing, 'already-disabled')
  const { at, expiresAt } = done.change
  for (const [now, due] of [[at, false], [expiresAt - 1, false], [expiresAt, true], [at - 30_000, false], [at - 2 * minute, true]]) assert.equal(isDue(done.change, now), due, String(now - at))
  // Other settings and rotated credentials saved meanwhile stay.
  f.store.save(f.store.read().revision, { GEETEST_KEY: 'rotated', ENABLE_LOGIN_IP_BAN: '1' })
  assert.equal(f.store.captchaChange().state, 'active')
  assert.equal(endDueChange(f.store, {}, expiresAt - 1).value.CAPTCHA_TYPE, 'turnstile')
  const ended = endDueChange(f.store, {}, expiresAt)
  assert.deepEqual([ended.value.CAPTCHA_TYPE, ended.value.GEETEST_KEY, ended.value.ENABLE_LOGIN_IP_BAN, ended.change.state, ended.unrecorded], ['turnstile,hcaptcha,altcha', 'rotated', '1', 'expired', undefined])
  assert.equal(f.types(), 'turnstile,hcaptcha,altcha')
  assert.equal(f.store.listAudit()[0].event, 'captcha-temporary-expired')
  assert.equal((await f.apply('restore')).nothing, 'already-restored')
  // Not even "previous settings" in the console leads back into it.
  assert.equal(f.store.readPrevious().CAPTCHA_TYPE, 'turnstile,hcaptcha,altcha')
  // Another choice in the console ends the arrangement.
  await f.apply('change', { disable: ['turnstile'], minutes: '30' })
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'geetest' })
  assert.equal(f.store.captchaChange().state, 'superseded')
  assert.equal(endDueChange(f.store, {}, Date.now() + 60 * minute).value.CAPTCHA_TYPE, 'geetest')
  // An earlier release does not know the record: its choice stands too.
  await f.apply('change', { enable: ['altcha'] })
  await f.apply('change', { disable: ['geetest'], minutes: '30' })
  const db = new DatabaseSync(join(f.dir, 'settings.sqlite'))
  const { data } = db.prepare('SELECT data FROM captcha_changes ORDER BY seq DESC LIMIT 1').get()
  f.store.save(f.store.read().revision, { CAPTCHA_TYPE: 'image' })
  db.prepare('UPDATE captcha_changes SET data=? WHERE seq=(SELECT MAX(seq) FROM captcha_changes)').run(data)
  db.close()
  assert.equal(f.store.captchaChange().state, 'superseded')
  assert.equal(inspectSecurityStore(f.dir).change.state, 'superseded')
})

test('a provider whose credentials were removed meanwhile does not come back, the others do', async (t) => {
  const f = await fixture(t, 'turnstile,hcaptcha,altcha')
  const { change } = await f.apply('change', { disable: ['turnstile', 'hcaptcha'], minutes: '5' })
  f.store.save(f.store.read().revision, { HCAPTCHA_SECRET_KEY: '' })
  assert.deepEqual(restorable(change, f.store.read().value), { types: ['turnstile', 'altcha'], left: ['hcaptcha'] })
  const ended = endDueChange(f.store, {}, change.expiresAt)
  assert.deepEqual([ended.value.CAPTCHA_TYPE, ended.change.left], ['turnstile,altcha', ['hcaptcha']])
  assert.deepEqual(f.store.listAudit().slice(0, 2).map(entry => entry.event), ['captcha-temporary-partial', 'captcha-temporary-expired'])
  // None of them left: this server's own.
  assert.deepEqual(restorable({ before: ['hcaptcha'] }, f.store.read().value), { types: ['altcha'], left: ['hcaptcha'] })
})

test('a change that did not work is undone, and the one before it counts again', async (t) => {
  const f = await fixture(t, 'turnstile,hcaptcha,altcha')
  await f.apply('change', { disable: ['altcha'] })
  const failed = await f.apply('change', { disable: ['turnstile'], minutes: '5' })
  f.undo(failed.revision)
  assert.equal(f.types(), 'turnstile,hcaptcha')
  assert.deepEqual([f.store.captchaChange().providers, f.store.captchaChange().state], [['altcha'], 'active'])
  // The end of a change can fail as well: then the change is in force again.
  const back = await f.apply('restore')
  assert.equal(f.types(), 'turnstile,hcaptcha,altcha')
  f.undo(back.revision)
  assert.deepEqual([f.types(), f.store.captchaChange().state], ['turnstile,hcaptcha', 'active'])
  assert.throws(() => f.undo(back.revision), /settings-changed/)
  // But not one whose time is up.
  await f.apply('change', { disable: ['turnstile'], minutes: '5' })
  shift(f.dir, { expiresAt: Date.now() - 1 })
  const late = await f.apply('restore')
  assert.throws(() => f.undo(late.revision), /settings-changed/)
  assert.equal(f.types(), 'turnstile,hcaptcha')
  // A choice that only the environment made is that again.
  const g = await fixture(t, 'altcha')
  g.store.save(1, {})
  const db = new DatabaseSync(join(g.dir, 'settings.sqlite'))
  db.exec('DELETE FROM security_settings')
  db.close()
  const host = createHostCaptcha({ store: g.store, env: { CAPTCHA_TYPE: 'altcha,image' }, local, readiness: async () => ({ state: 'ready' }) })
  const planned = await host.act('change', { disable: ['image'] })
  await host.act('change', { disable: ['image'] }, { revision: 0, expect: planned.after.join(',') })
  assert.equal(g.types(), 'altcha')
  await createHostCaptcha({ store: g.store, env: { CAPTCHA_TYPE: 'altcha,image' }, local, readiness: async () => ({ state: 'ready' }) }).act('restore', {}, { revision: 1, expect: 'altcha,image' })
  assert.equal(g.types(), undefined)
})

test('the original policy is in force at the deadline even when it cannot be saved', async (t) => {
  const f = await fixture(t, 'turnstile,altcha')
  const { change } = await f.apply('change', { disable: ['turnstile'], minutes: '5' })
  let wall = change.at, clock = 0, failing = true
  const timers = []
  const applied = []
  const watch = watchCaptchaChange({
    now: () => wall,
    clock: () => clock,
    timers: { setTimeout: (fn, ms) => (timers.push({ fn, ms }), timers.at(-1)), clearTimeout: timer => timer && (timer.cleared = true) },
    read(now) {
      const full = () => {
        throw Object.assign(new Error('disk'), { code: 'ERR_SQLITE_ERROR' })
      }
      return endDueChange(failing ? { ...f.store, endCaptchaChange: full } : f.store, {}, now)
    },
    apply: settings => applied.push(settings.value.CAPTCHA_TYPE)
  })
  watch.follow({ change })
  assert.equal(timers.at(-1).ms, 5 * minute)
  watch.check()
  assert.deepEqual(applied, [])
  // The host's clock was set back: the time that really passed counts.
  clock = 5 * minute
  wall = change.at - 30_000
  watch.check()
  assert.deepEqual(applied, ['turnstile,altcha'])
  assert.equal(f.types(), 'altcha', 'not saved yet')
  // Nor can the console save on top of what is no longer in force.
  shift(f.dir, { at: change.at - 10 * minute, expiresAt: change.at - minute })
  assert.throws(() => f.store.save(f.store.read().revision, { ENABLE_LOGIN_IP_BAN: '1' }), { code: 'PLUS_REVISION_CONFLICT' })
  watch.check()
  assert.equal(applied.length, 1, 'tried again by its timer, not by every request')
  failing = false
  assert.equal(timers.at(-1).ms, minute)
  timers.at(-1).fn()
  assert.deepEqual([f.types(), f.store.captchaChange().state], ['turnstile,altcha', 'expired'])
  const count = timers.length
  watch.check()
  assert.equal(timers.length, count, 'nothing left to wait for')
  // Not even readable: the choice in the record that was read before.
  const lost = []
  const gone = () => {
    throw new Error('gone')
  }
  const blind = watchCaptchaChange({ now: () => change.expiresAt, clock: () => 0, timers: { setTimeout: () => ({}), clearTimeout() {} }, read: gone, apply: settings => lost.push(settings) })
  blind.follow({ change })
  blind.check()
  assert.deepEqual(lost, [{ change, unrecorded: true }])
})

test('the console during a temporary change: other settings may be saved, another choice replaces it', async (t) => {
  const dir = await temporary(t)
  const store = openSecurityStore(dir)
  t.after(() => store.close())
  store.save(0, { CAPTCHA_TYPE: 'image,altcha' })
  // 'none' only here, so that this test can sign in: no request can ask for it.
  store.changeCaptcha(1, { op: 'disable', providers: ['image', 'altcha'], before: ['image', 'altcha'], after: ['none'], by: 'root', minutes: 30 }, ['captcha-host-temporary:image'])
  const f = await consoleHost(t, dir)
  const status = async () => JSON.parse(await readFile(join(dir, statusFileName), 'utf8'))
  const enforced = async () => (await status()).signIn
  // The configured limits, for `electerm-captcha limits`, are a part of their own.
  assert.ok((await status()).policy.global.issue.minute > 0)
  assert.deepEqual(await enforced(), { revision: 2, captcha: [] })
  await f.enter(await f.req('/api/login', { password }))
  const state = async () => (await f.req('/captcha-settings/api')).json()
  const before = await state()
  assert.deepEqual([before.temporaryCaptcha.providers, before.restartRequired], [['image', 'altcha'], false])
  assert.equal((await f.req('/captcha-settings/api/save', { revision: 2, patch: { LOGIN_IP_BAN_SECONDS: '600' } })).status, 200)
  assert.deepEqual([store.captchaChange().state, (await state()).temporaryCaptcha], ['active', before.temporaryCaptcha])
  assert.equal((await f.req('/captcha-settings/api/save', { revision: 3, patch: { CAPTCHA_TYPE: 'altcha' } })).status, 200)
  assert.deepEqual([store.captchaChange().state, (await state()).temporaryCaptcha], ['superseded', null])
  assert.deepEqual(await enforced(), { revision: 4, captcha: ['altcha'] })
})
