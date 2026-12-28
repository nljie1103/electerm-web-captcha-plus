// The life of every CAPTCHA on the page, one record per part:
//
//   uninitialized  waits for the visitor's click (Tianai, slider)
//   loading        a new challenge was requested from the server
//   initializing   the challenge is here, its widget is not yet
//   ready          the widget waits for the visitor
//   verifying      the server is checking the answer
//   verified       accepted; expiresAt is the server's own limit
//   expired        was accepted, or was never answered in time
//   failed         refused, or the widget reported an error
//   unavailable    the provider or its script gave no answer
//
//   uninitialized -> loading -> initializing -> ready -> verifying -> verified
//        ^                                                               |
//        +---- expired / failed / unavailable --- retry ---- loading <---+
//
// A record changes only for its own part. Nothing here is trusted by the
// server: it numbers its answers, keeps its own deadlines and refuses a part
// ID it has replaced; this file shows what it said and asks again.
//
// No React and no DOM, so every path is tested without a browser
// (test/captcha-controller.test.js).
import { isCaptchaErrorCode } from './captcha-errors.js'
import { answerKey, captchaParts } from './captcha-parts.js'
import { commercialCaptcha } from './captcha-display.js'
import { deadlines } from './request.js'

// Verifications at the same time; the server's default per-client limit.
export const maxVerifying = 2
// New challenges are asked for one after another, this far apart: the
// server's default is two a second.
export const requestSpacingMs = 600
// A refusal that ends within this time is waited out without the visitor.
export const shortWaitSeconds = 15
export const maxRepeats = 3
// An expired commercial part gets its widget back without a click, this many
// times in a row: Turnstile may solve itself again and again on a page that
// nobody uses. A retry by the visitor starts the count anew.
export const maxRenewals = 5

const receiptPattern = /^[a-f0-9]{64}$/
const active = new Set(['ready', 'initializing', 'verifying'])

