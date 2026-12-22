// CAPTCHA challenges: issuance with per-client and global limits, per-part
// verification against the provider, and the one-time receipt consumed by
// beforePassword. All state is in process memory.
import { createHash, randomInt } from 'node:crypto'
import { createAltcha } from '../captcha/altcha.js'
import { generateCharacterCaptcha, verifyCharacterCaptcha } from '../captcha/character.js'
import { generateCharacterCaptchaJs } from '../captcha/character-js.js'
import { ProviderUnavailable } from '../captcha/errors.js'
import { createGeeTest, createTencent, validateTencentConfig } from '../captcha/cloud.js'
import { createHCaptcha } from '../captcha/hcaptcha.js'
import { createRecaptcha } from '../captcha/recaptcha.js'
import { parseTianaiMode, parseTianaiTypes } from '../captcha/tianai-policy.js'
import { createTianai } from '../captcha/tianai.js'
import { createTurnstile } from '../captcha/turnstile.js'
import { parseCaptchaTypes } from '../captcha/types.js'
import { makeCaptcha } from './legacy-captcha.js'
import { logFailure } from '../failure-log.js'
import { bound, clean, equal, maxEntries, minute, token } from './shared.js'

// Rate limits use the verified visitor address when the host supplies one.
// Challenge binding (bound above) deliberately stays on the TCP peer.
const peerKey = req => req.socket.remoteAddress
const deferredInBrowser = new Set(['tianai', 'slider'])
const issuanceLimit = Object.freeze({ perClient: 8, renderedPerMinute: 60, concurrent: 4 })

// The configured CAPTCHA types. Parsing comes first so configuration errors
// are reported in the same order as before the engine was split.
export function parseCaptchaPolicy(env) {
  const types = parseCaptchaTypes(env.CAPTCHA_TYPE)
  const tianaiTypes = parseTianaiTypes(env.TIANAI_TYPE || 'SLIDER')
  const tianaiMode = parseTianaiMode(env.TIANAI_MODE)
  const tianaiAll = types.includes('tianai') && tianaiMode === 'all' && tianaiTypes.length > 1
  const type = types.length > 1 || tianaiAll ? 'multiple' : types[0] || 'none'
  return { types, tianaiTypes, tianaiMode, tianaiAll, type }
}

