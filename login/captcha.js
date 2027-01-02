// CAPTCHA challenges: issuance and per-part verification, admitted by the
// rate limiting and resource protection engine (limits/engine.js), and the
// one-time receipt consumed by beforePassword. All state is in process memory.
//
// Four lifetimes that must not be confused (docs/architecture.md):
//   a local challenge       two minutes to answer it (challengeMs);
//   a vendor's token        the vendor's own rule; checked once, at once, and
//                           never stored or used again;
//   a verified part         CAPTCHA_VALIDITY_SECONDS from the moment this
//                           server accepted it, the same for every provider;
//   what the browser shows  a copy of the above; this file decides.
// Each part expires alone. The receipt stands for all of them, so it ends
// with the first part that expires and a new one is issued once that part
// has been verified again.
import { createHash, randomInt } from 'node:crypto'
import { createAltcha } from '../captcha/altcha.js'
import { generateCharacterCaptcha, verifyCharacterCaptcha } from '../captcha/character.js'
import { generateCharacterCaptchaJs } from '../captcha/character-js.js'
import { BYPASSED, EXPIRED, MISCONFIGURED, ProviderUnavailable, RATE_LIMITED, UNAVAILABLE } from '../captcha/errors.js'
import { createTencent } from '../captcha/cloud.js'
import { cloudTypes, createCloudAdapter } from '../captcha/configuration.js'
import { HOSTNAME_NOT_AUTHORIZED, hostnameState, originHostname } from '../captcha/hostnames.js'
import { parseTianaiMode, parseTianaiTypes } from '../captcha/tianai-policy.js'
import { createTianai } from '../captcha/tianai.js'
import { parseCaptchaTypes } from '../captcha/types.js'
import { makeCaptcha } from './legacy-captcha.js'
import { logFailure } from '../failure-log.js'
import { bound, clean, equal, maxEntries, minute, token } from './shared.js'
import { validityMs } from './validity.js'
import { createProtection } from '../limits/engine.js'
import { LimitError } from '../limits/gate.js'

// Rate limits use the verified visitor address when the host supplies one.
// Challenge binding (bound above) deliberately stays on the TCP peer.
const peerKey = req => req.socket.remoteAddress
const deferredInBrowser = new Set(['tianai', 'slider'])
// How long a visitor has to answer a challenge generated here.
const challengeMs = 2 * minute
// Accepted vendor tokens are remembered (as a hash) for longer than any vendor
// honours one and than any verification counts (settings/schema.js, validity).
const usedProofMs = 20 * minute
const maxUsedProofs = 16384
// The engine's local resource for a provider whose challenge is rendered here.
const localResource = { image: 'native', altcha: 'altcha', tianai: 'tianai', slider: 'slider' }
// A refusal by the engine as the HTTP answer: 429 or 503 with Retry-After.
// It is never a provider failure and never marks a part failed.
const refused = (res, limited) => res.set('Retry-After', String(limited.retryAfter)).status(limited.status).json({ error: limited.error })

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

