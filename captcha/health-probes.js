// What the health monitor checks for a policy: each enabled provider, and the
// fallback renderers when failover is authorized. Each probe is a functional
// check where the provider allows one, never a user's challenge.
import { createAltcha } from './altcha.js'
import { createGeeTest, validateTencentConfig } from './cloud.js'
import { providerFingerprint } from './configuration.js'
import { generateCharacterCaptcha, verifyCharacterCaptcha } from './character.js'
import { generateCharacterCaptchaJs, validatePng } from './character-js.js'
import { createHCaptcha } from './hcaptcha.js'
import { reachability } from './reachability.js'
import { createRecaptcha } from './recaptcha.js'
import { createTurnstile } from './turnstile.js'
import { parseCaptchaTypes } from './types.js'
import { vendorRequest } from './vendor-http.js'
import { makeCaptcha } from '../login/legacy-captcha.js'

// A renderer works if it draws a valid image whose answer verifies, and a
// wrong answer does not.
export async function rendererSelfTest(generate) {
  try {
    const { answer, publicData } = await generate()
    const png = Buffer.from(String(publicData?.image || '').split(',')[1] || '', 'base64')
    const valid = generate === generateCharacterCaptchaJs ? validatePng(png) : png.subarray(0, 8).toString('hex') === '89504e470d0a1a0a' && png.length < 256 * 1024
    const wrong = answer?.[0] === 'A' ? 'C' + answer.slice(1) : 'A' + (answer || '').slice(1)
    return valid && verifyCharacterCaptcha(answer, answer) && !verifyCharacterCaptcha(answer, wrong) ? { result: 'ok' } : { result: 'unavailable', code: 'renderer-invalid' }
  } catch { return { result: 'unavailable', code: 'renderer-failed' } }
}

async function attempt(fn, code) {
  try {
    await fn()
    return { result: 'ok' }
  } catch {
    return { result: 'unavailable', code }
  }
}

// Tencent's own adapter loads its SDK; the check needs neither that nor the keys.
const createTencentCheck = (env, request = vendorRequest) => ({ probe: reachability('tencent', request, validateTencentConfig(env).region) })
const factories = { turnstile: createTurnstile, hcaptcha: createHCaptcha, recaptcha: createRecaptcha, tencent: createTencentCheck, geetest: createGeeTest }
const cache = new WeakMap()
// Commercial adapters per settings object; a configuration error is itself
// the probe result, never an outage.
function commercial(env, provider, request) {
  let byEnv = cache.get(env)
  if (!byEnv) cache.set(env, byEnv = new Map())
  if (!byEnv.has(provider)) {
    try {
      byEnv.set(provider, factories[provider](env, request))
    } catch { byEnv.set(provider, null) }
  }
  const adapter = byEnv.get(provider)
  return adapter ? opts => adapter.probe(opts) : async () => ({ result: 'config', code: 'invalid-configuration' })
}

/**
 * env: the active settings. tianai: the managed runtime (probe, restart) or
 * the external adapter (probe); renderers: { native, js } and request (the
 * vendors' HTTP client) for tests.
 */
export function healthProviders(env, { tianai, failover = false, renderers = { native: generateCharacterCaptcha, js: generateCharacterCaptchaJs }, slider = () => makeCaptcha('slider'), altcha, request } = {}) {
  let types = []
  try {
    types = parseCaptchaTypes(env.CAPTCHA_TYPE)
  } catch { /* an invalid policy is reported by the engine, not monitored */ }
  const list = []
  for (const type of types) {
    if (type === 'tianai' && !tianai) {
      list.push({ id: 'tianai' })
    } else if (type === 'tianai') {
      list.push({ id: 'tianai', probe: opts => tianai.probe(opts), ...(tianai.restart ? { recover: () => tianai.restart() } : {}) })
    } else if (type === 'image') {
      list.push({ id: 'image', probe: () => rendererSelfTest(renderers.native) })
    } else if (type === 'slider') {
      list.push({ id: 'slider', probe: () => attempt(slider, 'renderer-failed') })
    } else if (type === 'altcha') {
      list.push({ id: 'altcha', probe: () => attempt(() => (altcha || createAltcha()).generate(), 'generate-failed') })
    } else {
      // An assessment of reCAPTCHA Enterprise may be billed (captcha/health.js,
      // probeBudget). Tencent and GeeTest: reachability only.
      list.push({ id: type, commercial: true, ...(type === 'recaptcha' && { chargeable: true }), probe: commercial(env, type, request), settings: providerFingerprint(env, type) })
    }
  }
  if (failover) {
    if (!types.includes('image')) list.push({ id: 'renderer:native', probe: () => rendererSelfTest(renderers.native) })
    list.push({ id: 'renderer:js', probe: () => rendererSelfTest(renderers.js) })
  }
  return list
}
