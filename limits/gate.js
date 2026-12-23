// Concurrency gates (docs/rate-limiting.md, "Concurrency and queues").
//
// A gate admits at most `limit()` holders at once. When it is full, a caller
// may wait in a bounded first-in-first-out queue for at most `waitMs`; a full
// queue, the deadline, or an aborted signal end the wait with a classified
// error. The limit is read on every admission, so a policy change applies to
// the next caller without resetting anything. Each permit is released exactly
// once, however the operation ends.
import { QUEUE_FULL, CONCURRENCY_LIMITED, CANCELLED, httpAnswer } from './outcomes.js'

export class LimitError extends Error {
  constructor(outcome, reason, retryMs = 1000) {
    super(outcome)
    this.name = 'LimitError'
    this.outcome = outcome
    this.reason = reason
    this.retryMs = retryMs
  }

  // The HTTP answer for this refusal (429 or 503 with Retry-After).
  get answer() {
    return httpAnswer(this.outcome, this.retryMs)
  }
}

const noop = () => {}

export function createGate(name, { limit, queue = () => 0, waitMs = () => 0, timers = { setTimeout, clearTimeout } } = {}) {
  let active = 0
  const waiting = []
  function permit() {
    active++
    let held = true
    return () => {
      if (!held) return
      held = false
      active--
      next()
    }
  }
  function next() {
    while (waiting.length && active < limit()) {
      const entry = waiting.shift()
      entry.done(permit())
    }
  }
  // A permit now, or null.
  function tryAcquire() {
    if (active >= limit() || waiting.length) return null
    return permit()
  }
  // A permit, waiting in the bounded queue if allowed. Rejects with
  // LimitError: CONCURRENCY_LIMITED (no queue), QUEUE_FULL (queue full or
  // waited too long) or CANCELLED (signal aborted).
  function acquire({ signal } = {}) {
    if (signal?.aborted) return Promise.reject(new LimitError(CANCELLED, name))
    const now = tryAcquire()
    if (now) return Promise.resolve(now)
    if (queue() <= 0) return Promise.reject(new LimitError(CONCURRENCY_LIMITED, name))
    if (waiting.length >= queue()) return Promise.reject(new LimitError(QUEUE_FULL, name))
    return new Promise((resolve, reject) => {
      let timer = null
      let onAbort = noop
      const entry = {
        done(release) {
          timers.clearTimeout(timer)
          signal?.removeEventListener('abort', onAbort)
          resolve(release)
        }
      }
      const leave = (error) => {
        const index = waiting.indexOf(entry)
        if (index < 0) return
        waiting.splice(index, 1)
        timers.clearTimeout(timer)
        signal?.removeEventListener('abort', onAbort)
        reject(error)
      }
      onAbort = () => leave(new LimitError(CANCELLED, name))
      timer = timers.setTimeout(() => leave(new LimitError(QUEUE_FULL, name)), waitMs())
      timer?.unref?.()
      signal?.addEventListener('abort', onAbort, { once: true })
      waiting.push(entry)
    })
  }
  return {
    name,
    tryAcquire,
    acquire,
    get active() { return active },
    get queued() { return waiting.length },
    get limit() { return limit() }
  }
}

// Concurrency per key (client address or session), try-only: a key at its
// limit is refused at once. Entries exist only while a key holds a permit,
// so the map is bounded by the global concurrency of the operations using it.
export function createKeyedGate(name, { limit, capacity }) {
  const counts = new Map()
  function tryAcquire(key) {
    const held = counts.get(key) || 0
    if (held >= limit() || (!held && counts.size >= capacity)) return null
    counts.set(key, held + 1)
    let done = false
    return () => {
      if (done) return
      done = true
      const left = counts.get(key) - 1
      if (left > 0) counts.set(key, left)
      else counts.delete(key)
    }
  }
  return {
    name,
    tryAcquire,
    held: key => counts.get(key) || 0,
    get size() { return counts.size }
  }
}