export function createCaptchaChallenges(env, { types, tianaiTypes, tianaiAll, type }, { captchaFactory, characterFactory = captchaFactory ? () => captchaFactory('image') : generateCharacterCaptcha, altchaProvider, cloudProvider, cloudProviders = {}, tianaiProvider, securityState = {}, clientKey = peerKey, health = null, protection = null, sessionKey = browserKey => browserKey, vendorRequest, tianaiFrame = () => null, hostnameLog = null, outcomeLog = null, fallbackRenderers = { native: generateCharacterCaptcha, js: generateCharacterCaptchaJs } } = {}) {
  // A page may stay open this long before its challenge as a whole ends.
  const pageLifetime = 30 * minute
  const validFor = validityMs(env)
  const altcha = types.includes('altcha') ? (altchaProvider || createAltcha()) : null
  const tianai = types.includes('tianai') ? (tianaiProvider || createTianai(env)) : null
  const adapters = new Map()
  for (const provider of types.filter(p => cloudTypes.has(p))) {
    const adapter = cloudProviders[provider] || (types.length === 1 ? cloudProvider : null) || createCloudAdapter(provider, env, vendorRequest)
    if (adapter) adapters.set(provider, adapter)
  }
  async function getCloud(provider) {
    if (!adapters.has(provider) && provider === 'tencent') adapters.set(provider, await createTencent(env))
    return adapters.get(provider)
  }
  // Commercial adapters are ready, and connected to their verification API,
  // before the visitor finishes: opening the connection only then would add
  // several round trips to the wait after the last click. At most one idle
  // connection per provider (captcha/vendor-http.js); no token is involved.
  const warmCloud = provider => getCloud(provider).then(adapter => adapter.warm?.()).catch(() => {})
  const usedProofs = securityState.usedProofs ??= new Map()
  // One engine per process: its counters outlive policy changes.
  const limits = protection || (securityState.protection ??= createProtection({ env }))
  const captchas = new Map()
  // Requests generating a challenge now; with stored challenges they are
  // bounded by maxEntries.
  let pending = 0
  // Authorized failover replaces one requirement's challenge with an
  // independent character challenge (its own answer, ID and deadline). The
  // decision comes only from the health monitor's confirmed state, never
  // from earlier verification results. The visitor's hostname can only take
  // it away: there is no fallback on a hostname the administrator did not
  // list for the provider, nor where nothing says which ones are.
  const failover = (provider, origin) => health?.failoverActive(provider) === true && hostnameState(env, provider, origin) === 'expected'
  async function fallbackPart({ provider, key }, partId, render) {
    const choice = health.fallbackRenderer()
    const order = choice === 'native' ? ['native', 'js'] : choice === 'js' ? ['js'] : []
    for (const name of order) {
      if (name === 'js' && health.state('renderer:js') !== 'HEALTHY') continue
      try {
        const { answer, publicData } = await render(name, () => fallbackRenderers[name]())
        health.noteFallback?.(provider, name)
        return { answer, part: { type: 'image', image: publicData.image, id: partId, answerKey: key, fallback: true, original: provider } }
      } catch (e) {
        if (e?.outcome) throw e
        logFailure('login', 'captcha-fallback-renderer', e)
        health.signal(name === 'js' ? 'renderer:js' : types.includes('image') ? 'image' : 'renderer:native')
      }
    }
    health.noteFallback?.(provider, null)
    throw new Error('No fallback CAPTCHA renderer available')
  }
  async function generatePart(requirement, id, partId, useFallback, render) {
    if (useFallback) return fallbackPart(requirement, partId, render)
    const local = localResource[requirement.provider]
    if (local) return render(local, () => generateLocal(requirement, id, partId))
    return generateLocal(requirement, id, partId)
  }
  async function generateLocal(requirement, id, partId) {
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
    return { answer, part: { ...publicData, ...frameOf(provider), id: partId, ...(key !== provider ? { answerKey: key } : {}), ...(provider === 'turnstile' ? { cdata: id } : {}) } }
  }

  // Ends the parts whose own time is over: a local challenge nobody answered
  // or a verification older than the validity period. The others keep their
  // state; the receipt, which stands for all of them, does not survive.
  function expireParts(entry, now) {
    for (const [key, expires] of entry.deadlines) {
      if (expires > now) continue
      entry.deadlines.delete(key)
      if (entry.verified.delete(key)) entry.receipt = null
      entry.failed.add(key)
      entry.expired.add(key)
      delete entry.answers[key]
    }
  }
  // Requests for different parts run side by side and their answers may
  // arrive in any order; sequence lets the browser keep the newest state.
  function partState(entry, now) {
    if (!entry.independent) return {}
    return {
      independent: true,
      sequence: ++entry.sequence,
      verifiedParts: [...entry.verified],
      failedParts: [...entry.failed],
      expiredParts: [...entry.expired],
      partExpiresInMs: Object.fromEntries([...entry.deadlines].map(([key, expires]) => [key, Math.max(0, expires - now)]))
    }
  }

  // The local generations a requirement causes now (none for commercial
  // widgets, which only return public configuration, and for parts the
  // browser renders on demand).
  const resourceOf = (requirement, useFallback) => useFallback ? 'native' : localResource[requirement.provider] || null
  // What the browser shows for a Tianai part: its sandboxed document
  // (login/client-files.js), named so that it can be fetched in advance.
  const frameOf = provider => provider === 'tianai' && tianaiFrame() ? { frame: tianaiFrame() } : {}
  // A generation refused by the engine after admission (a full queue, a
  // provider budget for an unplanned fallback renderer).
  const limitedBy = e => e instanceof LimitError

  async function retryPart(req, res, browserKey, now) {
    const { captchaId, retryPart: key } = req.body
    const entry = captchas.get(captchaId)
    if (!browserKey || !bound(entry, req, now) || entry.browserKey !== browserKey) return res.sendStatus(410)
    expireParts(entry, now)
    const requirement = entry.requirements.find(p => p.key === key)
    if (!entry.independent || !requirement) return res.sendStatus(409)
    // Still valid (an answer the browser never received): nothing to repeat.
    if (entry.verified.has(key)) return res.status(409).json({ error: 'captcha-state', ...partState(entry, now), ...receiptOf(entry) })
    // One request at a time for a part; other parts are not affected by a
    // provider that is slow to verify or to start.
    if (entry.busy.has(key)) return res.sendStatus(409)
    // Only an unverified part may be replaced: after it expired or failed,
    // before a widget delivered anything, or because the visitor wants
    // another image. The old challenge ends with it. The engine admits every
    // replacement as a regeneration.
    const useFallback = failover(requirement.provider, entry.origin)
    const cloud = cloudTypes.has(requirement.provider) && !useFallback
    const resource = resourceOf(requirement, useFallback)
    entry.busy.add(key)
    const ticket = await limits.issue({ ip: clientKey(req), session: sessionKey(browserKey), resources: resource ? [resource] : [], regenerate: true, renewal: cloud })
    if (!ticket.ok) {
      entry.busy.delete(key)
      return refused(res, ticket)
    }
    // From here on the replaced challenge can no longer be answered, even if
    // no new one can be generated.
    delete entry.answers[key]
    entry.deadlines.delete(key)
    entry.failed.add(key)
    pending++
    try {
      const partId = token()
      // The managed Tianai service may still be starting: wait for the one
      // shared start without holding this client's permits, so its other
      // requests (another part, a new page) are not refused meanwhile.
      if (requirement.provider === 'tianai' && !useFallback && tianai.running?.() === false) {
        await ticket.wait(() => tianai.ensure()).catch((e) => {
          if (!limitedBy(e)) health?.signal('tianai')
          throw e
        })
      }
      const { part, answer } = await generatePart(requirement, partId, partId, useFallback, ticket.render)
      if (captchas.get(captchaId) !== entry || !bound(entry, req, Date.now())) return res.sendStatus(410)
      if (cloud) {
        part.waiting = true
        outcomeLog?.issued(env, requirement.provider)
        warmCloud(requirement.provider)
      }
      if (!cloud) entry.deadlines.set(key, Math.min(entry.expires, Date.now() + challengeMs))
      if (useFallback) entry.effective[key] = 'image'
      else delete entry.effective[key]
      entry.answers[key] = answer
      const index = entry.requirements.indexOf(requirement)
      entry.publicData.challenges[index] = part
      entry.failed.delete(key)
      entry.expired.delete(key)
      res.json({ part, expiresInMs: entry.expires - Date.now(), ...partState(entry, Date.now()), ...(useFallback ? { fallback: true } : {}) })
    } catch (e) {
      if (limitedBy(e)) return refused(res, e.answer)
      logFailure('login', 'captcha-unavailable', e)
      res.sendStatus(503)
    } finally {
      entry.busy.delete(key)
      pending--
      ticket.release()
    }
  }

  async function challenge(req, res, browserKey) {
    const now = Date.now()
    if (type === 'none') return res.json({ type })
    if (req.body?.retryPart !== undefined) {
      if (typeof req.body.retryPart !== 'string' || typeof req.body.captchaId !== 'string') return res.sendStatus(400)
      return retryPart(req, res, browserKey, now)
    }
    // A commercial CAPTCHA cannot succeed on a hostname that is not listed for
    // it, whatever the state of its service: say so instead of showing a
    // widget that fails. Nothing is issued, counted or replaced.
    const unlisted = types.filter(provider => hostnameState(env, provider, req.headers.origin) === 'unauthorized')
    if (unlisted.length) {
      for (const provider of unlisted) hostnameLog?.refuse(provider, originHostname(req.headers.origin))
      return res.status(403).json({ error: HOSTNAME_NOT_AUTHORIZED })
    }
    clean(captchas, now)
    // A new page may reuse an unverified challenge to avoid generation
    // abuse, but must never restore completed proofs or a login receipt.
    // Per-part retries take the separate branch above.
    if (browserKey) {
      for (const [oldId, entry] of captchas) {
        if (entry.browserKey !== browserKey || !bound(entry, req, now)) continue
        if (req.body?.refresh === true || entry.verified.size || entry.busy.size) {
          captchas.delete(oldId)
          continue
        }
        expireParts(entry, now)
        return res.json({
          ...entry.publicData,
          expiresInMs: entry.expires - now,
          ...partState(entry, now)
        })
      }
    }
    const requirements = types.flatMap(provider => provider !== 'tianai'
      ? [{ provider, key: provider }]
      : tianaiAll
        ? tianaiTypes.map(subtype => ({ provider, key: 'tianai:' + subtype, subtype }))
        : [{ provider, key: provider, subtype: tianaiTypes[randomInt(tianaiTypes.length)] }])
    // Every requirement stays; one whose provider is confirmed down (and
    // failover authorized) is served by its own fallback challenge.
    const fallback = new Set(requirements.filter(r => failover(r.provider, req.headers.origin)).map(r => r.key))
    // Browsers receive deferred Tianai/slider descriptors and render them on
    // demand through retryPart; only eager local parts count as rendering.
    const deferred = r => browserKey && deferredInBrowser.has(r.provider) && !fallback.has(r.key)
    const resources = requirements.filter(r => !deferred(r)).map(r => resourceOf(r, fallback.has(r.key))).filter(Boolean)
    // One admission for the whole request: the per-client, per-session and
    // global issuance limits and a reservation for every local generation
    // it will run, all checked before anything is recorded. A browser's
    // second concurrent request is refused by the per-session permit.
    const ticket = await limits.issue({ ip: clientKey(req), session: sessionKey(browserKey), resources })
    if (!ticket.ok) return refused(res, ticket)
    if (captchas.size + pending >= maxEntries) {
      for (const [oldId, entry] of captchas) {
        if (entry.independent && !entry.verified.size && !entry.busy.size) {
          captchas.delete(oldId)
          break
        }
      }
    }
    if (captchas.size + pending >= maxEntries) {
      ticket.release()
      return res.set('Retry-After', '60').sendStatus(429)
    }
    const id = token()
    const ip = req.socket.remoteAddress
    pending++
    try {
      const parts = []
      const generatedAt = new Map()
      const answers = Object.create(null)
      // Every browser challenge has parts with a life of their own, also when
      // there is only one. API clients without a browser session get one
      // batch that ends as a whole, and eager Tianai generation.
      const independent = !!browserKey
      // This page will ask for a Tianai challenge as soon as the visitor
      // clicks. A sleeping service starts now, within its own start budget
      // (runtime/managed-tianai.js), and sleeps again after its idle time.
      const starting = requirements.some(r => r.provider === 'tianai' && deferred(r)) && tianai.running?.() === false
      if (starting && tianai.sleeping?.()) tianai.ensure().catch(e => logFailure('captcha', 'tianai-start-failed', e))
      for (const requirement of requirements) {
        if (deferred(requirement)) {
          parts.push({ type: requirement.provider, id: token(), deferred: true, ...(requirement.key !== 'tianai' ? { answerKey: requirement.key, subtype: requirement.subtype } : {}), ...frameOf(requirement.provider), ...(requirement.provider === 'tianai' && starting ? { waking: true } : {}) })
          continue
        }
        const { part, answer } = await generatePart(requirement, id, requirements.length === 1 ? id : id + '-' + requirement.key, fallback.has(requirement.key), ticket.render)
        generatedAt.set(requirement.key, Date.now())
        answers[requirement.key] = answer
        parts.push(part)
      }
      const lifetime = independent ? pageLifetime : challengeMs
      const created = Date.now()
      const deadlines = new Map()
      for (const [index, requirement] of requirements.entries()) {
        const cloud = cloudTypes.has(requirement.provider) && !fallback.has(requirement.key)
        if (independent && !parts[index].deferred && !cloud) deadlines.set(requirement.key, generatedAt.get(requirement.key) + challengeMs)
        if (independent && cloud) parts[index].waiting = true
      }
      const single = requirements.length === 1 && !independent
      const publicData = single ? parts[0] : { type: 'multiple', id, challenges: parts, ...(fallback.size ? { fallback: true } : {}) }
      const effective = Object.fromEntries([...fallback].map(key => [key, 'image']))
      const entry = { answers, requirements, effective, ip, origin: req.headers.origin, browserKey, publicData, independent, deadlines, verified: new Set(), failed: new Set(), expired: new Set(), busy: new Set(), receipt: null, sequence: 0, expires: created + lifetime }
      captchas.set(id, entry)
      for (const { provider, key } of requirements) {
        if (!cloudTypes.has(provider) || fallback.has(key)) continue
        outcomeLog?.issued(env, provider)
        warmCloud(provider)
      }
      res.json(browserKey ? { ...publicData, expiresInMs: lifetime, ...partState(entry, created) } : publicData)
    } catch (e) {
      if (limitedBy(e)) return refused(res, e.answer)
      logFailure('login', 'captcha-unavailable', e)
      res.sendStatus(503)
    } finally {
      pending--
      ticket.release()
    }
  }
  // The provider that serves a part, from the server's record only.
  const servedBy = (entry, part) => entry.effective?.[part.key] || part.provider
  // The engine's resource for verifying a part: null for answers checked in
  // memory (character, slider).
  const verifyResource = provider => provider === 'image' || provider === 'slider' ? null : provider
  // true, false (answered: not verified) or 'unavailable' (the provider could
  // not answer). The caller has been admitted by the engine for remote
  // providers.
  async function verifyPart(entry, part, proof, req, id, now, diagnose) {
    const { key } = part
    const provider = servedBy(entry, part)
    if (provider === 'image') return verifyCharacterCaptcha(entry.answers[key], proof)
    if (provider === 'slider') return Number.isInteger(proof) && proof >= 0 && Number.isInteger(entry.answers[key]) && Math.abs(proof - entry.answers[key]) <= 4
    // A provider token is recorded before its check, so the same token sent
    // twice at once is checked once. Only a token the provider accepted stays
    // recorded (until it is far past every provider's own lifetime): rejected
    // tokens cost an attacker nothing, so keeping them would let garbage fill
    // the bounded record and refuse every honest verification.
    let hash = null
    if (cloudTypes.has(provider)) {
      const ticket = provider === 'tencent' ? proof?.ticket : provider === 'geetest' ? proof?.lot_number : proof?.token
      if (typeof ticket !== 'string' || !ticket || ticket.length > 4096) return false
      clean(usedProofs, now)
      hash = createHash('sha256').update(provider + ':' + ticket).digest('hex')
      if (usedProofs.has(hash) || usedProofs.size >= maxUsedProofs) return false
      usedProofs.set(hash, { expires: now + usedProofMs })
    }
    let passed = false
    let outcome = null
    if (cloudTypes.has(provider)) outcomeLog?.returned(env, provider)
    try {
      passed = provider === 'altcha'
        ? await altcha.verify(entry.answers[key], proof)
        : provider === 'tianai'
          ? await tianai.verify(entry.answers[key], proof)
          // The verified client address when the trusted IP source has one;
          // otherwise the TCP peer (Tencent requires an address).
          : await (await getCloud(provider)).verify(proof, clientKey(req), id, diagnose, {
              hostname: originHostname(entry.origin),
              confirm: hostname => hostnameLog?.confirm(env, provider, hostname),
              observe: (found) => {
                outcome = found
              }
            })
      return passed === true
    } catch (e) {
      logFailure('login', 'captcha-verification-error', e)
      if (e instanceof ProviderUnavailable) {
        health?.signal(provider)
        return 'unavailable'
      }
      return false
    } finally {
      if (cloudTypes.has(provider)) {
        outcomeLog?.record(env, provider, outcome || (passed === true ? 'verified' : 'refused'))
        // No answer is no evidence of an outage, but a reason to look earlier.
        if (['service-error', 'timeout', 'network', 'bypass'].includes(outcome)) health?.signal(provider)
      }
      if (hash && passed !== true) usedProofs.delete(hash)
    }
  }

  // Verify completed widgets immediately. The parts of a browser challenge
  // have their own deadlines; an API client's batch ends as a whole.
  // Provider-side proof freshness is always checked.
  async function verifyCaptchaPart(req, now, browserKey) {
    const { captchaId: id, part: key, proof } = req.body || {}
    if (typeof id !== 'string' || typeof key !== 'string') return { status: 400 }
    const entry = captchas.get(id)
    if (!bound(entry, req, now)) {
      // Gone for a browser that had it (its time is over, or the settings
      // changed): it asks for a new challenge instead of reporting an error.
      const ended = entry ? entry.independent && entry.expires <= now && entry.ip === req.socket.remoteAddress && entry.origin === req.headers.origin : !!browserKey && typeof req.body?.partId === 'string'
      return { status: ended ? 410 : 401 }
    }
    if (entry.browserKey && entry.browserKey !== browserKey) return { status: 401 }
    expireParts(entry, now)
    const part = entry.requirements.find(item => item.key === key)
    if (!part || entry.receipt || entry.verified.has(key)) return { status: 409 }
    if (entry.busy.has(key)) return { status: 409 }
    if (entry.failed.has(key)) return { status: entry.independent ? 422 : 409, ...(entry.expired.has(key) ? { error: EXPIRED } : {}) }
    const widget = entry.independent ? entry.publicData.challenges[entry.requirements.indexOf(part)] : null
    if (widget && (widget.deferred || req.body?.partId !== widget.id)) return { status: 409 }
    // Admission before any state changes: a refused verification leaves the
    // part, its answer and its deadline exactly as they were.
    entry.busy.add(key)
    const admitted = await limits.verify({ ip: clientKey(req), session: sessionKey(browserKey), resource: verifyResource(servedBy(entry, part)) })
    entry.busy.delete(key)
    if (!admitted.ok) return { status: admitted.status, error: admitted.error, retryAfter: admitted.retryAfter }
    if (captchas.get(id) !== entry || entry.verified.has(key) || entry.failed.has(key)) {
      admitted.release()
      return { status: 409 }
    }
    entry.busy.add(key)
    let diagnostic
    let reason
    let passed
    try {
      passed = await verifyPart(entry, part, proof, req, widget?.cdata || id, now, (code) => {
        if ([UNAVAILABLE, RATE_LIMITED, MISCONFIGURED, EXPIRED, BYPASSED].includes(code)) reason = code
        if (part.provider === 'turnstile' && ['turnstile-rejected', 'turnstile-hostname', 'turnstile-config', 'turnstile-expired', 'turnstile-service-unavailable'].includes(code)) diagnostic = code
        if (part.provider === 'recaptcha' && /^recaptcha-(token-invalid|token-expired|hostname-mismatch|action-mismatch|risk-score-rejected|configuration|rate-limited|service-unavailable)$/.test(code)) diagnostic = code
      })
    } finally {
      entry.busy.delete(key)
      admitted.release()
    }
    // The provider gave no answer: still refused, but not as a wrong answer.
    if ([UNAVAILABLE, RATE_LIMITED, BYPASSED].includes(reason) && passed !== true) passed = 'unavailable'
    if (captchas.get(id) !== entry || !bound(entry, req, Date.now())) {
      captchas.delete(id)
      return { status: entry.independent ? 410 : 401 }
    }
    const finished = Date.now()
    expireParts(entry, finished)
    if (passed !== true || entry.failed.has(key)) {
      const served = entry.effective?.[key] || part.provider
      const detail = passed === 'unavailable' ? { error: reason || UNAVAILABLE } : served === 'turnstile' ? { error: diagnostic || 'turnstile-rejected' } : served === 'recaptcha' ? { error: diagnostic || 'recaptcha-token-invalid' } : reason ? { error: reason } : {}
      if (entry.independent) {
        entry.failed.add(key)
        entry.deadlines.delete(key)
        delete entry.answers[key]
        return { status: passed === 'unavailable' ? 503 : 422, ...detail }
      }
      captchas.delete(id)
      return { status: 401, ...detail }
    }
    // The vendor's token has served its purpose. What counts from now on is
    // this server's own record, for the same time whatever the provider.
    entry.verified.add(key)
    delete entry.answers[key]
    if (entry.independent) entry.deadlines.set(key, Math.min(entry.expires, finished + validFor))
    else entry.expires = Math.min(entry.expires, finished + validFor)
    if (entry.verified.size === entry.requirements.length) entry.receipt = token()
    return { status: 200, verified: key, expiresInMs: Math.max(0, receiptExpires(entry) - finished), ...partState(entry, finished), ...receiptOf(entry) }
  }
  // The receipt ends with the first of its parts.
  const receiptExpires = entry => entry.receipt ? Math.min(entry.expires, ...entry.deadlines.values()) : entry.expires
  const receiptOf = entry => entry.receipt ? { receipt: entry.receipt } : {}

  // Why a sign-in was refused before the password: the state of the caller's
  // own challenge, so that the page repeats only what is no longer valid.
  function captchaState(req, now, browserKey) {
    const entry = captchas.get(req.body?.captchaId)
    if (!browserKey || !bound(entry, req, now) || entry.browserKey !== browserKey) return null
    expireParts(entry, now)
    return partState(entry, now)
  }

  async function verifyCaptcha(req, now, browserKey) {
    if (type === 'none') return true
    const id = req.body?.captchaId
    const entry = captchas.get(id)
    if (!bound(entry, req, now) || (entry.browserKey && entry.browserKey !== browserKey) || entry.busy.size) return false
    expireParts(entry, now)
    // A staged batch can only be consumed with the secret receipt, not the
    // public challenge ID or a client-reported success flag.
    if (entry.publicData.challenges?.some(p => p.deferred)) return false
    if (entry.verified.size || entry.failed.size || req.body?.captchaReceipt !== undefined) {
      if (!entry.receipt || !equal(entry.receipt, req.body?.captchaReceipt)) return false
      captchas.delete(id)
      return true
    }
    // Existing API clients and the isolated management test still submit a
    // complete proof in one request. They undergo the same provider checks.
    captchas.delete(id)
    const value = req.body?.captchaAnswer
    const required = entry.requirements
    if (required.length > 1 && (!value || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).length !== required.length || !required.every(p => Object.hasOwn(value, p.key)))) return false
    for (const part of [...required.filter(p => p.provider === 'image'), ...required.filter(p => p.provider === 'altcha'), ...required.filter(p => p.provider !== 'image' && p.provider !== 'altcha')]) {
      const resource = verifyResource(servedBy(entry, part))
      // Each remote check is one verification for the engine; a refusal is
      // reported to beforePassword as a limit, not as a wrong answer.
      const admitted = resource ? await limits.verify({ ip: clientKey(req), session: sessionKey(browserKey), resource }) : null
      if (admitted && !admitted.ok) return { limited: admitted }
      try {
        if (await verifyPart(entry, part, required.length === 1 ? value : value[part.key], req, id, now) !== true) return false
      } finally { admitted?.release() }
    }
    expireParts(entry, Date.now())
    return entry.expires > Date.now() && !entry.failed.size
  }
  // For the console's test: can this server reach the vendor, and does it
  // accept the credentials? Says nothing about a visitor's verification.
  async function connectivity(provider) {
    if (!cloudTypes.has(provider)) return { result: 'local' }
    try {
      const adapter = await getCloud(provider)
      return adapter.probe ? await adapter.probe() : { result: 'unchecked' }
    } catch { return { result: 'unavailable', code: 'network' } }
  }
  return { challenge, verifyCaptcha, verifyCaptchaPart, captchaState, connectivity }
}
