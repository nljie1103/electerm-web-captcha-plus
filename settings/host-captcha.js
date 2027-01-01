// What the host terminal may do to the CAPTCHAs of the sign-in
// (scripts/login-captcha.js): replace those nobody can pass, switch one on or
// off, for good or for a limited time, and take the last such change back.
//
// Planning and writing are one piece of code: each action answers what it
// would do, and does exactly that when it is given the revision and the
// result of that answer. A caller never supplies a list of its own, so what
// may be written is decided here: providers that are already selected stay as
// they are, whoever makes them; the only one a recovery adds is ALTCHA, after
// it passed its test; one that is switched on must have what it needs; and
// there is always at least one left.
import { captchaTypes, parseCaptchaTypes } from '../captcha/types.js'
import { restorable, temporaryMinutes } from './captcha-change.js'

export class Refused extends Error {
  constructor(code, detail = {}) {
    super(code)
    this.answer = { error: code, ...detail }
  }
}
export const refuse = (code, detail) => {
  throw new Refused(code, detail)
}
const without = (from, gone) => from.filter(type => !gone.includes(type))

// What was asked for: known names, each once.
function named(...lists) {
  const names = lists.flat()
  for (const name of names) if (!captchaTypes.includes(name)) refuse('unknown-provider', { provider: String(name).slice(0, 32) })
  const twice = names.find((name, i) => names.indexOf(name) !== i)
  if (twice) refuse('duplicate-provider', { provider: twice })
  return names
}

/** The selected CAPTCHAs, or null for a value nobody can sign in with. */
export function selectedTypes(effective) {
  try {
    return parseCaptchaTypes(effective.CAPTCHA_TYPE)
  } catch { return null }
}

/**
 * store: settings/store.js; env: the service's own environment. readiness(type)
 * says whether a provider can be used: { state: 'ready' } or why not. local(type):
 * made and checked by this server, nobody else needed.
 */
export function createHostCaptcha({ store, env, readiness, local, by = 'unknown' }) {
  const { revision, value } = store.read()
  const effective = { ...env, ...value }
  const last = store.captchaChange()
  const types = selectedTypes(effective)
  async function unready(list) {
    const out = []
    for (const type of list) {
      const found = await readiness(type)
      if (found.state !== 'ready') out.push({ provider: type, ...found })
    }
    return out
  }

  // Each returns { after, removed, added, write } or { nothing: reason }.
  const plans = {
    async recover({ remove = [] }) {
      const asked = named(remove)
      const missing = asked.find(type => !types?.includes(type))
      if (missing) refuse('not-selected', { provider: missing })
      if (types && !types.length) refuse('no-captcha')
      if ((await readiness('altcha')).state !== 'ready') refuse('self-test-failed', { provider: 'altcha' })
      const selected = types || []
      let gone = asked
      if (asked.length) {
        // Only what was named goes. Something else that would keep everybody
        // out as well is said, not silently replaced too.
        const others = await unready(without(selected, asked))
        if (others.length) refuse('others-unusable', { others })
      } else {
        const broken = (await unready(selected.filter(local))).map(o => o.provider)
        gone = selected.filter(type => !local(type) || broken.includes(type))
      }
      const kept = without(selected, gone)
      const after = kept.includes('altcha') || (kept.length && !gone.length) ? kept : [...kept, 'altcha']
      if (types && !without(types, after).length) return { nothing: 'nothing-to-replace' }
      return {
        after,
        removed: gone,
        added: without(after, selected),
        write: () => store.changeCaptcha(revision, { op: 'recover', providers: gone, before: selected, after, by, minutes: null }, ['settings-save', 'captcha-host-recovery'])
      }
    },

    async change({ enable = [], disable = [], minutes }) {
      const asked = named(enable, disable)
      if (!asked.length || enable.length > 1 || (enable.length && (disable.length || minutes !== undefined))) refuse('invalid-request')
      const time = minutes === undefined ? null : Number(minutes)
      if (time !== null && (!/^\d{1,5}$/.test(minutes) || time < temporaryMinutes.min || time > temporaryMinutes.max)) refuse('invalid-minutes', temporaryMinutes)
      if (disable.length > 1 && time === null) refuse('one-at-a-time')
      if (!types) refuse('invalid-policy')
      const on = enable.length > 0
      const providers = asked.filter(type => types.includes(type) !== on)
      if (!providers.length) return { nothing: on ? 'already-enabled' : 'already-disabled' }
      if (last?.state === 'active' && last.expiresAt) refuse('temporary-active')
      const after = on ? [...types, ...providers] : without(types, providers)
      if (!after.length) refuse('last-captcha')
      // Everything that stays or comes is asked for at every sign-in.
      const blocked = await unready(after)
      const own = blocked.find(o => providers.includes(o.provider))
      if (own) refuse('not-ready', own)
      if (blocked.length) refuse('others-unusable', { others: blocked })
      const event = on ? 'captcha-host-enabled' : time ? 'captcha-host-temporary' : 'captcha-host-disabled'
      return {
        after,
        removed: on ? [] : providers,
        added: on ? providers : [],
        minutes: time,
        write: () => store.changeCaptcha(revision, { op: on ? 'enable' : 'disable', providers, before: types, after, by, minutes: time }, providers.map(type => event + ':' + type))
      }
    },

    async restore() {
      if (!last || !['enable', 'disable'].includes(last.op)) return { nothing: 'no-change' }
      if (last.state === 'superseded') refuse('superseded')
      if (last.state !== 'active') return { nothing: 'already-restored' }
      if (!last.before.length) refuse('last-captcha')
      const { types: after, left } = restorable(last, effective)
      return {
        after,
        removed: without(types, after),
        added: without(after, types),
        left,
        blocked: await unready(after),
        write: () => store.endCaptchaChange(revision, last.seq, { types: after, left, state: 'restored', by })
      }
    }
  }

  function written(write) {
    try {
      return write()
    } catch (error) {
      return refuse(error.code === 'PLUS_REVISION_CONFLICT' ? 'settings-changed' : 'not-written')
    }
  }
  return {
    // request: what to do; at: { revision, expect } of the answer it confirms.
    async act(name, request, at) {
      const { write, ...planned } = await plans[name](request)
      const answer = { revision, types, change: last, ...planned }
      if (!at || planned.nothing) return answer
      if (at.revision !== revision) refuse('settings-changed')
      if (planned.after.join(',') !== at.expect) refuse('plan-changed')
      return { ...answer, revision: written(write), change: store.captchaChange() }
    },
    undo(expected) {
      if (expected !== revision) refuse('settings-changed')
      return { revision: written(() => store.undoCaptchaChange(revision, by)) }
    }
  }
}
