// The host's task service as the console sees it: one poll for the whole
// page, what a running task means for this session, and which result the
// administrator has not seen yet.
import { useEffect, useRef, useState } from 'react'

// A running task, or the section that starts one: soon. Otherwise only to
// notice a task started elsewhere.
const fastMs = 3000
const slowMs = 20000
// How long a finished repair is announced on every page of the console.
const announceMs = 24 * 60 * 60 * 1000
const seenKey = 'captcha-plus-repair-seen'

export const working = agent => ['queued', 'running'].includes(agent?.state)
export const repairing = agent => working(agent) && agent.operation === 'repair-ip'

/** Which result to announce: a repair that ended lately and was not closed,
 *  unless the sites were verified since a failure and still are. */
export function repairToAnnounce(agent, seen, now = Date.now()) {
  if (repairing(agent)) return 'running'
  if (agent?.operation !== 'repair-ip' || !['succeeded', 'failed'].includes(agent.state) || !agent.finishedAt) return null
  if (agent.finishedAt <= seen || now - agent.finishedAt > announceMs) return null
  const { then, now: standing } = repairState(agent)
  return then === 'resolved' && standing === 'verified' ? null : agent.state
}

/**
 * A finished repair as two separate things: how it ended, which is history,
 * and what holds now, for every domain.
 *
 * then: 'completed', 'partial' (some domains left as they were), 'failed',
 *   'stuck' (and undoing it was not completed), or 'resolved': failed,
 *   but the sites were verified later, for example by a repair in the terminal.
 * now: 'verified': every domain in question carries the proof; 'partial': some
 *   do not, although their site answers; 'lost': some site no longer does;
 *   'unconfirmed': nothing lost, but of some domain nothing is known. Without
 *   a verification that counts: 'restored' (the original configuration was put
 *   back), 'off' (no proxy is trusted any more, and nobody noted why),
 *   'changed' (the trust is another one now), 'unrecorded'; or null: the
 *   repair failed, and no earlier one is in force either.
 * domains: [{ domain, state: 'holds'|'unknown'|'lost'|'left'|'gone'|'unchecked', why, code }].
 * silent: the host's task service does not run, so nobody looked.
 * untouched: it failed before it changed anything, so nothing was undone.
 */
export function repairState(agent) {
  const proof = agent.proof
  const left = proof?.refused ?? agent.notRepaired ?? []
  const looked = proof?.domains ?? []
  const domains = [
    ...looked.map(({ domain, answer, why }) => ({ domain, state: answer, ...(why ? { why } : {}) })),
    ...left.filter(item => !looked.some(({ domain }) => domain === item.domain)).map(({ domain, code }) => ({ domain, state: 'left', code }))
  ]
  const failed = agent.state === 'failed'
  const standing = proof?.state ?? 'in-force'
  const has = (...states) => domains.some(({ state }) => states.includes(state))
  const unknown = proof === undefined || !domains.length || has('unknown', 'gone', 'unchecked')
  // Verified since: all of them, which an earlier release cannot tell apart.
  const since = proof?.full === undefined ? proof?.at : proof.full?.at
  return {
    then: failed
      ? (unfinished.includes(agent.errorCode) ? 'stuck' : standing === 'in-force' && agent.finishedAt && since > agent.finishedAt ? 'resolved' : 'failed')
      : agent.notRepaired?.length ? 'partial' : 'completed',
    now: standing !== 'in-force' || (failed && !looked.length)
      ? (failed ? null : standing === 'in-force' ? 'unconfirmed' : standing)
      : has('lost') ? 'lost' : unknown ? 'unconfirmed' : has('left') ? 'partial' : 'verified',
    domains,
    silent: agent.available === false,
    untouched: failed && (['checking', 'backup'].includes(agent.phase) || proof?.untouched === true)
  }
}
// The host could not put back what the repair had changed, or not find out
// (scripts/proxy_repair/verification.py, UNFINISHED).
const unfinished = ['rollback-incomplete', 'repair-pending', 'site-edited']

const readSeen = () => {
  try {
    return Number(localStorage.getItem(seenKey)) || 0
  } catch { return 0 }
}

/**
 * { agent, connection, restarting, submitted(job), announce, close() }.
 * restarting(): 'repair' or 'update' while a task that restarts Electerm was
 * under way when this page last heard of it, else null.
 */
export function useHostJob({ call, open, watching }) {
  const [agent, setAgent] = useState(null)
  const [connection, setConnection] = useState('')
  const [seen, setSeen] = useState(readSeen)
  const latest = useRef(null)
  const update = (next) => {
    latest.current = next
    setAgent(next)
  }
  const fast = watching || working(agent)
  useEffect(() => {
    if (!open) return undefined
    let alive = true
    let inFlight = false
    const poll = async () => {
      if (inFlight) return
      inFlight = true
      try {
        const response = await call('api/update/status')
        if (!alive) return
        if (!response.ok) return setConnection([401, 403].includes(response.status) ? 'session' : 'offline')
        const status = await response.json()
        if (!alive) return
        setConnection('')
        update(status)
      } catch {
        if (alive) setConnection('offline')
      } finally {
        inFlight = false
      }
    }
    poll()
    const timer = setInterval(poll, fast ? fastMs : slowMs)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [open, fast])
  return {
    agent,
    connection,
    restarting: () => working(latest.current) ? (latest.current.operation === 'repair-ip' ? 'repair' : 'update') : null,
    submitted: job => update({ ...latest.current, phase: null, finishedAt: null, ...job, state: 'queued' }),
    announce: repairToAnnounce(agent, seen),
    close: () => {
      try {
        localStorage.setItem(seenKey, String(agent.finishedAt))
      } catch { /* Announced again on the next visit. */ }
      setSeen(agent.finishedAt)
    }
  }
}
