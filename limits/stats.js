// Bounded statistics of the protection layer (docs/rate-limiting.md,
// "Monitoring"). Counters are aggregated into fixed rings of time buckets:
// seconds for the last minute and minutes for the last 24 hours. Nothing is
// stored per request and no address, session or account is recorded, so the
// memory use is constant whatever the traffic.
import { rejectionReasons } from './outcomes.js'

class Series {
  constructor(bucketMs, buckets) {
    this.bucketMs = bucketMs
    this.counts = new Float64Array(buckets)
    this.stamps = new Float64Array(buckets).fill(-1)
  }

  add(now, value = 1) {
    const slot = Math.floor(now / this.bucketMs)
    const i = slot % this.counts.length
    if (this.stamps[i] !== slot) {
      this.stamps[i] = slot
      this.counts[i] = 0
    }
    this.counts[i] += value
  }

  // Sum over the last `span` ms (whole buckets).
  sum(now, span) {
    const last = Math.floor(now / this.bucketMs)
    const first = last - Math.ceil(span / this.bucketMs) + 1
    let total = 0
    for (let i = 0; i < this.counts.length; i++) {
      if (this.stamps[i] >= first && this.stamps[i] <= last) total += this.counts[i]
    }
    return total
  }
}

const span = { minute: 60_000, hour: 3_600_000, day: 86_400_000 }

class Counter {
  constructor() {
    this.seconds = new Series(1000, 60)
    this.minutes = new Series(60_000, 1440)
  }

  add(now, value = 1) {
    this.seconds.add(now, value)
    this.minutes.add(now, value)
  }

  view(now) {
    return {
      lastSecond: this.seconds.sum(now, 1000),
      // The last 60 seconds, exactly (the minute ring is for longer spans).
      lastMinute: this.seconds.sum(now, span.minute),
      lastHour: this.minutes.sum(now, span.hour),
      last24h: this.minutes.sum(now, span.day)
    }
  }
}

export const statOperations = Object.freeze(['issue', 'regenerate', 'verify', 'login', 'mfa', 'email', 'health'])
export const statResources = Object.freeze(['native', 'js', 'slider', 'altcha', 'tianai', 'commercial'])

export function createStats({ capacity = 50 } = {}) {
  const make = names => Object.fromEntries(names.map(name => [name, new Counter()]))
  const received = make(statOperations)
  const accepted = make(statOperations)
  const rejected = make(rejectionReasons)
  const generated = make(statResources)
  const verified = make(statResources)
  const refused = make(statResources)
  const events = []
  let total = 0
  return {
    received(now, operation) {
      total++
      received[operation]?.add(now)
    },
    accepted(now, operation) { accepted[operation]?.add(now) },
    rejected(now, operation, reason, outcome, resource) {
      rejected[reason]?.add(now)
      if (resource) refused[resource]?.add(now)
      events.push({ at: Date.now(), operation, reason, outcome, ...(resource ? { resource } : {}) })
      if (events.length > capacity) events.shift()
    },
    generated(now, resource, cost = 1) { generated[resource]?.add(now, cost) },
    verified(now, resource) { verified[resource]?.add(now) },
    // Rejections of one reason in the last `ms` (for pressure detection).
    recent(now, reasons, ms) {
      return reasons.reduce((sum, reason) => sum + (rejected[reason]?.seconds.sum(now, ms) || 0), 0)
    },
    view(now) {
      const viewAll = counters => Object.fromEntries(Object.entries(counters).map(([name, c]) => [name, c.view(now)]))
      return {
        total,
        received: viewAll(received),
        accepted: viewAll(accepted),
        rejected: viewAll(rejected),
        providers: Object.fromEntries(statResources.map(name => [name, { generated: generated[name].view(now), verified: verified[name].view(now), rejected: refused[name].view(now) }])),
        events: events.slice().reverse()
      }
    }
  }
}
