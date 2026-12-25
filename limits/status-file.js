// The protection status file for the host terminal (`electerm-captcha limits`
// and the health check): a snapshot of the engine, the number of temporary
// bans, the state of each CAPTCHA provider and of the Tianai service, written
// atomically, owner-only, in the settings directory. It holds limits, counts,
// times and fixed names, never an address, a session or a secret.
import { chmodSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

export const statusFileName = 'limits-status.json'

export function writeLimitStatus(dir, snapshot, now = Date.now()) {
  if (!dir) return false
  const target = join(dir, statusFileName)
  const temporary = target + '.' + process.pid + '.tmp'
  try {
    writeFileSync(temporary, JSON.stringify({ version: 1, writtenAt: new Date(now).toISOString(), ...snapshot }) + '\n', { mode: 0o600 })
    chmodSync(temporary, 0o600)
    renameSync(temporary, target)
    return true
  } catch {
    // Best effort: the status file never affects sign-in. A failed rename
    // (v0.13.0) no longer leaves a temporary copy behind every 30 seconds.
    try {
      rmSync(temporary, { force: true })
    } catch { /* nothing more to do */ }
    return false
  }
}

// Writes the snapshot now and every `intervalMs`; returns a stop function.
export function startLimitStatus(dir, snapshot, { intervalMs = 30_000, timers = { setInterval, clearInterval } } = {}) {
  writeLimitStatus(dir, snapshot())
  const timer = timers.setInterval(() => writeLimitStatus(dir, snapshot()), intervalMs)
  timer.unref?.()
  return () => timers.clearInterval(timer)
}