export function createCaptchaController({ challenge, post, onChange = () => {}, onLost = () => {}, clearAnswer = () => {}, now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout, visible = () => true }) {
  const id = challenge.id
  const records = new Map()
  const queue = []
  let requesting = false
  let lastRequest = -Infinity
  let queueTimer, deadlineTimer
  let receipt = null
  let retryAt = 0
  let sequence = 0
  let lost = false
  let disposed = false

  for (const part of captchaParts(challenge)) {
    records.set(answerKey(part), {
      key: answerKey(part),
      type: part.type,
      part,
      phase: part.deferred ? 'uninitialized' : 'initializing',
      // The vendor's script runs; its widget may still be missing.
      sdk: false,
      closed: false,
      error: null,
      // Why the challenge now on show replaced another one.
      note: null,
      verifiedAt: 0,
      expiresAt: 0,
      retryAt: 0,
      renewals: 0,
      repeats: 0,
      busy: false
    })
  }

  const all = () => [...records.values()]
  const keys = test => all().filter(test).map(record => record.key)
  function snapshot() {
    return {
      id,
      verified: keys(r => r.phase === 'verified'),
      pending: keys(r => r.phase === 'verifying'),
      retrying: keys(r => r.phase === 'loading'),
      failedParts: keys(r => ['expired', 'failed', 'unavailable'].includes(r.phase)),
      partErrors: Object.fromEntries(all().filter(r => r.error).map(r => [r.key, r.error])),
      replacements: Object.fromEntries(all().map(r => [r.key, r.part])),
      parts: Object.fromEntries(all().map(({ key, type, part, phase, sdk, closed, error, note, verifiedAt, expiresAt, retryAt }) => [key, { key, type, id: part.id, phase, sdk, closed, error, note, verifiedAt, expiresAt, retryAt }])),
      receipt,
      expires: receipt ? Math.min(...all().map(r => r.expiresAt)) : 0,
      retryAt,
      failed: lost
    }
  }
  const changed = () => {
    if (disposed) return
    schedule()
    onChange(snapshot())
  }

  // Deadlines are points in time, not running timers: a page that was
  // suspended finds out what is over as soon as it runs again (wake).
  function schedule() {
    clearTimer(deadlineTimer)
    const next = Math.min(Infinity, ...all().filter(r => r.expiresAt && r.phase !== 'verifying').map(r => r.expiresAt), ...[retryAt, ...all().map(r => r.retryAt)].filter(at => at > now()))
    if (next === Infinity || disposed) return
    deadlineTimer = setTimer(() => {
      if (!expire()) changed()
    }, Math.max(20, Math.min(next - now(), 60_000)))
  }
  function expire() {
    if (disposed || lost) return false
    if (retryAt && retryAt <= now()) retryAt = 0
    const over = all().filter(r => r.expiresAt && r.expiresAt <= now() && (r.phase === 'verified' || active.has(r.phase)) && r.phase !== 'verifying')
    for (const record of over) end(record, 'expired', 'captcha-expired')
    if (!over.length) return false
    renew()
    changed()
    return true
  }
  function end(record, phase, error) {
    record.phase = phase
    record.error = error
    record.verifiedAt = 0
    record.expiresAt = 0
    receipt = null
    clearAnswer(record.key)
  }
  // The vendor's own widget comes back by itself, with a line that says why.
  // Only what expired: after an error the visitor decides. A hidden page
  // waits until somebody looks at it.
  function renew() {
    if (!visible()) return
    for (const record of all()) {
      if (record.phase !== 'expired' || !commercialCaptcha(record.type) || record.renewals >= maxRenewals) continue
      record.renewals++
      enqueue(record, 'captcha-expired')
    }
  }

  // What the server knows about every part. Answers can cross on the way;
  // only the newest one counts.
  function sync(state) {
    if (!state || typeof state !== 'object' || !state.partExpiresInMs || !Array.isArray(state.verifiedParts)) return
    if (Number.isInteger(state.sequence)) {
      if (state.sequence < sequence) return
      sequence = state.sequence
    }
    const at = now()
    for (const record of all()) {
      const ttl = state.partExpiresInMs[record.key]
      if (state.verifiedParts.includes(record.key)) {
        if (record.phase !== 'verified') {
          record.phase = 'verified'
          record.verifiedAt = at
          record.error = null
          record.note = null
        }
        record.expiresAt = at + (Number.isFinite(ttl) ? Math.max(0, ttl) : 0)
      } else {
        const own = Number.isFinite(ttl) ? at + Math.max(0, ttl) : 0
        if (record.phase === 'verified' || (active.has(record.phase) && !record.busy && state.failedParts?.includes(record.key))) end(record, state.expiredParts?.includes(record.key) ? 'expired' : 'failed', state.expiredParts?.includes(record.key) ? 'captcha-expired' : record.error)
        else record.expiresAt = active.has(record.phase) ? own : 0
      }
    }
    if (typeof state.receipt === 'string' && receiptPattern.test(state.receipt) && all().every(r => r.phase === 'verified')) receipt = state.receipt
    if (!all().every(r => r.phase === 'verified')) receipt = null
  }
  // The server no longer knows this challenge: the page needs another one.
  function lose() {
    if (lost || disposed) return
    lost = true
    receipt = null
    for (const record of all()) end(record, 'expired', null)
    changed()
    onLost()
  }
  const holdOff = (seconds) => {
    retryAt = Math.max(retryAt, now() + Math.max(1, Math.min(3600, seconds)) * 1000)
  }
  const busyServer = ({ status, data }) => status === 429 || (status === 503 && data?.error === 'server-busy')
  const errorOf = (record, data, fallback) => typeof data?.error === 'string' && isCaptchaErrorCode(data.error) ? data.error : fallback

  async function verify(key, proof) {
    const record = records.get(key)
    if (disposed || lost || !record || !['ready', 'initializing'].includes(record.phase) || record.busy) return
    if (all().filter(r => r.phase === 'verifying').length >= maxVerifying) return
    const part = record.part
    record.phase = 'verifying'
    record.busy = true
    record.error = null
    changed()
    let answer
    for (;;) {
      try {
        answer = await post({ action: 'verify', captchaId: id, part: key, partId: part.id, proof }, deadlines.verify)
      } catch (error) {
        answer = { status: 0, code: error.name === 'TimeoutError' ? 'request-timeout' : 'request-failed' }
      }
      if (disposed || lost || record.part !== part) return
      // Refused before the answer was looked at: it is still good, and the
      // visitor has nothing to repeat.
      if (busyServer(answer) && (answer.retryAfter || 1) <= shortWaitSeconds && record.repeats < maxRepeats) {
        record.repeats++
        await new Promise(resolve => setTimer(resolve, (answer.retryAfter || 1) * 1000))
        if (disposed || lost || record.part !== part) return
        continue
      }
      break
    }
    record.busy = false
    record.repeats = 0
    const { status, data } = answer
    if (status === 200 && data?.verified === key) {
      record.renewals = record.type === 'turnstile' ? record.renewals : 0
      sync(data)
      if (record.phase !== 'verified') end(record, 'failed', 'request-failed')
    } else if (status === 410 || status === 401) return lose()
    else {
      if (busyServer(answer)) holdOff(answer.retryAfter || 5)
      if (status === 409) end(record, 'failed', 'captcha-state-changed')
      else if (status === 503 && !busyServer(answer)) end(record, 'unavailable', errorOf(record, data, 'captcha-unavailable'))
      else if (busyServer(answer)) end(record, 'failed', 'request-rate-limited')
      else if (status === 0) end(record, 'failed', answer.code)
      else {
        const expired = data?.error === 'captcha-expired' || data?.expired === true
        end(record, expired ? 'expired' : 'failed', errorOf(record, data, expired ? 'captcha-expired' : null))
        renew()
      }
    }
    changed()
  }

  function enqueue(record, note = null) {
    if (queue.includes(record.key)) return
    record.phase = 'loading'
    record.note = note
    record.expiresAt = 0
    clearAnswer(record.key)
    queue.push(record.key)
    pump()
  }
  function pump() {
    clearTimer(queueTimer)
    if (disposed || lost || requesting || !queue.length) return
    const wait = Math.max(retryAt - now(), lastRequest + requestSpacingMs - now())
    if (wait > 0) {
      queueTimer = setTimer(pump, wait)
      return
    }
    const record = records.get(queue.shift())
    if (!record || record.phase !== 'loading') return pump()
    lastRequest = now()
    // A service that is still starting (Tianai) must not hold up the others.
    const slow = record.type === 'tianai'
    requesting = !slow
    replace(record).finally(() => {
      if (!slow) requesting = false
      if (disposed) return
      changed()
      pump()
    })
    if (slow) pump()
  }
  async function replace(record) {
    let answer
    try {
      answer = await post({ captchaId: id, retryPart: record.key }, deadlines.part)
    } catch (error) {
      answer = { status: 0, code: error.name === 'TimeoutError' ? 'request-timeout' : 'request-failed' }
    }
    if (disposed || lost || record.phase !== 'loading') return
    const { status, data, retryAfter } = answer
    if (status === 200 && data?.part && answerKey(data.part) === record.key && typeof data.part.id === 'string') {
      record.part = data.part
      record.phase = 'initializing'
      record.sdk = false
      record.closed = false
      record.error = null
      record.repeats = 0
      record.retryAt = 0
      sync(data)
      return
    }
    if (status === 410) return lose()
    // Still valid on the server: the answer that said so never arrived.
    if (status === 409 && data?.verifiedParts?.includes(record.key)) {
      record.phase = 'initializing'
      return sync(data)
    }
    if ((busyServer(answer) || status === 409) && record.repeats < maxRepeats && (retryAfter || 1) <= shortWaitSeconds) {
      record.repeats++
      holdOff(retryAfter || 1)
      queue.unshift(record.key)
      return
    }
    record.repeats = 0
    record.note = null
    if (busyServer(answer)) {
      holdOff(retryAfter || 5)
      return end(record, 'failed', 'request-rate-limited')
    }
    if (status === 503) {
      // Only this part waits; the others have nothing to do with it.
      record.retryAt = now() + Math.max(1, Math.min(60, retryAfter || 5)) * 1000
      return end(record, 'unavailable', 'captcha-unavailable')
    }
    end(record, 'failed', status === 0 ? answer.code : 'request-failed')
  }

  sync(challenge)
  schedule()

  return {
    snapshot,
    verify,
    /** The visitor asks for a new challenge: after an error, or to replace one. */
    retry(key) {
      const record = records.get(key)
      if (disposed || lost || !record || ['loading', 'verifying', 'verified'].includes(record.phase) || record.retryAt > now()) return
      record.renewals = 0
      enqueue(record)
      changed()
    },
    /** The vendor's script is loaded; nothing more is known. */
    loaded(key, partId) {
      const record = records.get(key)
      if (disposed || lost || record?.part.id !== partId || record.sdk) return
      record.sdk = true
      changed()
    },
    /** The widget is there; seen 'closed': what it shows cannot be read
     * (widget-painted.js). Reports of a replaced widget do not count. */
    ready(key, partId, seen) {
      const record = records.get(key)
      if (disposed || lost || record?.part.id !== partId || record.phase !== 'initializing') return
      record.phase = 'ready'
      record.closed = seen === 'closed'
      changed()
    },
    /** The widget reports an error, or gave up. */
    fail(key, code, partId) {
      const record = records.get(key)
      if (disposed || lost || !record || (partId !== undefined && record.part.id !== partId) || !['initializing', 'ready'].includes(record.phase)) return
      const known = isCaptchaErrorCode(code) ? code : null
      end(record, known && /(?:sdk-unavailable|sdk-timeout|geetest-offline)$/.test(known) ? 'unavailable' : 'failed', known)
      changed()
    },
    /** What a refused sign-in said about this challenge; false: nothing. */
    refused(state) {
      if (disposed || lost || !Array.isArray(state?.verifiedParts)) return false
      sync(state)
      renew()
      changed()
      return true
    },
    /** The page runs or is seen again: what is over is over. */
    wake() {
      if (disposed || lost) return
      if (!expire()) {
        renew()
        changed()
      }
      pump()
    },
    dispose() {
      disposed = true
      clearTimer(queueTimer)
      clearTimer(deadlineTimer)
      queue.length = 0
    }
  }
}
