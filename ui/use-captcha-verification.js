// The verification state of one challenge: which parts the server accepted,
// which failed, what is in flight, and the receipt that unlocks sign-in.
// Parts of an independent challenge are verified and loaded side by side, so
// a slow provider never holds up another; one part never has two requests in
// flight. Only the server decides whether a part passed.
import { captchaErrorText, isCaptchaErrorCode } from './captcha-errors.js'
import { answerKey, captchaParts, partComplete } from './captcha-parts.js'
import { useEffect, useLayoutEffect, useRef, useState } from './host.js'
import { deadlines, postJson } from './request.js'

// Verifications at the same time; the server's default per-client limit.
const maxVerifying = 2
const without = (list, key) => list.filter(item => item !== key)
const withKey = (list, key) => [...new Set([...list, key])]

export default function useCaptchaVerification(challenge, answers, setAnswers, onFailure, onWaitingExpired, url, request) {
  const [progress, setProgress] = useState({ id: null, verified: [], pending: [], failed: false, receipt: null, expires: 0 })
  const active = useRef(null)
  const callbacks = useRef(onFailure)
  callbacks.current = { onFailure, onWaitingExpired, setAnswers }
  const id = challenge?.id
  const clearAnswer = key => callbacks.current.setAnswers((prev) => {
    const next = { ...prev }
    delete next[key]
    return next
  })
  const post = (instance, body, timeoutMs) => postJson(url('/api/login/challenge'), body, { timeoutMs, request, signal: instance.abort.signal })
  const failPart = (instance, key, code) => {
    instance.failedParts = withKey(instance.failedParts, key)
    if (code) instance.partErrors = { ...instance.partErrors, [key]: code }
  }
  // After a refusal (429, or 503 from a busy server or provider): no part can
  // be tried again before `seconds` have passed.
  const holdOff = (instance, seconds) => {
    const deadline = instance.retryAt = Date.now() + Math.max(1, Math.min(3600, seconds)) * 1000
    clearTimeout(instance.retryTimer)
    instance.retryTimer = setTimeout(() => {
      if (instance.disposed || instance.retryAt !== deadline) return
      instance.retryAt = 0
      setProgress({ ...instance })
    }, deadline - Date.now())
  }
  // A server-issued duration belongs to a single part, not the whole form.
  // Reconcile snapshots without losing local SDK errors for other widgets.
  // Requests run side by side, so an older snapshot may arrive last: the
  // server numbers them and only a newer one replaces what is known.
  const syncParts = (instance, result) => {
    if (!instance.independent || !result.partExpiresInMs) return
    if (Number.isInteger(result.sequence)) {
      if (result.sequence < instance.sequence) return
      instance.sequence = result.sequence
    }
    if (Array.isArray(result.verifiedParts)) instance.verified = result.verifiedParts
    instance.failedParts = [...new Set([...instance.failedParts, ...(result.failedParts || [])])].filter(key => !instance.verified.includes(key))
    for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
    instance.partTimers = {}
    if (instance.receipt) return
    for (const [key, ttl] of Object.entries(result.partExpiresInMs)) {
      if (instance.failedParts.includes(key)) continue
      instance.partTimers[key] = setTimeout(() => {
        if (instance.disposed || instance.failed || instance.receipt) return
        instance.verified = without(instance.verified, key)
        failPart(instance, key)
        clearAnswer(key)
        setProgress({ ...instance })
      }, Math.max(0, Math.min(300000, ttl)))
    }
  }
  // Before the challenge is painted, so its first click already counts.
  useLayoutEffect(() => {
    const verified = Array.isArray(challenge?.verifiedParts) ? challenge.verifiedParts : []
    const ttl = Math.min(120000, Math.max(0, challenge?.expiresInMs ?? 120000))
    const receipt = typeof challenge?.receipt === 'string' && /^[a-f0-9]{64}$/.test(challenge.receipt) && verified.length === captchaParts(challenge).length ? challenge.receipt : null
    const instance = { id, abort: new AbortController(), independent: challenge?.independent === true, partTimers: {}, sequence: 0, waiting: challenge?.waiting === true, verified, failedParts: challenge?.failedParts || [], replacements: {}, partErrors: {}, retrying: [], retryAt: 0, pending: [], failed: false, receipt, expires: id ? Date.now() + ttl : 0, disposed: false }
    if (id && ((!challenge?.waiting && !instance.independent) || receipt)) {
      instance.timer = setTimeout(() => {
        if (instance.disposed) return
        instance.failed = true
        instance.receipt = null
        instance.verified = []
        instance.pending = []
        setProgress({ ...instance })
      }, ttl)
    }
    active.current = instance
    syncParts(instance, challenge || {})
    setProgress({ ...instance })
    return () => {
      // A replaced or closed form takes its requests and timers with it.
      instance.disposed = true
      instance.abort.abort()
      clearTimeout(instance.timer)
      clearTimeout(instance.retryTimer)
      for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
    }
  }, [id])

  async function verify(instance, part) {
    const key = answerKey(part)
    const wasWaiting = instance.waiting
    const google = part.type === 'recaptcha'
    const cloudflare = part.type === 'turnstile'
    const fail = () => {
      if (instance.disposed) return
      instance.pending = []
      instance.failed = true
      if (cloudflare || google) instance.error = instance.partErrors[key] || (google ? 'recaptcha-token-invalid' : 'turnstile-expired')
      else instance.error = instance.partErrors[key]
      instance.verified = []
      clearTimeout(instance.timer)
      instance.receipt = null
      setProgress({ ...instance })
      callbacks.current.onFailure(instance.error)
    }
    instance.waiting = false
    instance.pending = withKey(instance.pending, key)
    setProgress({ ...instance })
    try {
      const answer = await post(instance, { action: 'verify', captchaId: id, part: key, partId: part.id, proof: answers[key], ...(wasWaiting ? { waiting: true } : {}) }, deadlines.verify)
      if (instance.disposed || instance.failed) return
      const { status, ok, data: result, retryAfter } = answer
      if (status === 410 && (wasWaiting || instance.independent)) {
        fail()
        callbacks.current.onWaitingExpired?.()
        return
      }
      if (!ok) {
        const unavailable = status === 503 && result?.error === 'captcha-unavailable'
        if (google) instance.partErrors = { ...instance.partErrors, [key]: captchaErrorText(result?.error, 'en') && result.error.startsWith('recaptcha-') ? result.error : unavailable ? 'recaptcha-service-unavailable' : 'recaptcha-token-invalid' }
        else if (cloudflare) {
          const allowed = ['turnstile-rejected', 'turnstile-hostname', 'turnstile-service-unavailable', 'turnstile-expired', 'turnstile-config']
          const code = allowed.includes(result?.error)
            ? result.error
            : status === 429
              ? 'turnstile-rate-limited'
              : status === 503
                ? 'turnstile-service-unavailable'
                : status === 409 ? 'turnstile-state-changed' : 'turnstile-rejected'
          instance.partErrors = { ...instance.partErrors, [key]: code }
        } else if (typeof result?.error === 'string' && result.error.startsWith('captcha-') && captchaErrorText(result.error, 'en')) instance.partErrors = { ...instance.partErrors, [key]: result.error }
        if ([422, 409, 429, 503].includes(status) && challenge.type === 'multiple') {
          // A rate limit or a busy server: wait as long as Retry-After says
          // before the part can be tried again.
          if (status === 429 || (status === 503 && result?.error === 'server-busy')) holdOff(instance, retryAfter || 5)
          instance.pending = without(instance.pending, key)
          failPart(instance, key)
          clearTimeout(instance.partTimers[key])
          clearAnswer(key)
          setProgress({ ...instance })
          return
        }
        throw new Error('CAPTCHA rejected')
      }
      if (result?.verified !== key) throw new Error('Unexpected CAPTCHA result')
      instance.verified = withKey(instance.verified, key)
      instance.pending = without(instance.pending, key)
      const maxTtl = instance.independent && !result.receipt ? 1800000 : 120000
      if (!(result.expiresInMs > 0 && result.expiresInMs <= maxTtl)) throw new Error('Expired CAPTCHA')
      instance.expires = Date.now() + result.expiresInMs
      if (instance.independent) {
        // A successful response supersedes a local expiry that fired in flight.
        instance.failedParts = without(instance.failedParts, key)
        syncParts(instance, result)
      }
      clearTimeout(instance.timer)
      // The receipt comes with the answer that completed the challenge; an
      // answer sent before it may still arrive after it.
      if (typeof result.receipt === 'string' && /^[a-f0-9]{64}$/.test(result.receipt)) {
        instance.receipt = result.receipt
        for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
      } else if (!instance.receipt && instance.verified.length === captchaParts(challenge).length) throw new Error('Missing CAPTCHA receipt')
      if (!instance.independent || instance.receipt) instance.timer = setTimeout(fail, result.expiresInMs)
      setProgress({ ...instance })
    } catch (error) {
      if (instance.disposed || instance.failed) return
      if (!instance.partErrors[key]) {
        const code = google ? 'recaptcha-service-unavailable' : cloudflare ? 'turnstile-request-failed' : error.name === 'TimeoutError' ? 'request-timeout' : null
        if (code) instance.partErrors = { ...instance.partErrors, [key]: code }
      }
      if (instance.independent) {
        instance.pending = without(instance.pending, key)
        instance.verified = without(instance.verified, key)
        failPart(instance, key)
        clearAnswer(key)
        setProgress({ ...instance })
      } else fail()
    }
  }

  useEffect(() => {
    const instance = active.current
    if (!id || !instance || instance.id !== id || instance.disposed || instance.failed || instance.receipt) return
    const limit = instance.independent ? maxVerifying : 1
    for (const original of captchaParts(challenge)) {
      if (instance.pending.length >= limit) return
      const key = answerKey(original)
      const part = instance.replacements[key] || original
      if (part.deferred || [instance.pending, instance.retrying, instance.failedParts, instance.verified].some(list => list.includes(key))) continue
      if (part.type === 'image' ? typeof answers[key] === 'string' && answers[key].length > 0 : partComplete(part, answers)) verify(instance, part)
    }
  }, [challenge, answers, progress])
  const markPartFailed = (key, code) => {
    const instance = active.current
    if (!instance || instance.disposed || instance.verified.includes(key) || instance.pending.includes(key)) return
    failPart(instance, key, isCaptchaErrorCode(code) ? code : null)
    setProgress({ ...instance })
  }
  const retryPart = async (key) => {
    const instance = active.current
    const part = captchaParts(challenge).map(p => instance?.replacements[answerKey(p)] || p).find(p => answerKey(p) === key)
    // One new challenge at a time (the server's per-session limit).
    if (!instance || instance.disposed || instance.failed || instance.pending.includes(key) || instance.retrying.length
      || (!part?.deferred && !instance.failedParts.includes(key)) || instance.verified.includes(key) || Date.now() < instance.retryAt) return
    instance.retrying = [key]
    setProgress({ ...instance })
    try {
      const { status, ok, data: result, retryAfter } = await post(instance, { captchaId: id, retryPart: key }, deadlines.part)
      if (instance.disposed) return
      if (status === 410) {
        instance.failed = true
        instance.verified = []
        instance.receipt = null
        clearTimeout(instance.timer)
        callbacks.current.onWaitingExpired?.()
        return
      }
      if (status === 429) return holdOff(instance, Math.min(60, retryAfter || 60))
      if (!ok) {
        failPart(instance, key, status === 503 && result?.error !== 'server-busy' ? 'captcha-unavailable' : null)
        // A provider that could not issue a challenge: retry later, not in a loop.
        if (status === 503) holdOff(instance, retryAfter || 5)
        return
      }
      if (answerKey(result?.part || {}) !== key || typeof result.part.id !== 'string') return
      clearAnswer(key)
      instance.replacements = { ...instance.replacements, [key]: result.part }
      instance.failedParts = without(instance.failedParts, key)
      const nextErrors = { ...instance.partErrors }
      delete nextErrors[key]
      instance.partErrors = nextErrors
      syncParts(instance, result)
    } catch (error) {
      failPart(instance, key, error.name === 'TimeoutError' ? 'request-timeout' : null)
    } finally {
      if (!instance.disposed) {
        instance.retrying = []
        setProgress({ ...instance })
      }
    }
  }
  return progress.id === id ? { ...progress, markPartFailed, retryPart } : { verified: [], pending: [], retrying: [], failed: false, receipt: null, expires: 0, failedParts: [], replacements: {} }
}
