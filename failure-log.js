// Operator log for server failures that the browser only sees as a status
// code. A line names the area, a fixed code and the error's class and system
// code (ENOENT, ECONNREFUSED, EAUTH), never its message: messages can carry
// secrets, paths or provider responses. Repeats of one area and code within a
// minute are counted and reported with the next line instead of flooding the
// host's journal during a burst of failing logins.
const foldMs = 60 * 1000
const namePattern = /^[A-Za-z]{1,40}$/
const codePattern = /^[A-Za-z0-9_-]{1,40}$/

function part(error) {
  if (!error || typeof error !== 'object') return ''
  const name = typeof error.name === 'string' && namePattern.test(error.name) ? error.name : 'Error'
  const code = typeof error.code === 'string' && codePattern.test(error.code) ? ' ' + error.code : ''
  return name + code
}

export function describeFailure(error) {
  const own = part(error)
  const cause = error && typeof error === 'object' ? part(error.cause) : ''
  return cause ? `${own} (cause: ${cause})` : own
}

export function createFailureLog({ now = Date.now, write = console.error } = {}) {
  const seen = new Map()
  return function logFailure(area, code, error) {
    const key = `${area} ${code}`
    const time = now()
    const last = seen.get(key)
    if (last && time - last.at < foldMs) {
      last.repeats++
      return false
    }
    seen.set(key, { at: time, repeats: 0 })
    const cause = describeFailure(error)
    const repeats = last?.repeats ? ` (${last.repeats} more since the previous line)` : ''
    write(`[CAPTCHA Plus] ${key}${cause ? ': ' + cause : ''}${repeats}`)
    return true
  }
}

export const logFailure = createFailureLog()
