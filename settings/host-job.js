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
 * now: 'verified', 'lost' (some site no longer carries the proof),
 *   'unconfirmed' (nothing lost, but some site gave no answer, or the host
 *   reports nothing), 'undone' (the original configuration was restored
 *   since), or null: it failed, and no earlier repair is in force either.
 * domains: [{ domain, state: 'holds'|'unknown'|'lost'|'left', code }].
 * silent: the host's task service does not run, so nobody looked.
 */
export function repairState(agent) {
  const proof = agent.proof
  const left = proof?.refused ?? agent.notRepaired ?? []
  const looked = proof?.domains ?? []
  const domains = [
    ...looked.map(({ domain, answer }) => ({ domain, state: answer })),
    ...left.filter(item => !looked.some(({ domain }) => domain === item.domain)).map(({ domain, code }) => ({ domain, state: 'left', code }))
  ]
  const failed = agent.state === 'failed'
  const has = state => looked.some(({ answer }) => answer === state)
  return {
    then: failed
      ? (unfinished.includes(agent.errorCode) ? 'stuck' : proof && agent.finishedAt && proof.at > agent.finishedAt ? 'resolved' : 'failed')
      : agent.notRepaired?.length ? 'partial' : 'completed',
    now: proof === null
      ? (failed ? null : 'undone')
      : has('lost') ? 'lost' : looked.length && !has('unknown') ? 'verified' : failed && !looked.length ? null : 'unconfirmed',
    domains,
    silent: agent.available === false
  }
}
// The host could not put back what the repair had changed.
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