export function createCaptchaChallenges(env, { types, tianaiTypes, tianaiAll, type }, { captchaFactory, characterFactory = captchaFactory ? () => captchaFactory('image') : generateCharacterCaptcha, altchaProvider, cloudProvider, cloudProviders = {}, tianaiProvider, securityState = {}, clientKey = peerKey, health = null, fallbackRenderers = { native: generateCharacterCaptcha, js: generateCharacterCaptchaJs } } = {}) {
  const cloudTypes = new Set(['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])
  const idleCloud = types.length > 0 && types.every(p => cloudTypes.has(p))
  const idleLifetime = 30 * minute
  const altcha = types.includes('altcha') ? (altchaProvider || createAltcha()) : null
  const tianai = types.includes('tianai') ? (tianaiProvider || createTianai(env)) : null
  const adapters = new Map()
  for (const provider of types.filter(p => cloudTypes.has(p))) {
    const supplied = cloudProviders[provider] || (types.length === 1 ? cloudProvider : null)
    if (supplied) adapters.set(provider, supplied)
    else if (provider === 'geetest') adapters.set(provider, createGeeTest(env))
    else if (provider === 'turnstile') adapters.set(provider, createTurnstile(env))
    else if (provider === 'hcaptcha') adapters.set(provider, createHCaptcha(env))
    else if (provider === 'recaptcha') adapters.set(provider, createRecaptcha(env))
    else validateTencentConfig(env)
  }
  async function getCloud(provider) {
    if (!adapters.has(provider) && provider === 'tencent') adapters.set(provider, await createTencent(env))
    return adapters.get(provider)
  }
  const usedProofs = securityState.usedProofs ??= new Map()
  let cloudVerifications = 0
  const captchas = new Map()
  const requests = securityState.requests ??= new Map()
  let rendering = 0
  const issuing = new Set()
  const generationBudget = securityState.generationBudget ??= []
  // Authorized failover replaces one requirement's challenge with an
  // independent character challenge (its own answer, ID and deadline). The
  // decision comes only from the health monitor's confirmed state, never
  // from anything in the request or from earlier verification results.
  const failover = provider => health?.failoverActive(provider) === true
  async function fallbackPart({ provider, key }, partId) {
    const choice = health.fallbackRenderer()
    const order = choice === 'native' ? ['native', 'js'] : choice === 'js' ? ['js'] : []
    for (const name of order) {
      if (name === 'js' && health.state('renderer:js') !== 'HEALTHY') continue
      try {
        const { answer, publicData } = await fallbackRenderers[name]()
        health.noteFallback?.(provider, name)
        return { answer, part: { type: 'image', image: publicData.image, id: partId, answerKey: key, fallback: true, original: provider } }
      } catch (e) {
        logFailure('login', 'captcha-fallback-renderer', e)
        health.signal(name === 'js' ? 'renderer:js' : types.includes('image') ? 'image' : 'renderer:native')
      }
    }
    health.noteFallback?.(provider, null)
    throw new Error('No fallback CAPTCHA renderer available')
  }
  async function generatePart(requirement, id, partId, useFallback = false) {
    if (useFallback) return fallbackPart(requirement, partId)
    const { provider, key, subtype } = requirement
    const generated = provider === 'tianai'
      ? await tianai.generate(subtype).catch((e) => {
          health?.signal('tianai')
          throw e
        })
      : null
    const { answer, publicData } = generated
      ? { answer: generated.id, publicData: { type: provider, challenge: generated.data } }
      : cloudTypes.has(provider)
        ? { answer: null, publicData: { type: provider, ...(await getCloud(provider)).publicConfig } }
        : provider === 'slider'
          ? await (captchaFactory || makeCaptcha)('slider')
          : provider === 'image'
            ? await Promise.resolve().then(characterFactory).catch((e) => {
                health?.signal('image')
                throw e
              })
            : await (async () => {
                const challenge = await altcha.generate()
                return { answer: challenge, publicData: { type: provider, challenge } }
              })()
    return { answer, part: { ...publicData, id: partId, ...(key !== provider ? { answerKey: key } : {}), ...(provider === 'turnstile' ? { cdata: id } : {}) } }
  }

  // Independent browser combinations keep local challenge freshness separate
  // from previously verified parts and from the bounded batch lifetime.
  function expireParts(entry, now) {
    if (!entry.independent || entry.receipt) return
    for (const [key, expires] of entry.deadlines) {
      if (expires > now) continue
      entry.deadlines.delete(key)
      entry.verified?.delete(key)
      entry.failed.add(key)
      delete entry.answers[key]
    }
  }
  function partState(entry, now) {
    if (!entry.independent) return {}
    return {
      independent: true,
      verifiedParts: [...(entry.verified || [])],
      failedParts: [...entry.failed],
      partExpiresInMs: Object.fromEntries([...entry.deadlines].map(([key, expires]) => [key, Math.max(0, expires - now)]))
    }
  }

  // Issuance admission. Each client may start a bounded number of challenges
  // a minute; a global budget protects local rendering (image, ALTCHA,
  // Tianai, slider). Commercial widgets only return public configuration.
  function issuanceAllowed(client, rendered, now) {
    clean(requests, now)
    while (generationBudget.length && generationBudget[0] <= now - minute) generationBudget.shift()
    const recent = requests.get(client)
    return !(rendered && generationBudget.length >= issuanceLimit.renderedPerMinute)
      && (recent?.count || 0) < issuanceLimit.perClient
      && (recent || requests.size < maxEntries)
      && rendering < issuanceLimit.concurrent
  }
  function recordIssuance(client, rendered, now) {
    const recent = requests.get(client)
    requests.set(client, { count: (recent?.count || 0) + 1, expires: recent?.expires || now + minute })
    if (rendered) generationBudget.push(now)
  }

  async function retryPart(req, res, browserKey, now) {
    const { captchaId, retryPart: key } = req.body
    const entry = captchas.get(captchaId)
    if (!browserKey || !bound(entry, req, now) || entry.browserKey !== browserKey) return res.sendStatus(410)
    expireParts(entry, now)
    if (!entry.independent || entry.receipt || entry.verified?.has(key)) return res.sendStatus(409)
    const requirement = entry.requirements.find(p => p.key === key)
    if (!requirement || entry.verifying || entry.retrying) return res.sendStatus(409)
    // A widget can fail before delivering a proof. Only unverified parts may
    // be replaced, and every replacement is admitted like a new challenge.
    const client = clientKey(req)
    const useFallback = failover(requirement.provider)
    const cloud = cloudTypes.has(requirement.provider) && !useFallback
    const rendered = !cloud
    if (!issuanceAllowed(client, rendered, now)) return res.set('Retry-After', '60').sendStatus(429)
    recordIssuance(client, rendered, now)
    entry.retrying = true
    rendering++
    try {
      const partId = token()
      const { part, answer } = await generatePart(requirement, partId, partId, useFallback)
      if (captchas.get(captchaId) !== entry || !bound(entry, req, Date.now())) return res.sendStatus(410)
      if (cloud) part.waiting = true
      if (cloud) entry.deadlines.delete(key)
      else entry.deadlines.set(key, Math.min(entry.expires, Date.now() + 2 * minute))
      if (useFallback) entry.effective[key] = 'image'
      else delete entry.effective[key]
      entry.answers[key] = answer
      const index = entry.requirements.indexOf(requirement)
      entry.publicData.challenges[index] = part
      entry.failed.delete(key)
      res.json({ part, expiresInMs: entry.expires - Date.now(), ...partState(entry, Date.now()), ...(useFallback ? { fallback: true } : {}) })
    } catch (e) {
      logFailure('login', 'captcha-unavailable', e)
      res.sendStatus(503)
    } finally {
      entry.retrying = false
      rendering--
    }
  }

  async function challenge(req, res, browserKey) {
    const now = Date.now()
    if (type === 'none') return res.json({ type })
    if (req.body?.retryPart !== undefined) {
      if (typeof req.body.retryPart !== 'string' || typeof req.body.captchaId !== 'string') return res.sendStatus(400)
      return retryPart(req, res, browserKey, now)
    }
    clean(captchas, now)
    // A new page may reuse an unverified challenge to avoid generation
    // abuse, but must never restore completed proofs or a login receipt.
    // Per-part retries take the separate branch above.
    if (browserKey) {
      for (const [oldId, entry] of captchas) {
        if (entry.browserKey !== browserKey || !bound(entry, req, now)) continue
        if (req.body?.refresh === true || entry.receipt || entry.verified?.size || entry.verifying) {
          captchas.delete(oldId)
          continue
        }
        expireParts(entry, now)
        return res.json({
          ...entry.publicData,
          expiresInMs: entry.expires - now,
          waiting: entry.idle === true,
          verifiedParts: [...(entry.verified || [])],
          failedParts: [...(entry.failed || [])],
          ...partState(entry, now)
        })
      }
      if (issuing.has(browserKey)) return res.set('Retry-After', '1').sendStatus(429)
    }
    const requirements = types.flatMap(provider => provider !== 'tianai'
      ? [{ provider, key: provider }]
      : tianaiAll
        ? tianaiTypes.map(subtype => ({ provider, key: 'tianai:' + subtype, subtype }))
        : [{ provider, key: provider, subtype: tianaiTypes[randomInt(tianaiTypes.length)] }])
    // Every requirement stays; one whose provider is confirmed down (and
    // failover authorized) is served by its own fallback challenge.
    const fallback = new Set(requirements.filter(r => failover(r.provider)).map(r => r.key))
    // Browsers receive deferred Tianai/slider descriptors and render them on
    // demand through retryPart; only eager local parts count as rendering.
    const deferred = r => browserKey && deferredInBrowser.has(r.provider) && !fallback.has(r.key)
    const rendered = requirements.some(r => fallback.has(r.key) || (!cloudTypes.has(r.provider) && !deferred(r)))
    const client = clientKey(req)
    const allowed = issuanceAllowed(client, rendered, now)
    if (allowed && captchas.size + rendering >= maxEntries) {
      for (const [oldId, entry] of captchas) {
        if ((entry.idle || (entry.independent && !entry.verified?.size && !entry.receipt)) && !entry.verifying && !entry.retrying) {
          captchas.delete(oldId)
          break
        }
      }
    }
    if (!allowed || captchas.size + rendering >= maxEntries) return res.set('Retry-After', '60').sendStatus(429)
    recordIssuance(client, rendered, now)
    if (browserKey) issuing.add(browserKey)
    const id = token()
    const ip = req.socket.remoteAddress
    rendering++
    try {
      const parts = []
      const generatedAt = new Map()
      const answers = Object.create(null)
      // The browser gets a lightweight Tianai waiting descriptor. The
      // authenticated settings test and legacy API keep eager generation.
      const independent = !!browserKey && (requirements.length > 1 || (types.includes('tianai') || types.includes('slider')))
      for (const requirement of requirements) {
        if (deferred(requirement)) {
          parts.push({ type: requirement.provider, id: token(), deferred: true, ...(requirement.key !== 'tianai' ? { answerKey: requirement.key, subtype: requirement.subtype } : {}), ...(requirement.provider === 'tianai' && tianai?.sleeping?.() ? { waking: true } : {}) })
          continue
        }
        const { part, answer } = await generatePart(requirement, id, requirements.length === 1 ? id : id + '-' + requirement.key, fallback.has(requirement.key))
        generatedAt.set(requirement.key, Date.now())
        answers[requirement.key] = answer
        parts.push(part)
      }
      const idle = !!browserKey && idleCloud && !independent && fallback.size === 0
      const lifetime = independent || idle ? idleLifetime : 2 * minute
      const created = Date.now()
      const deadlines = new Map()
      for (const [index, requirement] of requirements.entries()) {
        const cloud = cloudTypes.has(requirement.provider) && !fallback.has(requirement.key)
        if (independent && !parts[index].deferred && !cloud) deadlines.set(requirement.key, generatedAt.get(requirement.key) + 2 * minute)
        if ((independent || idle) && cloud) parts[index].waiting = true
      }
      const single = requirements.length === 1 && !independent
      const publicData = single ? parts[0] : { type: 'multiple', id, challenges: parts, ...(fallback.size ? { fallback: true } : {}) }
      const effective = Object.fromEntries([...fallback].map(key => [key, 'image']))
      const entry = { answers, requirements, effective, ip, origin: req.headers.origin, browserKey, publicData, idle, independent, deadlines, failed: new Set(), expires: created + lifetime }
      captchas.set(id, entry)
      res.json(browserKey ? { ...publicData, expiresInMs: lifetime, verifiedParts: [], ...(idle ? { waiting: true } : {}), ...partState(entry, created) } : publicData)
    } catch (e) {
      logFailure('login', 'captcha-unavailable', e)
      res.sendStatus(503)
    } finally {
      rendering--
      if (browserKey) issuing.delete(browserKey)
    }
  }
  // true, false (answered: not verified) or 'unavailable' (the provider could
  // not answer). Only the server's record says which provider serves a part.
  async function verifyPart(entry, part, proof, req, id, now, diagnose) {
    const { key } = part
    const provider = entry.effective?.[key] || part.provider
    if (provider === 'image') return verifyCharacterCaptcha(entry.answers[key], proof)
    if (provider === 'slider') return Number.isInteger(proof) && proof >= 0 && Number.isInteger(entry.answers[key]) && Math.abs(proof - entry.answers[key]) <= 4
    if (cloudVerifications >= 4) return false
    if (cloudTypes.has(provider)) {
      const ticket = provider === 'tencent' ? proof?.ticket : provider === 'geetest' ? proof?.lot_number : proof?.token
      if (typeof ticket !== 'string' || !ticket || ticket.length > 4096) return false
      clean(usedProofs, now)
      const hash = createHash('sha256').update(provider + ':' + ticket).digest('hex')
      if (usedProofs.has(hash) || usedProofs.size >= 8192) return false
      usedProofs.set(hash, { expires: now + 10 * minute })
    }
    cloudVerifications++
    try {
      const passed = provider === 'altcha'
        ? await altcha.verify(entry.answers[key], proof)
        : provider === 'tianai'
          ? await tianai.verify(entry.answers[key], proof)
          // The verified client address when the trusted IP source has one;
          // otherwise the TCP peer (Tencent requires an address).
          : await (await getCloud(provider)).verify(proof, clientKey(req), id, diagnose)
      return passed === true
    } catch (e) {
      logFailure('login', 'captcha-verification-error', e)
      if (e instanceof ProviderUnavailable) {
        health?.signal(provider)
        return 'unavailable'
      }
      return false
    } finally {
      cloudVerifications--
    }
  }

  // Verify completed widgets immediately. Independent combinations have
  // per-part deadlines; single-provider and legacy batches keep their existing
  // lifetime. Provider-side proof freshness is always checked.
  async function verifyCaptchaPart(req, now, browserKey) {
    const { captchaId: id, part: key, proof } = req.body || {}
    if (typeof id !== 'string' || typeof key !== 'string') return { status: 400 }
    const entry = captchas.get(id)
    if (!bound(entry, req, now)) {
      if (((type === 'multiple' || types.includes('tianai')) && typeof req.body?.partId === 'string' && !entry) || (entry?.independent && entry.expires <= now && entry.ip === req.socket.remoteAddress && entry.origin === req.headers.origin)) return { status: 410 }
      if (idleCloud && req.body?.waiting === true && /^[a-f0-9]{64}$/.test(id)
        && (!entry || (entry.idle && entry.expires <= now && entry.ip === req.socket.remoteAddress && entry.origin === req.headers.origin))) {
        return { status: 410 }
      }
      return { status: 401 }
    }
    if (entry.browserKey && entry.browserKey !== browserKey) return { status: 401 }
    expireParts(entry, now)
    const part = entry.requirements.find(item => item.key === key)
    if (!part || entry.receipt || entry.verified?.has(key)) return { status: 409 }
    if (entry.verifying || entry.retrying) return { status: 409 }
    if (entry.failed.has(key)) return { status: entry.independent ? 422 : 409 }
    const widget = entry.independent ? entry.publicData.challenges[entry.requirements.indexOf(part)] : null
    if (widget && (widget.deferred || req.body?.partId !== widget.id)) return { status: 409 }
    if (entry.idle) {
      entry.idle = false
      entry.expires = now + 2 * minute
    }
    entry.verified ??= new Set()
    entry.verifying = true
    let diagnostic
    const passed = await verifyPart(entry, part, proof, req, widget?.cdata || id, now, (code) => {
      if (part.provider === 'turnstile' && ['turnstile-rejected', 'turnstile-config', 'turnstile-expired', 'turnstile-service-unavailable'].includes(code)) diagnostic = code
      if (part.provider === 'recaptcha' && /^recaptcha-(token-invalid|hostname-mismatch|action-mismatch|risk-score-rejected|configuration|rate-limited|service-unavailable)$/.test(code))diagnostic = code
    })
    entry.verifying = false
    if (captchas.get(id) !== entry || !bound(entry, req, Date.now())) {
      captchas.delete(id)
      return { status: entry.independent ? 410 : 401 }
    }
    const finished = Date.now()
    expireParts(entry, finished)
    if (passed !== true || entry.failed.has(key)) {
      const served = entry.effective?.[key] || part.provider
      const detail = passed === 'unavailable' ? { error: 'captcha-unavailable' } : served === 'turnstile' ? { error: diagnostic || 'turnstile-rejected' } : served === 'recaptcha' ? { error: diagnostic || 'recaptcha-token-invalid' } : {}
      if (entry.independent) {
        entry.failed.add(key)
        entry.deadlines.delete(key)
        delete entry.answers[key]
        return { status: passed === 'unavailable' ? 503 : 422, ...detail }
      }
      captchas.delete(id)
      return { status: 401, ...detail }
    }
    entry.verified.add(key)
    delete entry.answers[key]
    if (entry.independent) entry.deadlines.set(key, Math.min(entry.expires, finished + 5 * minute))
    if (entry.verified.size === entry.requirements.length) {
      entry.receipt = token()
      if (entry.independent) entry.expires = Math.min(entry.expires, finished + 2 * minute, ...entry.deadlines.values())
    }
    return { status: 200, verified: key, expiresInMs: Math.max(0, entry.expires - finished), ...partState(entry, finished), ...(entry.receipt ? { receipt: entry.receipt } : {}) }
  }

  async function verifyCaptcha(req, now, browserKey) {
    if (type === 'none') return true
    const id = req.body?.captchaId
    const entry = captchas.get(id)
    if (!bound(entry, req, now) || (entry.browserKey && entry.browserKey !== browserKey) || entry.verifying || entry.retrying) return false
    expireParts(entry, now)
    // A staged batch can only be consumed with the secret receipt, not the
    // public challenge ID or a client-reported success flag.
    if (entry.publicData.challenges?.some(p => p.deferred)) return false
    if (entry.verified || entry.failed.size || req.body?.captchaReceipt !== undefined) {
      if (!entry.receipt || !equal(entry.receipt, req.body?.captchaReceipt)) return false
      captchas.delete(id)
      return true
    }
    // Existing API clients and the isolated management test still submit a
    // complete proof in one request. They undergo the same provider checks.
    captchas.delete(id)
    if (entry.idle) entry.expires = now + 2 * minute
    const value = req.body?.captchaAnswer
    const required = entry.requirements
    if (required.length > 1 && (!value || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).length !== required.length || !required.every(p => Object.hasOwn(value, p.key)))) return false
    for (const part of [...required.filter(p => p.provider === 'image'), ...required.filter(p => p.provider === 'altcha'), ...required.filter(p => p.provider !== 'image' && p.provider !== 'altcha')]) {
      if (await verifyPart(entry, part, required.length === 1 ? value : value[part.key], req, id, now) !== true) return false
    }
    expireParts(entry, Date.now())
    return entry.expires > Date.now() && !entry.failed.size
  }
  return { challenge, verifyCaptcha, verifyCaptchaPart }
}
