// A CAPTCHA change made in the host terminal (scripts/login-captcha.js) and
// how a temporary one ends.
//
// The record of a change is written with the policy itself, in one
// transaction of the settings store: which deployment, revision, order and
// deadline it belongs to is therefore never in doubt, and there is no timer
// or service on the host that could be lost or act on another deployment.
// The running service ends a temporary change:
//   at startup, before the sign-in is answered (settings/managed-settings.js);
//   at the deadline, by its own timer;
//   on the next sign-in request, should the timer be late (a paused container).
// Only the choice of CAPTCHAs goes back. Settings and credentials changed in
// the meantime stay, and a choice an administrator has made since is never
// replaced (settings/store.js marks the change as superseded).
import { performance } from 'node:perf_hooks'
import { cloudTypes, configurationState } from '../captcha/configuration.js'
import { logFailure } from '../failure-log.js'

// Long enough to sign in and look around, short enough not to be forgotten.
export const temporaryMinutes = Object.freeze({ min: 5, max: 1440 })
const minute = 60_000
const retryMs = minute
// What is left when none of the original providers can be configured any more.
const lastResort = 'altcha'

/** Whether a temporary change has reached its end. A clock that now shows a
 * time before the change was made proves nothing about how long it has been in
 * force, so that ends it too: the original policy is the safe side. */
export function isDue(change, now = Date.now()) {
  return change?.state === 'active' && !!change.expiresAt && (now >= change.expiresAt || now < change.at - minute)
}

/** The original choice, without providers whose credentials were removed in
 * the meantime: with one of those the service could not even start. */
export function restorable(change, env) {
  const left = change.before.filter(type => cloudTypes.has(type) && configurationState(type, env).state !== 'configured')
  const types = change.before.filter(type => !left.includes(type))
  return { types: types.length ? types : [lastResort], left }
}

/**
 * The settings in force now: { revision, value, change }. A temporary change
 * that is due is ended first. If that cannot be written (a full or read-only
 * disk), the original policy is returned all the same, with unrecorded: the
 * caller uses it and tries again.
 */
export function endDueChange(store, env, now = Date.now()) {
  for (let attempt = 0; ; attempt++) {
    const { revision, value } = store.read()
    const change = store.captchaChange()
    if (!isDue(change, now)) return { revision, value, change }
    const { types, left } = restorable(change, { ...env, ...value })
    try {
      store.endCaptchaChange(revision, change.seq, { types, left, state: 'expired', by: 'expiry' })
      return { ...store.read(), change: store.captchaChange() }
    } catch (error) {
      // Somebody saved settings between the two: look again, once.
      if (error.code === 'PLUS_REVISION_CONFLICT' && !attempt) continue
      logFailure('settings', 'captcha-restore-not-saved', error)
      return { revision, value: { ...value, CAPTCHA_TYPE: types.join(',') }, change, unrecorded: true }
    }
  }
}

/**
 * Ends temporary changes while the service runs. read(now) returns what
 * endDueChange does, from a store it opens and closes; apply(settings) puts
 * those settings in force, or without a value (the store cannot even be
 * read) the original choice of settings.change. check() is called before each
 * sign-in request and costs two comparisons until the deadline; if the
 * original policy could not be put in force, it throws and nobody signs in.
 */
export function watchCaptchaChange({ read, apply, now = Date.now, clock = () => performance.now(), timers = { setTimeout, clearTimeout } }) {
  let timer = null
  // { change, until (clock()) }: a clock set back while the service runs
  // does not prolong a change.
  let watched = null
  function wait(ms) {
    timers.clearTimeout(timer)
    timer = timers.setTimeout(() => {
      try {
        end()
      } catch (error) {
        logFailure('settings', 'captcha-restore-failed', error)
        wait(retryMs)
      }
    }, ms)
    timer.unref?.()
  }
  function follow(settings) {
    timers.clearTimeout(timer)
    timer = watched = null
    const { change, unrecorded } = settings
    if (change?.state !== 'active' || !change.expiresAt) return
    const left = unrecorded ? retryMs : Math.min(Math.max(0, change.expiresAt - now()), change.minutes * minute)
    watched = { change, until: clock() + left, unrecorded: !!unrecorded }
    wait(left)
  }
  function end() {
    if (!watched) return
    const { change } = watched
    let settings
    try {
      settings = read(Math.max(now(), change.expiresAt))
    } catch (error) {
      logFailure('settings', 'captcha-restore-not-saved', error)
      settings = { change, unrecorded: true }
    }
    apply(settings)
    follow(settings)
  }
  return Object.freeze({
    follow,
    // After settings were saved: a choice of the administrator's own ends it.
    refresh() {
      const settings = read(now())
      apply(settings)
      follow(settings)
    },
    check() {
      if (!watched) return
      // Already back in force and only not written yet: the timer goes on.
      if (watched.unrecorded ? clock() >= watched.until : clock() >= watched.until || isDue(watched.change, now())) end()
    },
    stop() {
      timers.clearTimeout(timer)
      watched = null
    }
  })
}
