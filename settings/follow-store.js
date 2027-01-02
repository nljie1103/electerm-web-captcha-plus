// Settings saved by anything but this process, such as the host terminal or
// another process on the same directory: they are put in force before the next
// sign-in and within seconds, not only with the next restart. A policy that was
// made stricter elsewhere must not stay weaker here.
import { statSync } from 'node:fs'
import { join } from 'node:path'
import { logFailure } from '../failure-log.js'

/**
 * revision(): the one in force. read(): { revision } and what apply() needs, from
 * a store it opens and closes. check() costs one stat while nothing is written.
 */
export function followStore({ dir, revision, read, apply }) {
  let seen = null
  const stamp = () => {
    const { mtimeMs, size, ino } = statSync(join(dir, 'settings.sqlite'))
    return [mtimeMs, size, ino].join(' ')
  }
  return {
    check() {
      try {
        const at = stamp()
        if (at === seen) return
        const settings = read()
        if (settings.revision !== revision()) apply(settings)
        // After apply: the next look reads again when it failed.
        seen = at
      } catch (e) {
        // What is saved cannot be used here (nor by a restart): the policy in
        // force stays, and the console says that the two differ.
        logFailure('settings', 'saved-policy-not-in-force', e)
      }
    }
  }
}
