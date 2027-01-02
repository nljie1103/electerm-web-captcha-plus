// The host's sign-in backoff, kept for each verified visitor.
//
// The host counts failed sign-ins per connection address
// (src/app/lib/browser-auth.js). Behind a reverse proxy that is one address for
// everybody, so one visitor's wrong passwords made everybody wait. A visitor
// whose address the trusted proxy has proved gets this budget instead, with the
// host's own numbers: five failures without a wait, then 1, 2, 4 ... 60 seconds,
// forgotten 15 minutes after the last failure or with a successful sign-in.
// Whoever is not known this way stays with the host's budget.
import { clientKey } from './identity.js'

const SECOND = 1000
export const visitorBackoff = Object.freeze({ free: 5, maxSeconds: 60, rememberMs: 15 * 60 * SECOND, capacity: 4096 })

export function createVisitorBackoff({ clock = Date.now, prefix = () => 64 } = {}) {
  // Least recently failed first.
  const visitors = new Map()
  const key = ip => clientKey(ip, prefix())
  function sweep(now) {
    for (const [id, entry] of visitors) {
      if (entry.until > now) break
      visitors.delete(id)
    }
  }
  return {
    // Whether this visitor can have a budget of its own: a table full of recent
    // failures never forgets one of them for a new visitor.
    tracks(ip) {
      const id = key(ip)
      if (id === 'unknown') return false
      sweep(clock())
      return visitors.has(id) || visitors.size < visitorBackoff.capacity
    },
    /** Seconds this visitor still has to wait, or 0. */
    wait(ip) {
      const now = clock()
      const entry = visitors.get(key(ip))
      return entry && entry.until > now && entry.retry > now ? Math.ceil((entry.retry - now) / SECOND) : 0
    },
    failed(ip) {
      const now = clock()
      const id = key(ip)
      const entry = visitors.get(id)
      const count = (entry && entry.until > now ? entry.count : 0) + 1
      const over = count - visitorBackoff.free
      const delay = over < 0 ? 0 : Math.min(visitorBackoff.maxSeconds, 2 ** Math.min(6, over)) * SECOND
      visitors.delete(id)
      visitors.set(id, { count, retry: now + delay, until: now + visitorBackoff.rememberMs })
    },
    succeeded: ip => visitors.delete(key(ip)),
    /** Numbers only, for the status. */
    overview() {
      const now = clock()
      sweep(now)
      let waiting = 0
      for (const entry of visitors.values()) if (entry.retry > now) waiting++
      return { tracked: visitors.size, waiting }
    }
  }
}
