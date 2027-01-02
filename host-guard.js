// Fail closed when this Electerm Web would not enforce CAPTCHA Plus.
//
// The host loads the extension from its config.js and calls it at sign-in
// through these code paths. If an upstream update removed or renamed one of
// them, the host would start and accept the password alone. The generated
// config.js runs this check first, so such a host refuses to start instead
// of running without CAPTCHA Plus. test/host-compat.test.js runs it against
// every pinned host.
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { browserAuthWithUncountedErrors, hostFiles, loginHook } from './host-compat.js'

const required = [
  [hostFiles.extensions, new RegExp(`export\\s+(?:async\\s+)?function\\s+${loginHook}\\b`), 'extensions.js no longer exports ' + loginHook],
  [hostFiles.server, new RegExp(`\\b${loginHook}\\s*\\(`), 'the server no longer loads login extensions'],
  [hostFiles.server, /\bloginExtension\b/, 'the server no longer passes the login extension to sign-in'],
  [hostFiles.browserAuth, /\bloginExtension\.verify\b/, 'sign-in no longer calls the extension\'s verify'],
  [hostFiles.browserAuth, /\bloginExtension\.beforePassword\b/, 'sign-in no longer calls the extension before the password']
]

export function hostProblems(dir) {
  const root = typeof dir === 'string' ? dir : fileURLToPath(dir)
  const problems = []
  const sources = {}
  for (const [file, pattern, problem] of required) {
    if (!(file in sources)) {
      try {
        sources[file] = readFileSync(join(root, file), 'utf8')
      } catch {
        sources[file] = null
      }
    }
    if (sources[file] === null) problems.push(file + ' is missing')
    else if (!pattern.test(sources[file])) problems.push(problem)
  }
  return [...new Set(problems)]
}

// What the check at the start found out about the host this process runs in;
// null before it, as in a program that only reads the settings.
let uncountedErrors = null
export const hostFacts = () => ({ uncountedErrors })

function readFacts(dir) {
  try {
    const source = readFileSync(join(typeof dir === 'string' ? dir : fileURLToPath(dir), hostFiles.browserAuth))
    uncountedErrors = browserAuthWithUncountedErrors.includes(createHash('sha256').update(source).digest('hex'))
  } catch {
    uncountedErrors = false
  }
}

export function assertCompatibleHost(dir) {
  const problems = hostProblems(dir)
  if (problems.length) {
    throw new Error('Electerm Web CAPTCHA Plus: this Electerm Web would not enforce CAPTCHA Plus (' + problems.join('; ') + '). It does not start without it; upgrade CAPTCHA Plus or keep the previous Electerm Web. See docs/install.md, "Persistence".')
  }
  readFacts(dir)
}
