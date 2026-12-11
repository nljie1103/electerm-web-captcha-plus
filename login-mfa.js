import { makeCaptcha } from './login-captcha.js'
import { randomBytes, randomInt, timingSafeEqual, createHash } from 'node:crypto'
import { createMailer, smtpOptions } from './smtp.js'
import { Secret, TOTP } from 'otpauth'
import { generateCharacterCaptcha, verifyCharacterCaptcha } from './captcha/character.js'
import { createAltcha } from './captcha/altcha.js'
import { createRecaptcha } from './captcha/recaptcha.js'
import { createHCaptcha } from './captcha/hcaptcha.js'
import { parseCaptchaTypes } from './captcha/types.js'
import { createTurnstile } from './captcha/turnstile.js'
import { parseTianaiTypes, parseTianaiMode, parseMfaMode } from './captcha/tianai-policy.js'
import { createTianai } from './captcha/tianai.js'
import { createGeeTest, createTencent, validateTencentConfig } from './captcha/cloud.js'

const minute = 60_000
const maxEntries = 1024
const token = () => randomBytes(32).toString('hex')
function flag(value) {
  if (value === undefined || value === '' || value === '0' || value === 'false') return false
  if (value === '1' || value === 'true') return true
  throw new Error('MFA flags must be 0, 1, false or true')
}
export function createTotp(value = '') {
  const clean = value.toUpperCase().replace(/=+$/, '')
  if (!/^[A-Z2-7]+$/.test(clean)) throw new Error('TOTP_SECRET must be Base32')
  const secret = Secret.fromBase32(clean)
  if (secret.buffer.byteLength < 20 || secret.base32 !== clean) {
    throw new Error('TOTP_SECRET must encode at least 20 random bytes in canonical Base32')
  }
  return new TOTP({ secret, algorithm: 'SHA1', digits: 6, period: 30 })
}
function equal(a, b) {
  return typeof b === 'string' && a.length === b.length
    && Buffer.byteLength(b) === a.length && timingSafeEqual(Buffer.from(a), Buffer.from(b))
}
function clean(map, now) {
  for (const [id, value] of map) if (value.expires <= now) map.delete(id)
}
function bound(entry, req, now) {
  return entry && entry.expires > now && entry.ip === req.socket.remoteAddress && entry.origin === req.headers.origin
}
// Rate limits use the verified visitor address when the host supplies one.
// Challenge binding (bound above) deliberately stays on the TCP peer.
const peerKey = req => req.socket.remoteAddress
const deferredInBrowser = new Set(['tianai', 'slider'])
const issuanceLimit = Object.freeze({ perClient: 8, renderedPerMinute: 60, concurrent: 4 })

