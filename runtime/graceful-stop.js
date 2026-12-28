// Ends the process after SIGTERM. Electerm Web listens for that signal to
// stop its components (src/app/widgets/load-widget.js) and, because it
// listens, Node no longer ends the process by itself; nothing in the host does
// it either. systemd then waits its whole stop limit, 90 seconds by default,
// and Docker ten, before the process is killed, on every restart.
//
// The extension runs in the same process, so it can finish what the host
// leaves open without changing the host. It ends the process once
//   - requests that were being answered have their answer; one that has none
//     after eight seconds is given up;
//   - the host's components have stopped. The host keeps a list of them and
//     empties it when it is through. While one is still stopping the process
//     is left alone, as without this extension: how long that may take is for
//     the administrator's stop limit to say, not for this file;
//   - the extension's own writes and child processes are finished, for which
//     it waits no longer than for a request. What was queued since then is
//     written last, and waited for as well, in what is left of that time.
// Exit code 0 means that nothing of this failed or was given up, 1 that
// something did; the last line says what. A failure stays one, whatever
// succeeds after it.
//
// What cannot be seen from here: work a page asked for over its WebSocket
// (terminals, file transfers), which has no end of its own. It gets a second,
// and is then cut off as by any stop. A host that keeps no such list gets the
// same second for its components, and the last line says that this is all that
// is known.
import { subscribe } from 'node:diagnostics_channel'
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { logFailure } from '../failure-log.js'

export const unseenWorkMs = 1000
// What the process waits for by itself is given up after this time: below
// Docker's ten seconds.
export const longestWaitMs = 8000

const servers = new Set()
const answering = new Set()
const finishers = new Set()
let stopping = false
let installed = false

function watchRequests() {
  subscribe('http.server.request.start', ({ response, server }) => {
    servers.add(server)
    answering.add(response)
    response.once('close', () => answering.delete(response))
    if (stopping) response.shouldKeepAlive = false
  })
}

/**
 * The host's own list of running components, or null. It is the host's
 * internal module, not an interface it promises, and it has to be the very
 * instance the host uses: one that was loaded here first would always be
 * empty. The host's registers a listener when it is loaded.
 */
export async function hostComponents(dir = process.cwd()) {
  const file = join(dir, 'src/app/widgets/load-widget.js')
  if (!existsSync(file)) return null
  const before = process.listenerCount('SIGTERM')
  try {
    const { listWidgetInstances } = await import(pathToFileURL(file))
    if (typeof listWidgetInstances !== 'function' || process.listenerCount('SIGTERM') !== before) return null
    return () => listWidgetInstances().map(one => String(one.instanceId))
  } catch {
    return null
  }
}

const pause = ms => new Promise(resolve => setTimeout(resolve, ms))

/**
 * Once per process; a further call only adds what it has to finish.
 * @param {() => (void | Promise<void>)} finish the extension's queued writes
 *   or child processes; called when the signal arrives and again at the end,
 *   for what was queued in between. Throws or rejects if something was lost.
 * @param {{ components?: () => Promise<(() => string[]) | null>, exit?: (code: number) => void }} [options]
 */
export function installGracefulStop(finish, { components = hostComponents, exit = code => process.exit(code) } = {}) {
  finishers.add(finish)
  if (installed) return
  installed = true
  let running = null
  watchRequests()
  process.once('SIGTERM', async () => {
    const start = performance.now()
    const left = () => Math.max(0, start + longestWaitMs - performance.now())
    stopping = true
    let failed = false
    // Synchronous work is done when this returns.
    const finishAll = () => Promise.all([...finishers].map(async (one) => {
      try {
        await one()
      } catch (e) {
        failed = true
        logFailure('shutdown', 'cleanup-failed', e)
      }
    }))
    const within = (work, ms) => Promise.race([work.then(() => true), pause(ms).then(() => false)])
    const first = finishAll()
    for (const server of servers) server.close(() => {})
    for (const response of answering) response.shouldKeepAlive = false
    const look = async () => {
      for (const server of servers) server.closeIdleConnections?.()
      await pause(50)
    }
    // null: not known.
    const stillRunning = () => {
      try {
        return running ? running() : null
      } catch {
        return null
      }
    }
    await pause(unseenWorkMs)
    while (answering.size && left()) await look()
    let finished = await within(first, left())
    let waiting = stillRunning()
    for (let told = false; waiting?.length; waiting = stillRunning()) {
      if (!left() && !told) {
        told = true
        console.log('[CAPTCHA Plus] Electerm Web is still stopping: ' + waiting.join(', ') + '. The stop limit of the service manager applies')
      }
      await look()
    }
    // What was queued since. A component may have taken all the time there
    // was: a second is always left for this. After a first pass that did not
    // end there is no point in waiting for another.
    const last = finishAll()
    if (finished) finished = await within(last, Math.max(left(), unseenWorkMs))
    const wrong = [
      answering.size && answering.size + ' unanswered request(s) given up after ' + longestWaitMs / 1000 + ' seconds',
      !finished && 'the writes or child processes of CAPTCHA Plus were not finished in time and given up',
      failed && 'finishing the writes or child processes of CAPTCHA Plus failed, see the log above'
    ].filter(Boolean)
    const known = wrong.length
      ? wrong.join('; ')
      : (waiting ? 'its components, its' : 'its') + ' answers and the writes of CAPTCHA Plus are finished'
    console.log('[CAPTCHA Plus] Electerm Web stopped after SIGTERM: ' + known + (waiting ? '' : '; whether its components are cannot be seen with this version'))
    exit(wrong.length ? 1 : 0)
  })
  // After the listener above, which must not be taken for the host's.
  components().then((list) => {
    running = list
  }, () => {})
}
