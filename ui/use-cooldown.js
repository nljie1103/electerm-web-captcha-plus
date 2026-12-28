// A wait the server asked for (Retry-After). The end of the wait is always a
// change of this state, so it is always drawn, however late the browser gets
// to it: comparing a stored time with the clock while drawing left the form
// without its retry link when the browser was busy for longer than the wait.
import { useEffect, useRef, useState } from './host.js'

const over = Object.freeze({ until: 0, seconds: 0 })
export const longestWait = 86400

// The state after `now`: the same object while nothing on show changes.
export function cooldownAt(wait, now = Date.now()) {
  if (!wait.until) return over
  const seconds = Math.ceil((wait.until - now) / 1000)
  if (seconds <= 0) return over
  return seconds === wait.seconds ? wait : { until: wait.until, seconds }
}
export function startCooldown(seconds, now = Date.now()) {
  const wait = Math.max(1, Math.min(longestWait, Math.ceil(seconds) || 1))
  return { until: now + wait * 1000, seconds: wait }
}

// { seconds, active(), start(seconds) }. active() asks the clock and always
// knows the latest wait, also in a timer or answer of an earlier drawing.
export default function useCooldown() {
  const [wait, setWait] = useState(over)
  const latest = useRef(over)
  useEffect(() => {
    if (!wait.until) return undefined
    const tick = () => setWait(current => cooldownAt(current))
    tick()
    const timer = setInterval(tick, 250)
    // Timers slow down or stop in a tab in the background.
    document.addEventListener('visibilitychange', tick)
    window.addEventListener('pageshow', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
      window.removeEventListener('pageshow', tick)
    }
  }, [wait.until])
  return {
    seconds: wait.seconds,
    active: () => cooldownAt(latest.current).seconds > 0,
    start: (seconds) => {
      latest.current = startCooldown(seconds)
      setWait(latest.current)
    }
  }
}

// Whether the page is looked at, as state.
export function useVisible() {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden')
  useEffect(() => {
    const update = () => setVisible(document.visibilityState !== 'hidden')
    update()
    document.addEventListener('visibilitychange', update)
    return () => document.removeEventListener('visibilitychange', update)
  }, [])
  return visible
}