export function createLoginMfa(env, { captchaFactory, characterFactory = captchaFactory ? () => captchaFactory('image') : generateCharacterCaptcha, altchaProvider, sendEmail, cloudProvider, cloudProviders = {}, tianaiProvider, consumeRecoveryCode, consumeTotpStep, securityState = {}, clientKey = peerKey } = {}) {
  const types = parseCaptchaTypes(env.CAPTCHA_TYPE)
  const tianaiTypes = parseTianaiTypes(env.TIANAI_TYPE || 'SLIDER')
  const tianaiMode = parseTianaiMode(env.TIANAI_MODE)
  const tianaiAll = types.includes('tianai') && tianaiMode === 'all' && tianaiTypes.length > 1
  const type = types.length > 1 || tianaiAll ? 'multiple' : types[0] || 'none'
  const email = flag(env.ENABLE_EMAIL_2FA)
  const totp = flag(env.ENABLE_TOTP)
  const mfaMode = parseMfaMode(env.MFA_MODE)
  const alternativeMfa = email && totp && mfaMode === 'any'
  const active = types.length > 0 || email || totp
  if (active && !['1', 'true'].includes(env.ENABLE_AUTH)) throw new Error('MFA requires ENABLE_AUTH')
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
  const authenticator = totp ? createTotp(env.TOTP_SECRET) : null
  let mail = sendEmail
  if (email) {
    smtpOptions(env)
    if (!mail) {
      const send = createMailer(env)
      mail = code => send('Electerm Web sign-in code', 'Your sign-in code: ' + code + '. It expires in 5 minutes.')
    }
  }
  const captchas = new Map()
  const pending = new Map()
  const requests = securityState.requests ??= new Map()
  securityState.lastMail ??= 0
  securityState.lastTotpStep ??= -1
  securityState.verificationWindow ??= 0
  securityState.verificationFailures ??= 0
  let rendering = 0
  const issuing = new Set()
  const generationBudget = securityState.generationBudget ??= []
  async function generatePart({ provider, key, subtype }, id, partId) {
    const generated = provider === 'tianai' ? await tianai.generate(subtype) : null
    const { answer, publicData } = generated
      ? { answer: generated.id, publicData: { type: provider, challenge: generated.data } }
      : cloudTypes.has(provider)
        ? { answer: null, publicData: { type: provider, ...(await getCloud(provider)).publicConfig } }
        : provider === 'slider'
          ? await (captchaFactory || makeCaptcha)('slider')
          : provider === 'image'
            ? await characterFactory()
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
    const rendered = !cloudTypes.has(requirement.provider)
    if (!issuanceAllowed(client, rendered, now)) return res.set('Retry-After', '60').sendStatus(429)
    recordIssuance(client, rendered, now)
    entry.retrying = true
    rendering++
    try {
      const partId = token()
      const { part, answer } = await generatePart(requirement, partId, partId)
      if (captchas.get(captchaId) !== entry || !bound(entry, req, Date.now())) return res.sendStatus(410)
      if (cloudTypes.has(requirement.provider)) part.waiting = true
      if (cloudTypes.has(requirement.provider)) entry.deadlines.delete(key)
      else entry.deadlines.set(key, Math.min(entry.expires, Date.now() + 2 * minute))
      entry.answers[key] = answer
      const index = entry.requirements.indexOf(requirement)
      entry.publicData.challenges[index] = part
      entry.failed.delete(key)
      res.json({ part, expiresInMs: entry.expires - Date.now(), ...partState(entry, Date.now()) })
    } catch { res.sendStatus(503) } finally {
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
    // Browsers receive deferred Tianai/slider descriptors and render them on
    // demand through retryPart; only eager local parts count as rendering.
    const rendered = requirements.some(({ provider }) => !cloudTypes.has(provider) && !(browserKey && deferredInBrowser.has(provider)))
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
        if (browserKey && deferredInBrowser.has(requirement.provider)) {
          parts.push({ type: requirement.provider, id: token(), deferred: true, ...(requirement.key !== 'tianai' ? { answerKey: requirement.key, subtype: requirement.subtype } : {}) })
          continue
        }
        const { part, answer } = await generatePart(requirement, id, requirements.length === 1 ? id : id + '-' + requirement.key)
        generatedAt.set(requirement.key, Date.now())
        answers[requirement.key] = answer
        parts.push(part)
      }
      const idle = !!browserKey && idleCloud && !independent
      const lifetime = independent || idle ? idleLifetime : 2 * minute
      const created = Date.now()
      const deadlines = new Map()
      for (const [index, requirement] of requirements.entries()) {
        if (independent && !parts[index].deferred && !cloudTypes.has(requirement.provider)) deadlines.set(requirement.key, generatedAt.get(requirement.key) + 2 * minute)
        if ((independent || idle) && cloudTypes.has(requirement.provider)) parts[index].waiting = true
      }
      const publicData = requirements.length === 1 && !independent ? parts[0] : { type: 'multiple', id, challenges: parts }
      const entry = { answers, requirements, ip, origin: req.headers.origin, browserKey, publicData, idle, independent, deadlines, failed: new Set(), expires: created + lifetime }
      captchas.set(id, entry)
      res.json(browserKey ? { ...publicData, expiresInMs: lifetime, verifiedParts: [], ...(idle ? { waiting: true } : {}), ...partState(entry, created) } : publicData)
    } catch {
      res.sendStatus(503)
    } finally {
      rendering--
      if (browserKey) issuing.delete(browserKey)
    }
  }
  async function verifyPart(entry, part, proof, req, id, now, diagnose) {
    const { provider, key } = part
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
          : await (await getCloud(provider)).verify(proof, req.socket.remoteAddress, id, diagnose)
      return passed === true
    } catch { return false } finally {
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
    if (!passed || entry.failed.has(key)) {
      const detail = part.provider === 'turnstile' ? { error: diagnostic || 'turnstile-rejected' } : part.provider === 'recaptcha' ? { error: diagnostic || 'recaptcha-token-invalid' } : {}
      if (entry.independent) {
        entry.failed.add(key)
        entry.deadlines.delete(key)
        delete entry.answers[key]
        return { status: 422, ...detail }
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
      if (!await verifyPart(entry, part, required.length === 1 ? value : value[part.key], req, id, now)) return false
    }
    expireParts(entry, Date.now())
    return entry.expires > Date.now() && !entry.failed.size
  }
  function pendingResponse(id, entry, res) {
    res.status(202).json({
      challengeId: id,
      expiresInMs: Math.max(0, entry.expires - Date.now()),
      email,
      totp,
      recovery: totp && typeof consumeRecoveryCode === 'function',
      ...(alternativeMfa ? { mode: 'any', emailSent: entry.emailSent === true } : {})
    })
  }
  async function sendAlternativeEmail(req, res, now) {
    if (!alternativeMfa || req.body?.mfaAction !== 'send-email') return res.sendStatus(400)
    const id = req.body?.challengeId
    const entry = pending.get(id)
    if (!bound(entry, req, now) || !entry.ready) return res.sendStatus(401)
    if (entry.emailSent) return pendingResponse(id, entry, res)
    if (entry.sending || now - securityState.lastMail < minute) return res.set('Retry-After', '60').sendStatus(429)
    entry.sending = true
    securityState.lastMail = now
    const code = String(randomInt(1000000)).padStart(6, '0')
    try {
      await mail(code)
      if (pending.get(id) !== entry || entry.expires <= Date.now()) return res.sendStatus(401)
      entry.code = code
      entry.emailSent = true
      return pendingResponse(id, entry, res)
    } catch { return res.sendStatus(503) } finally {
      entry.sending = false
    }
  }
  async function start(req, res, now) {
    clean(pending, now)
    if (pending.size >= maxEntries || (email && !alternativeMfa && now - securityState.lastMail < minute)) {
      res.set('Retry-After', '60').status(429).json({ error: 'mfa-rate-limited', captchaConsumed: true })
      return
    }
    const id = token()
    const code = email && !alternativeMfa ? String(randomInt(1000000)).padStart(6, '0') : null
    const entry = { ip: req.socket.remoteAddress, origin: req.headers.origin, expires: now + 5 * minute, code, attempts: 0, ready: !email || alternativeMfa }
    pending.set(id, entry)
    if (email && !alternativeMfa) {
      securityState.lastMail = now
      try {
        await mail(code)
        if (pending.get(id) !== entry || entry.expires <= Date.now()) {
          pending.delete(id)
          res.status(401).json({ error: 'mfa-expired' })
          return
        }
        entry.ready = true
      } catch {
        pending.delete(id)
        res.status(503).json({ error: 'email-unavailable', captchaConsumed: true })
        return
      }
    }
    pendingResponse(id, entry, res)
  }
  function hasPending(req, now) {
    const entry = pending.get(req.body?.challengeId)
    return !!(bound(entry, req, now) && entry.ready)
  }
  function verify(req, now) {
    const id = req.body?.challengeId
    const entry = pending.get(id)
    if (!bound(entry, req, now) || !entry.ready) return false
    if (now >= securityState.verificationWindow) {
      securityState.verificationWindow = now + minute
      securityState.verificationFailures = 0
    }
    // A single configured identity is shared by all addresses. Limit distributed
    // guessing as well as the per-IP and per-challenge limits.
    if (securityState.verificationFailures >= 20) return false
    securityState.verificationFailures++
    if (++entry.attempts >= 5) pending.delete(id)
    const method = req.body?.mfaMethod
    if (alternativeMfa && !['email', 'totp'].includes(method)) return false
    if (email && (!alternativeMfa || method === 'email')
      && (typeof entry.code !== 'string' || (alternativeMfa && !entry.emailSent) || !equal(entry.code, req.body?.emailCode))) return false
    if (totp && (!alternativeMfa || method === 'totp')) {
      const code = req.body?.totpCode
      if (typeof code !== 'string') return false
      if (code.length === 32 && !/[^a-f0-9]/.test(code) && typeof consumeRecoveryCode === 'function') {
        try {
          if (consumeRecoveryCode(code, env.TOTP_SECRET) !== true) return false
        } catch { return false }
      } else {
        if (code.length !== 6 || /[^0-9]/.test(code)) return false
        const delta = authenticator.validate({ token: code, timestamp: now, window: 1 })
        if (delta === null) return false
        const step = Math.floor(now / 30000) + delta
        if (typeof consumeTotpStep === 'function') {
          try {
            if (consumeTotpStep(authenticator.secret.base32, step) !== true) return false
          } catch { return false }
        } else {
          if (step <= securityState.lastTotpStep) return false
          securityState.lastTotpStep = step
        }
      }
    }
    securityState.verificationFailures--
    pending.delete(id)
    return true
  }
  return { active, type, email, totp, challenge, verifyCaptcha, verifyCaptchaPart, start, hasPending, verify, sendAlternativeEmail }
}
