// Who may use the security console, beyond the host's own session.
//
// Always: a genuine Electerm session. The host's requireSession checks it on
// every request, before anything here (settings/routes/context.js); it is
// issued only after the complete sign-in, and no setting turns it off.
//
// Optionally (ENABLE_CONSOLE_PASSWORD, on by default): the Electerm password
// once in that session. What is kept is a record in this process that the
// password was given in exactly this session, by this identity, under this
// policy. The browser holds nothing but the host's cookie, so there is no
// flag to forge, copy to another browser or carry to another deployment. The
// record cannot outlive the session: without the session no request gets
// here, and a new sign-in gets a new, random session.
import { createHash, timingSafeEqual } from 'node:crypto'

const minute = 60_000
// The host ends every session after twelve hours at the latest.
const maxAge = 12 * 60 * minute
const maxSessions = 256
// Wrong passwords: per Electerm session, and for all sessions together.
const sessionFailures = 5
const sessionWindow = 5 * minute
const globalFailures = 20
// Passwords are compared in blocks of one size, with their length in front:
// the time says neither how long the right one is nor where a wrong one
// differs. Nothing is derived from a password or kept beyond the one the host
// already holds.
const longest = 4096
const block = 4 + 3 * longest
function blockOf(value) {
  const bytes = Buffer.alloc(block)
  bytes.writeUInt32BE(Buffer.byteLength(value))
  bytes.write(value, 4)
  return bytes
}

export function createConsoleSessions({ password, now = Date.now } = {}) {
  const expected = blockOf(password)
  const sessions = new Map()
  let failures = []
  // The session cookie itself is not kept, only its digest.
  const keyOf = ({ binding, identity }) => createHash('sha256').update(JSON.stringify(['electerm-plus/console/v1', binding, identity])).digest('hex')
  function clean(at) {
    for (const [key, entry] of sessions) if (at - entry.at > maxAge) sessions.delete(key)
    failures = failures.filter(f => f.at > at - sessionWindow)
  }
  const verified = who => sessions.has(keyOf(who)) && now() - sessions.get(keyOf(who)).at <= maxAge
  return {
    verified,
    /** { ok: true }, { ok: false } or { retryAfter } in seconds. */
    verify(who, supplied) {
      const at = now()
      clean(at)
      const key = keyOf(who)
      const own = failures.filter(f => f.key === key)
      const recent = failures.filter(f => f.at > at - minute)
      const until = Math.max(
        own.length >= sessionFailures ? own[own.length - sessionFailures].at + sessionWindow : 0,
        recent.length >= globalFailures ? recent[recent.length - globalFailures].at + minute : 0
      )
      if (until > at) return { retryAfter: Math.ceil((until - at) / 1000) }
      if (typeof supplied !== 'string' || supplied.length > longest || !timingSafeEqual(expected, blockOf(supplied))) {
        failures.push({ key, at })
        return { ok: false }
      }
      failures = failures.filter(f => f.key !== key)
      if (sessions.size >= maxSessions) sessions.delete(sessions.keys().next().value)
      sessions.set(key, { at })
      return { ok: true }
    },
    /** The requirement was switched on: everyone gives the password again. */
    clear: () => sessions.clear()
  }
}
