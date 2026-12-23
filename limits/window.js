// Exact sliding-window counting (docs/rate-limiting.md, "Algorithm").
//
// A window keeps the times of its admitted events, oldest first, for the
// longest span it is asked about (60 s, or an hour for email). An event of
// cost c is admitted when, for every rule, the events in the last `span` ms
// plus c do not exceed the limit. There is no fixed window and so no burst at
// a window boundary: at most `limit` events fall in ANY interval of `span`
// ms. Times come from a monotonic clock, so a change of the system clock
// neither frees nor blocks budget.
export class SlidingWindow {
  constructor() {
    this.times = []
    this.start = 0
  }

  // Forget events older than `span`.
  prune(now, span) {
    const { times } = this
    while (this.start < times.length && times[this.start] <= now - span) this.start++
    if (this.start > 64 && this.start * 2 > times.length) {
      times.splice(0, this.start)
      this.start = 0
    }
  }

  // Events in the last `span` ms (binary search: times are non-decreasing).
  count(now, span) {
    const { times } = this
    let low = this.start
    let high = times.length
    const after = now - span
    while (low < high) {
      const mid = (low + high) >> 1
      if (times[mid] <= after) low = mid + 1
      else high = mid
    }
    return times.length - low
  }

  // Milliseconds until `cost` more events fit under `limit` in `span`; 0
  // when they fit now, Infinity when they never can.
  wait(now, span, limit, cost) {
    if (cost > limit) return Infinity
    const inside = this.count(now, span)
    const excess = inside + cost - limit
    if (excess <= 0) return 0
    // The excess-th oldest event inside the span must leave it first.
    const index = this.times.length - inside + excess - 1
    return Math.max(1, this.times[index] + span - now)
  }

  add(now, cost) {
    for (let i = 0; i < cost; i++) this.times.push(now)
  }

  // Take back up to `cost` events recorded at `at` (an unused reservation).
  refund(at, cost) {
    const { times } = this
    for (let i = times.length - 1; i >= this.start && cost > 0; i--) {
      if (times[i] === at) {
        times.splice(i, 1)
        cost--
      } else if (times[i] < at) break
    }
  }

  get newest() {
    return this.times.length > this.start ? this.times[this.times.length - 1] : -Infinity
  }

  get size() {
    return this.times.length - this.start
  }
}

// Bounded map of windows for one dimension keyed by client, session or
// provider. Keys are kept in least-recently-used order, so expired keys are
// found at the front without scanning active ones. When every slot holds an
// active key, a new key is not tracked separately: it shares the overflow
// window, which has the same limits. An attacker therefore cannot reset an
// active record by flooding the map with new identities (no eviction of
// active keys), and the dimension never fails open when it is full.
export const overflowKey = '\u0000overflow'

export class WindowMap {
  constructor(capacity, span) {
    this.capacity = capacity
    this.span = span
    this.map = new Map()
    this.overflow = new SlidingWindow()
  }

  // Drop expired keys from the front (least recently used first).
  sweep(now, budget = 32) {
    for (const [key, window] of this.map) {
      if (budget-- <= 0 || window.newest > now - this.span) break
      this.map.delete(key)
    }
  }

  // The window for `key`: its own, a new one when there is room, or the
  // shared overflow window when every slot holds an active key.
  get(key, now) {
    const window = this.map.get(key)
    if (window) return { key, window }
    this.sweep(now)
    if (this.map.size >= this.capacity) this.sweep(now, this.capacity)
    if (this.map.size >= this.capacity) return { key: overflowKey, window: this.overflow }
    const created = new SlidingWindow()
    this.map.set(key, created)
    return { key, window: created }
  }

  // Mark a key as just used (it moves to the back).
  touch(key) {
    const window = this.map.get(key)
    if (!window) return
    this.map.delete(key)
    this.map.set(key, window)
  }

  get size() {
    return this.map.size
  }
}
