// Which signed-in browsers still meet the active policy, and ending those that
// do not. The host issues and keeps the sessions; it has no interface for
// another module to end one. What it does have is its own sign-out, which
// removes the session and closes that browser's terminals. This module
// remembers how each session was obtained and, when a committed change asks
// for more than that, signs it out there (host-compat.js, hostSignOut).
//
// A session ends when a new sign-in would now need something that it never
// showed: a second factor that was not given, or anything beyond the password
// after its address lost the allowlist's exemption. Everything else keeps it:
// see docs/install.md, "Sessions after a change".
import { createHash } from 'node:crypto'
import { hostSignOut, issuedSession, sessionBinding } from '../host-compat.js'
import { logFailure } from '../failure-log.js'

// The host ends every session after twelve hours at the latest.
const lifetime = 12 * 60 * 60_000
const capacity = 4096
const atOnce = 8
const retryMs = 15_000
const on = value => ['1', 'true'].includes(String(value))
const captchas = env => String(env.CAPTCHA_TYPE || 'none').split(',').some(type => type.trim() && type.trim() !== 'none')
const fingerprint = value => createHash('sha256').update('electerm-plus/factor/v1\0' + value).digest('hex')

/** What a policy asks for after the password: { email, totp } name the mailbox and the authenticator. */
export function factorsOf(env) {
  return {
    ...(on(env.ENABLE_EMAIL_2FA) && { email: fingerprint(String(env.AUTH_EMAIL || '').trim().toLowerCase()) }),
    ...(on(env.ENABLE_TOTP) && { totp: fingerprint(String(env.TOTP_SECRET || '').replace(/[\s=]/g, '').toUpperCase()) })
  }
}

function meets(session, { env, whitelist }) {
  if (whitelist.includes(session.address)) return true
  if (session.exempt && captchas(env)) return false
  const needed = Object.entries(factorsOf(env))
  const given = ([name, id]) => session.factors[name] === id
  return env.MFA_MODE === 'any' && needed.length ? needed.some(given) : needed.every(given)
}

export function createSessionRegister({ signOut = hostSignOut, now = Date.now, onResult = () => {} } = {}) {
  const sessions = new Map()
  let untracked = 0
  let timer = null
  const clean = () => {
    for (const [id, session] of sessions) if (now() - session.at >= lifetime) sessions.delete(id)
  }
  // The address of the request that carries this session now, and the factors
  // its browser has just shown in the console, as the session's own.
  const asNow = (session, id, acting) => acting && acting.id === id
    ? { ...session, address: acting.address || session.address, factors: { ...session.factors, ...acting.factors } }
    : session
  const falling = (policy, acting) => [...sessions].filter(([id, session]) => !session.due && !meets(asNow(session, id, acting), policy)).map(([id]) => id)

  async function end(ids) {
    let ended = 0
    const queue = [...ids]
    await Promise.all(Array.from({ length: atOnce }, async () => {
      for (let id = queue.shift(); id; id = queue.shift()) {
        const session = sessions.get(id)
        if (!session) continue
        try {
          await signOut(id, session)
          sessions.delete(id)
          ended++
        } catch (e) { logFailure('login', 'session-end-failed', e) }
      }
    }))
    if (sessions.size && !timer && [...sessions.values()].some(s => s.due && !s.held)) {
      timer = setTimeout(() => {
        timer = null
        end(waiting()).then(count => count && onResult({ ended: count, failed: waiting().length }))
      }, retryMs)
      timer.unref()
    }
    return ended
  }
  function waiting() {
    clean()
    return [...sessions].filter(([, s]) => s.due && !s.held).map(([id]) => id)
  }

  return {
    /** A sign-in the host has just answered: how this session was obtained. */
    issued(req, res, { address, exempt, factors }) {
      const id = issuedSession(res.getHeader('Set-Cookie'))
      if (!id) return null
      clean()
      // The host replaced the session this browser had before.
      sessions.delete(sessionBinding(req))
      if (sessions.size >= capacity) {
        untracked++
        return null
      }
      sessions.set(id, { at: now(), address, exempt, factors, origin: req.headers.origin, host: req.headers.host, path: req.originalUrl, local: { host: req.socket.localAddress, port: req.socket.localPort } })
      return id
    },
    /** What a policy would end: { end, keep, own }. Nothing changes. */
    preview(policy, acting) {
      clean()
      const ids = falling(policy, acting)
      return { end: ids.length, keep: sessions.size - ids.length, own: ids.includes(acting?.id) }
    },
    /**
     * The policy is active: end what no longer meets it. The session of the
     * request that made the change ends with endHeld(), after its answer.
     */
    async enforce(policy, acting) {
      clean()
      for (const [id, session] of sessions) {
        const current = asNow(session, id, acting)
        if (session.due) continue
        if (meets(current, policy)) {
          // From here on it is a session like any other under this policy.
          sessions.set(id, { ...current, exempt: session.exempt && policy.whitelist.includes(current.address) })
        } else sessions.set(id, { ...current, due: true, held: id === acting?.id })
      }
      const ids = waiting()
      const ended = ids.length ? await end(ids) : 0
      const own = !!sessions.get(acting?.id)?.held
      const result = { ended, failed: waiting().length, kept: [...sessions.values()].filter(s => !s.due).length, own }
      if (ended || result.failed) onResult(result)
      return result
    },
    async endHeld(id) {
      const session = sessions.get(id)
      if (!session?.held) return
      session.held = false
      const ended = await end([id])
      onResult({ ended, failed: waiting().length })
    },
    /** Whether the console must refuse a session the host still accepts. */
    refused: id => !!sessions.get(id)?.due,
    status: () => ({ tracked: sessions.size, notEnded: waiting().length, untracked })
  }
}
