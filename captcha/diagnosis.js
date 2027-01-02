// Five separate facts about a commercial provider, and one thing to do next.
// A reachable server is no working verification, a working verification is no
// loaded widget, and none of them is a real person's success. What nobody has
// observed is said to be unknown. The console (settings/captcha-diagnosis.js)
// and the host terminal (scripts/manager/captcha_diagnosis.py) have a text for
// every code; a test compares the three.
import { answered } from './outcomes.js'

export const factStates = Object.freeze({
  // Whether a browser brought back an answer of the widget.
  browser: ['answered', 'no-answer-yet', 'not-seen'],
  // Whether this server gets an answer from the vendor's server at all.
  server: ['reached', 'unreachable', 'service-error', 'rate-limited', 'unclear', 'not-checked'],
  // Whether the verification interface answers as documented.
  interface: ['answers', 'service-error', 'unconfirmed', 'not-checked'],
  // Whether the vendor confirmed a person's proof.
  verified: ['yes', 'not-seen'],
  // Whether a fallback CAPTCHA may replace this one.
  fallback: ['off', 'not-included', 'no-hostname', 'waiting', 'active', 'no-renderer']
})
export const advices = Object.freeze(['none', 'test', 'keys', 'hostname', 'network', 'vendor', 'quota', 'bypass', 'browser', 'retry'])

const probed = { 'ok': 'reached', 'reachable': 'reached', 'config': 'reached', 'rate-limited': 'rate-limited', 'inconclusive': 'unclear' }
const serverOf = (result, code) => result === 'unavailable' ? (/^(?:http-5|internal-error)/.test(code || '') ? 'service-error' : 'unreachable') : probed[result]
const outcomeServer = { 'timeout': 'unreachable', 'network': 'unreachable', 'service-error': 'service-error', 'rate-limited': 'rate-limited', 'unexpected': 'unclear' }

/**
 * seen: the provider's record (captcha/outcomes.js) or null. state: its entry
 * in the health monitor's snapshot, or undefined. fallback: one of
 * factStates.fallback, decided by the caller.
 */
export function diagnose({ seen, state, fallback }) {
  const facts = {}
  facts.browser = seen?.lastReturned ? { state: 'answered', at: seen.lastReturned } : seen?.lastIssued ? { state: 'no-answer-yet', at: seen.lastIssued } : { state: 'not-seen' }

  // The latest evidence counts, from the monitor's check or a sign-in.
  const probe = state?.lastResult && { at: state.lastCheck, state: serverOf(state.lastResult, state.code), result: state.lastResult }
  const call = seen?.last && { at: seen.last.at, state: answered.includes(seen.last.outcome) ? 'reached' : outcomeServer[seen.last.outcome] }
  const latest = [probe, call].filter(e => e?.state).sort((a, b) => b.at - a.at)[0]
  facts.server = latest ? { state: latest.state, at: latest.at } : { state: 'not-checked' }

  // Only a documented answer to a verification request shows this; for Tencent
  // and GeeTest the monitor's check cannot (captcha/reachability.js).
  const good = Math.max(seen?.lastAnswered || 0, ['ok', 'config'].includes(probe?.result) ? probe.at : 0)
  facts.interface = latest?.state === 'service-error' && latest.at >= good
    ? { state: 'service-error', at: latest.at }
    : good ? { state: 'answers', at: good } : latest ? { state: 'unconfirmed' } : { state: 'not-checked' }
  facts.verified = seen?.lastVerified ? { state: 'yes', at: seen.lastVerified } : { state: 'not-seen' }
  facts.fallback = { state: fallback }

  const problem = seen?.lastProblem && seen.lastProblem.at > (seen.lastVerified || 0) ? seen.lastProblem.outcome : null
  const current = facts.server.state
  const advice = probe?.result === 'config' || problem === 'config'
    ? 'keys'
    : problem === 'hostname'
      ? 'hostname'
      : current === 'unreachable'
        ? 'network'
        : current === 'service-error'
          ? 'vendor'
          : current === 'rate-limited'
            ? 'quota'
            : problem === 'bypass'
              ? 'bypass'
              : facts.browser.state === 'no-answer-yet' && seen.issued >= 3
                ? 'browser'
                : facts.verified.state === 'yes'
                  ? 'none'
                  : seen?.last ? 'retry' : 'test'
  return { ...facts, advice }
}
