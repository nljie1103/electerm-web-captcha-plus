import { turnstileErrorText } from './turnstile-errors.js'
import { useEffect, useRef, useState } from './host.js'
import { captchaParts, answerKey, partComplete } from './captcha-group.jsx'

export default function useCaptchaVerification(challenge, answers, setAnswers, onFailure, onWaitingExpired, url, request = fetch) {
  const [progress, setProgress] = useState({ id: null, verified: [], pending: null, failed: false, receipt: null, expires: 0 })
  const active = useRef(null)
  const callbacks = useRef(onFailure)
  callbacks.current = { onFailure, onWaitingExpired, setAnswers }
  const id = challenge?.id
  const clearAnswer = key => callbacks.current.setAnswers((prev) => {
    const next = { ...prev }
    delete next[key]
    return next
  })
  // A server-issued duration belongs to a single part, not the whole form.
  // Reconcile snapshots without losing local SDK errors for other widgets.
  const syncParts = (instance, result) => {
    if (!instance.independent || !result.partExpiresInMs) return
    if (Array.isArray(result.verifiedParts)) instance.verified = result.verifiedParts
    instance.failedParts = [...new Set([...instance.failedParts, ...(result.failedParts || [])])].filter(key => !instance.verified.includes(key))
    for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
    instance.partTimers = {}
    if (instance.receipt) return
    for (const [key, ttl] of Object.entries(result.partExpiresInMs)) {
      if (instance.failedParts.includes(key)) continue
      instance.partTimers[key] = setTimeout(() => {
        if (instance.disposed || instance.failed || instance.receipt) return
        instance.verified = instance.verified.filter(item => item !== key)
        instance.failedParts = [...new Set([...instance.failedParts, key])]
        clearAnswer(key)
        setProgress({ ...instance })
      }, Math.max(0, Math.min(300000, ttl)))
    }
  }
  useEffect(() => {
    const verified = Array.isArray(challenge?.verifiedParts) ? challenge.verifiedParts : []
    const ttl = Math.min(120000, Math.max(0, challenge?.expiresInMs ?? 120000))
    const receipt = typeof challenge?.receipt === 'string' && /^[a-f0-9]{64}$/.test(challenge.receipt) && verified.length === captchaParts(challenge).length ? challenge.receipt : null
    const instance = { id, independent: challenge?.independent === true, partTimers: {}, waiting: challenge?.waiting === true, verified, failedParts: challenge?.failedParts || [], replacements: {}, partErrors: {}, retrying: null, retryAt: 0, pending: null, failed: false, receipt, expires: id ? Date.now() + ttl : 0, disposed: false }
    if (id && ((!challenge?.waiting && !instance.independent) || receipt)) {
      instance.timer = setTimeout(() => {
        if (instance.disposed) return
        instance.failed = true
        instance.receipt = null
        instance.verified = []
        instance.pending = null
        setProgress({ ...instance })
      }, ttl)
    }
    active.current = instance
    syncParts(instance, challenge || {})
    setProgress({ ...instance })
    return () => {
      instance.disposed = true
      clearTimeout(instance.timer)
      clearTimeout(instance.retryTimer)
      for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
    }
  }, [id])
  useEffect(() => {
    const instance = active.current
    if (!id || !instance || instance.id !== id || instance.disposed || instance.failed || instance.pending || instance.retrying || instance.receipt) return
    const part = captchaParts(challenge).map(p => instance.replacements[answerKey(p)] || p).find(part => !part.deferred && !instance.failedParts.includes(answerKey(part)) && !instance.verified.includes(answerKey(part)) && (part.type === 'image' ? typeof answers[answerKey(part)] === 'string' && answers[answerKey(part)].length > 0 : partComplete(part, answers)))
    if (!part) return
    const key = answerKey(part)
    const wasWaiting = instance.waiting
    instance.waiting = false
    instance.pending = key
    setProgress({ ...instance })
    const fail = () => {
      if (instance.disposed) return
      instance.pending = null
      instance.failed = true
      if (['turnstile', 'recaptcha'].includes(part.type)) instance.error = instance.partErrors[key] || (part.type === 'recaptcha' ? 'recaptcha-token-invalid' : 'turnstile-expired')
      instance.verified = []
      clearTimeout(instance.timer)
      instance.receipt = null
      setProgress({ ...instance })
      callbacks.current.onFailure(instance.error)
    }
    async function verify() {
      try {
        const response = await request(url('/api/login/challenge'), {
          method: 'POST',
          cache: 'no-store',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'verify', captchaId: id, part: key, partId: part.id, proof: answers[key], ...(wasWaiting ? { waiting: true } : {}) })
        })
        if (response.status === 410 && (wasWaiting || instance.independent) && !instance.disposed) {
          fail()
          callbacks.current.onWaitingExpired?.()
          return
        }
        if (!response.ok && part.type === 'recaptcha') {
          const detail = await response.json().catch(() => null)
          instance.partErrors = { ...instance.partErrors, [key]: turnstileErrorText(detail?.error, 'en') && detail.error.startsWith('recaptcha-') ? detail.error : 'recaptcha-token-invalid' }
        }
        if (!response.ok && part.type === 'turnstile') {
          const detail = await response.json().catch(() => null)
          const allowed = ['turnstile-rejected', 'turnstile-service-unavailable', 'turnstile-expired', 'turnstile-config']
          const code = allowed.includes(detail?.error)
            ? detail.error
            : response.status === 429
              ? 'turnstile-rate-limited'
              : response.status === 503
                ? 'turnstile-service-unavailable'
                : response.status === 409 ? 'turnstile-state-changed' : 'turnstile-rejected'
          instance.partErrors = { ...instance.partErrors, [key]: code }
        }
        if ([422, 409, 429, 503].includes(response.status) && challenge.type === 'multiple' && !instance.disposed) {
          // A rate limit or a busy server: wait as long as Retry-After says
          // before the part can be tried again.
          const limited = response.status === 429 || (response.status === 503 && (await response.clone().json().catch(() => null))?.error === 'server-busy')
          if (limited) {
            const deadline = instance.retryAt = Date.now() + Math.max(1, Math.min(3600, Number(response.headers.get('Retry-After')) || 5)) * 1000
            clearTimeout(instance.retryTimer)
            instance.retryTimer = setTimeout(() => {
              if (instance.disposed || instance.retryAt !== deadline) return
              instance.retryAt = 0
              setProgress({ ...instance })
            }, deadline - Date.now())
          }
          instance.pending = null
          instance.failedParts = [...new Set([...instance.failedParts, key])]
          clearTimeout(instance.partTimers[key])
          clearAnswer(key)
          setProgress({ ...instance })
          return
        }
        if (!response.ok) throw new Error('CAPTCHA rejected')
        const result = await response.json()
        if (instance.disposed || instance.failed) return
        if (result.verified !== key) throw new Error('Unexpected CAPTCHA result')
        instance.verified = [...instance.verified, key]
        instance.pending = null
        const maxTtl = instance.independent && !result.receipt ? 1800000 : 120000
        if (!(result.expiresInMs > 0 && result.expiresInMs <= maxTtl)) throw new Error('Expired CAPTCHA')
        instance.expires = Date.now() + result.expiresInMs
        if (instance.independent) {
          // A successful response supersedes a local expiry that fired in flight.
          instance.failedParts = instance.failedParts.filter(item => item !== key)
          syncParts(instance, result)
        }
        clearTimeout(instance.timer)
        if (instance.verified.length === captchaParts(challenge).length) {
          if (typeof result.receipt !== 'string' || !/^[a-f0-9]{64}$/.test(result.receipt)) throw new Error('Missing CAPTCHA receipt')
          instance.receipt = result.receipt
          for (const timer of Object.values(instance.partTimers)) clearTimeout(timer)
        }
        if (!instance.independent || instance.receipt) instance.timer = setTimeout(fail, result.expiresInMs)
        setProgress({ ...instance })
      } catch {
        if (instance.disposed) return
        if (part.type === 'recaptcha' && !instance.partErrors[key]) instance.partErrors = { ...instance.partErrors, [key]: 'recaptcha-service-unavailable' }
        if (part.type === 'turnstile' && !instance.partErrors[key]) instance.partErrors = { ...instance.partErrors, [key]: 'turnstile-request-failed' }
        if (instance.independent) {
          instance.pending = null
          instance.failedParts = [...new Set([...instance.failedParts, key])]
          clearAnswer(key)
          setProgress({ ...instance })
        } else fail()
      }
    }
    verify()
  }, [challenge, answers, progress])
  const markPartFailed = (key, code) => {
    const instance = active.current
    if (!instance || instance.disposed || instance.verified.includes(key) || instance.pending === key) return
    instance.failedParts = [...new Set([...instance.failedParts, key])]
    if (turnstileErrorText(code, 'en') || (typeof code === 'string' && /^tencent-(?:10[0-9]{2}|provider-error|region-reload)$/.test(code))) {
      instance.partErrors = { ...instance.partErrors, [key]: code }
    }
    setProgress({ ...instance })
  }
  const retryPart = async (key) => {
    const instance = active.current
    const part = captchaParts(challenge).map(p => instance?.replacements[answerKey(p)] || p).find(p => answerKey(p) === key)
    if (!instance || instance.disposed || instance.failed || instance.pending || instance.retrying
      || (!part?.deferred && !instance.failedParts.includes(key)) || instance.verified.includes(key) || Date.now() < instance.retryAt) return
    instance.retrying = key
    setProgress({ ...instance })
    try {
      const response = await request(url('/api/login/challenge'), {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ captchaId: id, retryPart: key })
      })
      if (instance.disposed) return
      if (response.status === 410) {
        instance.failed = true
        instance.verified = []
        instance.receipt = null
        clearTimeout(instance.timer)
        callbacks.current.onWaitingExpired?.()
        return
      }
      if (response.status === 429) {
        instance.retryAt = Date.now() + Math.max(1, Math.min(60, Number(response.headers.get('Retry-After')) || 60)) * 1000
        const deadline = instance.retryAt
        clearTimeout(instance.retryTimer)
        instance.retryTimer = setTimeout(() => {
          if (instance.disposed || instance.retryAt !== deadline) return
          instance.retryAt = 0
          setProgress({ ...instance })
        }, deadline - Date.now())
        return
      }
      if (!response.ok) {
        instance.failedParts = [...new Set([...instance.failedParts, key])]
        // A provider that could not issue a challenge: retry later, not in a loop.
        if (response.status === 503) {
          const deadline = instance.retryAt = Date.now() + 5000
          clearTimeout(instance.retryTimer)
          instance.retryTimer = setTimeout(() => {
            if (instance.disposed || instance.retryAt !== deadline) return
            instance.retryAt = 0
            setProgress({ ...instance })
          }, 5000)
        }
        return
      }
      const result = await response.json()
      if (instance.disposed || answerKey(result.part || {}) !== key || typeof result.part.id !== 'string') return
      callbacks.current.setAnswers((prev) => {
        const next = { ...prev }
        delete next[key]
        return next
      })
      instance.replacements = { ...instance.replacements, [key]: result.part }
      instance.failedParts = instance.failedParts.filter(p => p !== key)
      const nextErrors = { ...instance.partErrors }
      delete nextErrors[key]
      instance.partErrors = nextErrors
      syncParts(instance, result)
    } catch {
      instance.failedParts = [...new Set([...instance.failedParts, key])]
    } finally {
      if (!instance.disposed) {
        instance.retrying = null
        setProgress({ ...instance })
      }
    }
  }
  return progress.id === id ? { ...progress, markPartFailed, retryPart } : { verified: [], pending: null, failed: false, receipt: null, expires: 0, failedParts: [], replacements: {} }
}
