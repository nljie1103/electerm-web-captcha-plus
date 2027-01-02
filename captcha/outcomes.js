// What this process has seen of each commercial provider while people signed in
// or tested it, for the console and the host terminal. Nothing reads it to
// decide a sign-in, and no request is made for it. Fixed categories, counts and
// times only: never a token, a key, an answer's content or a visitor.
import { providerFingerprint } from './configuration.js'

//   verified        the vendor confirmed a proof
//   refused         it answered "not verified", whatever its reason
//   expired         the proof was too old or already used
//   hostname        the proof belongs to another hostname
//   config          it does not accept the key, the account or this server
//   rate-limited    it answered "too many requests"
//   bypass          it lets everybody through during its own incident
//   service-error   HTTP 5xx, or an internal error it reports
//   unexpected      something answered, in no documented form
//   timeout, network  no answer
//   browser-ticket  the vendor's script in the browser gave up
export const outcomes = Object.freeze(['verified', 'refused', 'expired', 'hostname', 'config', 'rate-limited', 'bypass', 'service-error', 'unexpected', 'timeout', 'network', 'browser-ticket'])
// The verification interface itself answered, in its documented form.
export const answered = Object.freeze(['verified', 'refused', 'expired', 'hostname', 'config', 'bypass'])
// Not about the visitor: what an administrator should know.
export const problems = Object.freeze(['hostname', 'config', 'rate-limited', 'bypass', 'service-error', 'unexpected', 'timeout', 'network'])

export function createOutcomeLog(now = Date.now) {
  const seen = new Map()
  // New keys start a new record: what was seen before says nothing about them.
  const entry = (env, provider) => {
    const key = providerFingerprint(env, provider)
    if (seen.get(provider)?.key !== key) seen.set(provider, { key, since: now(), issued: 0, returned: 0, counts: {} })
    return seen.get(provider)
  }
  return {
    /** A sign-in page got this provider's widget. */
    issued(env, provider) {
      const s = entry(env, provider)
      s.issued++
      s.lastIssued = now()
    },
    /** A browser sent an answer of this provider's widget. */
    returned(env, provider) {
      const s = entry(env, provider)
      s.returned++
      s.lastReturned = now()
    },
    record(env, provider, outcome) {
      if (!outcomes.includes(outcome)) outcome = 'unexpected'
      const s = entry(env, provider)
      const at = now()
      s.counts[outcome] = (s.counts[outcome] || 0) + 1
      if (outcome === 'browser-ticket') return
      s.last = { outcome, at }
      if (answered.includes(outcome)) s.lastAnswered = at
      if (outcome === 'verified') s.lastVerified = at
      if (problems.includes(outcome)) s.lastProblem = { outcome, at }
    },
    /** null, or the record of these settings. */
    report(env, provider) {
      const s = seen.get(provider)
      if (!s || s.key !== providerFingerprint(env, provider)) return null
      return { ...structuredClone(s), key: undefined }
    }
  }
}
