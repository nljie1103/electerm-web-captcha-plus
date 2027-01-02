// How many Electerm Web processes use one settings directory.
//
// The host keeps sessions, terminals and its sign-in backoff in one process, and
// so does this extension with CAPTCHA challenges, receipts and limits. Two
// processes of one site behind a load balancer therefore refuse each other's
// sign-ins and sessions, whatever the balancer does. Only settings, used
// authenticator codes, recovery codes and the audit log are in the directory and
// shared. So:
//   - createInstanceWatch notices another live process on the same directory and
//     says so. Processes with directories of their own look like independent
//     sites and cannot be noticed.
//   - createTurn (PLUS_SINGLE_ACTIVE=1) is the supported way to have a second
//     process ready: only the one whose turn it is listens at all. See
//     docs/install.md, "One site, one process".
import { randomUUID } from 'node:crypto'
import { chmodSync, existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { logFailure } from '../failure-log.js'
import { statusFileName } from '../limits/status-file.js'

export const turnFileName = 'active-process.sqlite'
export const leaseMs = 15_000
const renewMs = 5_000
const waitMs = 1_000

/**
 * Every live process rewrites the status file. look(), called before this one
 * does, finds another's name in it when that one wrote after this one; a first
 * sight may be a process that is just being replaced.
 */
export function createInstanceWatch(dir, { id = randomUUID(), now = Date.now } = {}) {
  let wrote = false
  let sightings = []
  return {
    id,
    look() {
      let found = null
      try {
        found = JSON.parse(readFileSync(join(dir, statusFileName), 'utf8'))
      } catch { /* none yet, or an unreadable one: nothing is claimed */ }
      sightings = sightings.filter(at => at > now() - 180_000)
      if (wrote && typeof found?.instance === 'string' && found.instance !== id) sightings.push(now())
      wrote = true
      return sightings.length >= 2
    }
  }
}

/**
 * One turn for all processes on a directory, kept in a small SQLite file of its
 * own. Its locking and one common clock make this right for processes on one
 * machine, containers with a common volume included; not for a directory on a
 * network file system. address: where this process will listen; the check after
 * a service start asks isWaiting() about it.
 */
export function createTurn(dir, { id = randomUUID(), address = '', now = Date.now, lost = () => {}, pause = ms => new Promise(resolve => setTimeout(resolve, ms)), timers = { setInterval, clearInterval } } = {}) {
  const path = join(dir, turnFileName)
  let until = 0
  let timer = null
  let over = false
  let noted = -Infinity
  // True when the turn is this process's until now() + leaseMs.
  function take() {
    const at = now()
    try {
      writeFileSync(path, '', { flag: 'wx', mode: 0o600 })
    } catch (e) {
      if (e.code !== 'EEXIST') throw e
    }
    chmodSync(path, 0o600)
    const db = new DatabaseSync(path)
    try {
      db.exec('PRAGMA busy_timeout=2000; BEGIN IMMEDIATE; CREATE TABLE IF NOT EXISTS turn (id INTEGER PRIMARY KEY CHECK(id=1), holder TEXT NOT NULL, until INTEGER NOT NULL)')
      try {
        const row = db.prepare('SELECT holder, until FROM turn WHERE id=1').get()
        // A time further ahead than any turn lasts is from a clock that was set back.
        const taken = row && row.holder !== id && row.until > at && row.until <= at + leaseMs
        if (!taken) db.prepare('INSERT INTO turn(id,holder,until) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET holder=excluded.holder, until=excluded.until').run(id, at + leaseMs)
        if (address && !until && (!taken || at - noted >= renewMs)) {
          db.exec('CREATE TABLE IF NOT EXISTS waiting (address TEXT PRIMARY KEY, until INTEGER NOT NULL)')
          if (taken) db.prepare('INSERT INTO waiting(address,until) VALUES(?,?) ON CONFLICT(address) DO UPDATE SET until=excluded.until').run(address, at + leaseMs)
          else db.prepare('DELETE FROM waiting WHERE address=? OR until<?').run(address, at)
          noted = at
        }
        db.exec('COMMIT')
        if (taken) return false
        until = at + leaseMs
        return true
      } catch (e) {
        db.exec('ROLLBACK')
        throw e
      }
    } finally { db.close() }
  }
  const held = () => !over && now() < until
  function renew() {
    if (over) return
    let mine
    try {
      mine = take()
    } catch (e) {
      // The directory cannot be used: the turn lasts until its time is up.
      logFailure('runtime', 'turn-not-renewed', e)
      mine = held()
    }
    if (mine) return
    over = true
    timers.clearInterval(timer)
    lost()
  }
  return {
    /** Resolves when it is this process's turn. */
    async wait() {
      for (let told = false; ;) {
        try {
          if (take()) break
          if (!told) console.log('[CAPTCHA Plus] Another process is active for these settings; waiting for its end')
          told = true
        } catch (e) { logFailure('runtime', 'turn-unavailable', e) }
        await pause(waitMs)
      }
      timer = timers.setInterval(renew, renewMs)
      timer.unref?.()
    },
    /** Whether sign-ins may be answered here: not after a turn ran out unnoticed (a paused process). */
    held,
    /** The process ends: the next one need not wait for the time to run out. */
    release() {
      timers.clearInterval(timer)
      if (over || !until) return
      over = true
      const db = new DatabaseSync(path)
      try {
        db.exec('PRAGMA busy_timeout=2000')
        db.prepare('DELETE FROM turn WHERE id=1 AND holder=?').run(id)
      } finally { db.close() }
    }
  }
}

/** What a process that listens there is called in the file. */
export const addressOf = env => (env.HOST || '127.0.0.1') + ':' + (env.PORT || 5577)

/**
 * Whether the process meant for this address waits for its turn just now: CAPTCHA
 * Plus is loaded in it and its port is closed. For scripts/manage-host.js verify.
 */
export function isWaiting(dir, address, now = Date.now()) {
  const path = join(dir, turnFileName)
  if (!existsSync(path)) return false
  const db = new DatabaseSync(path, { readOnly: true })
  try {
    db.exec('PRAGMA busy_timeout=2000')
    if (!db.prepare('SELECT 1 FROM sqlite_master WHERE name=\'waiting\'').get()) return false
    const row = db.prepare('SELECT until FROM waiting WHERE address=?').get(address)
    return !!row && row.until > now && row.until <= now + leaseMs
  } finally { db.close() }
}
