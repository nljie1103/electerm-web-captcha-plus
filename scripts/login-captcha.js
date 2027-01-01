// Which CAPTCHAs guard the sign-in, for the host terminal
// (scripts/manager/login_captcha.py). Prints one line of JSON without any
// secret: field names, provider names, times and states only.
//
//   inspect                              what is selected, usable and recorded
//   recover [--remove P]...              nobody can pass P (without --remove:
//                                        any CAPTCHA that needs somebody else);
//                                        ALTCHA takes its place
//   change --enable P                    switch one provider on, or
//   change --disable P... [--minutes N]  off, for good or for a limited time
//   restore                              take the last such change back
//   undo --revision N                    the write that made revision N did not
//                                        work: as before it
//   [--dir SETTINGS_DIR] [--env-file FILE] [--by NAME]
//
// recover, change and restore answer what they would do and write nothing.
// With --revision N --expect P,P they do it, if the settings are still those
// of that answer and the result is still that list (settings/host-captcha.js).
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseArgs, parseEnv } from 'node:util'
import { solveChallenge } from 'altcha-lib'
import { deriveKey } from 'altcha-lib/algorithms/pbkdf2'
import { createAltcha } from '../captcha/altcha.js'
import { generateCharacterCaptcha } from '../captcha/character.js'
import { cloudTypes, configurationState } from '../captcha/configuration.js'
import { rendererSelfTest } from '../captcha/health-probes.js'
import { createTianai } from '../captcha/tianai.js'
import { captchaTypes } from '../captcha/types.js'
import { makeCaptcha } from '../login/legacy-captcha.js'
import { currentEnvironment, environmentBlock } from '../runtime/environment.js'
import { findJava, jar } from '../runtime/java.js'
import { isDue, temporaryMinutes } from '../settings/captcha-change.js'
import { createHostCaptcha, Refused, refuse, selectedTypes } from '../settings/host-captcha.js'
import { inspectSecurityStore, openSecurityStore } from '../settings/store.js'

const text = { type: 'string' }
const list = { type: 'string', multiple: true, default: [] }
const { values, positionals: [action] } = parseArgs({ allowPositionals: true, options: { 'dir': text, 'env-file': text, 'revision': text, 'expect': text, 'remove': list, 'enable': list, 'disable': list, 'minutes': text, 'by': text } })
const file = values['env-file']
const env = { ...(file && existsSync(file) ? parseEnv(readFileSync(file, 'utf8')) : {}), ...process.env }
const dir = values.dir || env.CAPTCHA_SETTINGS_DIR || join(env.DB_PATH || 'data', 'captcha-plus')
const by = /^[A-Za-z0-9._@\\/ -]{1,64}$/.test(values.by || '') ? values.by : 'unknown'
// Of the requests and answers of this file; v0.16.0 had another one, without
// a number.
const protocol = 2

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
const local = type => Object.hasOwn(tests, type)

function tianai(effective) {
  if (env.TIANAI_URL || env.TIANAI_TOKEN) {
    try {
      createTianai(effective)
      return { state: 'ready' }
    } catch { return { state: 'invalid' } }
  }
  if (environmentBlock(currentEnvironment({ env }))) return { state: 'not-supported-here' }
  return { state: existsSync(jar) && findJava() ? 'ready' : 'not-installed' }
}
// { state: 'ready', 'failed' (its own test), 'none', 'incomplete' or 'invalid'
// (credentials), 'not-installed' or 'not-supported-here' (Tianai), missing }
const readiness = effective => async (type) => {
  if (local(type)) return { state: await tests[type]().catch(() => false) ? 'ready' : 'failed' }
  if (type === 'tianai') return tianai(effective)
  const { state, missing } = configurationState(type, effective)
  return { state: state === 'configured' ? 'ready' : state, ...(missing.length ? { missing } : {}) }
}

// Looking creates, repairs and records nothing.
async function inspect() {
  const { revision, value, change } = inspectSecurityStore(dir)
  const effective = { ...env, ...value }
  const ready = readiness(effective)
  const providers = {}
  for (const type of captchaTypes) providers[type] = { ...await ready(type), local: local(type), commercial: cloudTypes.has(type) }
  return { revision, types: selectedTypes(effective), providers, change: change && { ...change, due: isDue(change) }, minutes: temporaryMinutes, now: Date.now() }
}
async function change(store) {
  const host = createHostCaptcha({ store, env, readiness: readiness({ ...env, ...store.read().value }), local, by })
  const revision = Number(values.revision)
  if (action === 'undo') return host.undo(revision)
  const { remove, enable, disable, minutes } = values
  return host.act(action, { remove, enable, disable, minutes }, values.revision === undefined ? null : { revision, expect: values.expect })
}

async function main() {
  if (!['inspect', 'recover', 'change', 'restore', 'undo'].includes(action)) refuse('invalid-request')
  if (!existsSync(join(dir, 'settings.sqlite')) || !existsSync(join(dir, 'settings.key'))) refuse('no-settings')
  let store = null
  try {
    if (action === 'inspect') return await inspect()
    store = openSecurityStore(dir)
  } catch { refuse('settings-unreadable') }
  try {
    return await change(store)
  } finally { store.close() }
}
const answer = await main().then(done => ({ protocol, ...done }), error => error instanceof Refused ? error.answer : { error: 'failed' })
console.log(JSON.stringify(answer))
process.exitCode = answer.error ? 1 : 0
