// Which CAPTCHA guards the sign-in, for the host terminal
// (scripts/manager/login_captcha.py): when nobody can pass the configured one
// any more, the console that would change it cannot be reached either. Prints
// one line of JSON without any secret.
//
//   node scripts/login-captcha.js inspect
//   node scripts/login-captcha.js switch --revision N --types altcha[,image]
//   node scripts/login-captcha.js undo --revision N+1
//   [--dir SETTINGS_DIR] [--env-file FILE]
//
// switch changes this one setting, to CAPTCHAs this server makes and checks
// itself, and only if the settings are still those that were looked at. It
// cannot turn the CAPTCHA off. undo returns to the settings before it.
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseArgs, parseEnv } from 'node:util'
import { solveChallenge } from 'altcha-lib'
import { deriveKey } from 'altcha-lib/algorithms/pbkdf2'
import { createAltcha } from '../captcha/altcha.js'
import { generateCharacterCaptcha } from '../captcha/character.js'
import { rendererSelfTest } from '../captcha/health-probes.js'
import { parseCaptchaTypes } from '../captcha/types.js'
import { makeCaptcha } from '../login/legacy-captcha.js'
import { openSecurityStore } from '../settings/store.js'

const { values, positionals: [action] } = parseArgs({ allowPositionals: true, options: { 'dir': { type: 'string' }, 'env-file': { type: 'string' }, 'revision': { type: 'string' }, 'types': { type: 'string' } } })
const file = values['env-file']
const env = { ...(file && existsSync(file) ? parseEnv(readFileSync(file, 'utf8')) : {}), ...process.env }
const dir = values.dir || env.CAPTCHA_SETTINGS_DIR || join(env.DB_PATH || 'data', 'captcha-plus')

// Each does what it has to do at sign-in: a right answer passes, a wrong one not.
const tests = {
  async altcha() {
    const altcha = createAltcha()
    const challenge = await altcha.generate()
    const solution = await solveChallenge({ challenge, deriveKey })
    const proof = solution => ({ payload: Buffer.from(JSON.stringify({ challenge, solution })).toString('base64') })
    return await altcha.verify(challenge, proof(solution)) && !await altcha.verify(challenge, proof({ ...solution, derivedKey: '0'.repeat(64) }))
  },
  image: async () => (await rendererSelfTest(generateCharacterCaptcha)).result === 'ok',
  slider: async () => {
    const { answer, publicData } = await makeCaptcha('slider')
    return Number.isInteger(answer) && !!publicData
  }
}

function fail(error) {
  console.log(JSON.stringify({ error }))
  process.exit(1)
}

if (!existsSync(join(dir, 'settings.sqlite')) || !existsSync(join(dir, 'settings.key'))) fail('no-settings')
let store
try {
  store = openSecurityStore(dir)
} catch { fail('settings-unreadable') }
const { revision, value } = store.read()
function revisionIs() {
  if (Number(values.revision) !== revision) fail('settings-changed')
}

if (action === 'inspect') {
  const works = {}
  for (const [name, test] of Object.entries(tests)) works[name] = await test().catch(() => false)
  let types = null
  try {
    types = parseCaptchaTypes(value.CAPTCHA_TYPE ?? env.CAPTCHA_TYPE)
  } catch { /* An invalid policy: nobody can sign in with it. */ }
  console.log(JSON.stringify({ revision, types, works }))
} else if (action === 'switch') {
  revisionIs()
  const types = String(values.types || '').split(',')
  if (!types.length || new Set(types).size !== types.length || !types.every(type => Object.hasOwn(tests, type))) fail('invalid-types')
  for (const type of types) if (!await tests[type]().catch(() => false)) fail('self-test-failed')
  const saved = store.save(revision, { CAPTCHA_TYPE: types.join(',') })
  store.recordAudit('captcha-host-recovery', saved)
  console.log(JSON.stringify({ revision: saved, types }))
} else if (action === 'undo') {
  revisionIs()
  console.log(JSON.stringify({ revision: store.restore(revision) }))
} else fail('invalid-request')
store.close()
