import { logFailure } from '../failure-log.js'
import { ProviderUnavailable } from './errors.js'
import { parseTianaiTypes } from './tianai-policy.js'
const maxResponse = 2 * 1024 * 1024
const validId = id => typeof id === 'string' && id.length > 0 && id.length <= 128 && !/[^A-Za-z0-9_:-]/.test(id)

export function createTianai(env, request = globalThis.fetch) {
  const url = new URL(env.TIANAI_URL || 'http://127.0.0.1:8081')
  const token = env.TIANAI_TOKEN
  const configured = parseTianaiTypes(env.TIANAI_TYPE || 'SLIDER')
  // Host-only service address, no arbitrary browser-controlled upstream.
  // HTTP is allowed only on loopback or the private Compose service name.
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password
    || url.pathname !== '/' || url.search || url.hash
    || !['127.0.0.1', '[::1]', 'localhost', 'tianai'].includes(url.hostname)
    || typeof token !== 'string' || token.length < 32 || token.length > 128 || /[^A-Za-z0-9_-]/.test(token)) throw new TypeError('Invalid Tianai configuration')
  async function call(path, body, signal, timeoutMs = 8000) {
    let response
    try {
      response = await request(new URL(path, url), {
        method: 'POST',
        headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        redirect: 'error',
        signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(timeoutMs)]) : AbortSignal.timeout(timeoutMs)
      })
    } catch (e) {
      throw new ProviderUnavailable('tianai', e?.name === 'TimeoutError' ? 'timeout' : 'network')
    }
    if (!response.ok) throw new ProviderUnavailable('tianai', 'http-' + response.status)
    const reader = response.body.getReader()
    const chunks = []
    let total = 0
    try {
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        total += value.byteLength
        if (total > maxResponse) throw new Error('Tianai response too large')
        chunks.push(Buffer.from(value))
      }
    } finally {
      await reader.cancel().catch(() => {})
    }
    return JSON.parse(Buffer.concat(chunks).toString('utf8'))
  }
  return Object.freeze({
    // timeoutMs: the managed runtime's warm-up may wait longer than a
    // visitor's request (a cold JVM on a slow host), within its start budget.
    async generate(type = configured[0], { timeoutMs } = {}) {
      if (!configured.includes(type)) throw new TypeError('Invalid Tianai type')
      const result = await call('/generate', { type }, undefined, Number.isFinite(timeoutMs) ? Math.max(1, Math.min(timeoutMs, 60_000)) : 8000)
      const data = result?.data
      if (result?.code !== 200 || !validId(data?.id) || data.type !== type) throw new Error('Invalid Tianai challenge')
      // Only forward official display fields. Reject external image URLs.
      const publicData = {}
      for (const key of ['backgroundImage', 'templateImage']) {
        const value = data[key]
        if (value == null) continue
        if (typeof value !== 'string' || !/^data:image\/(png|jpeg|jpg|webp);base64,[A-Za-z0-9+/=]+$/.test(value)) throw new Error('Invalid Tianai image')
        publicData[key] = value
      }
      for (const key of ['backgroundImageWidth', 'backgroundImageHeight', 'templateImageWidth', 'templateImageHeight']) {
        if (data[key] == null) continue
        if (!Number.isInteger(data[key]) || data[key] < 0 || data[key] > 4096) throw new Error('Invalid Tianai dimensions')
        publicData[key] = data[key]
      }
      return { id: data.id, data: { ...publicData, id: data.id, type, ...(data.data == null ? {} : { data: data.data }) } }
    },
    async verify(id, proof) {
      if (!validId(id) || !proof || typeof proof !== 'object' || Array.isArray(proof)) return false
      const keys = ['bgImageWidth', 'bgImageHeight', 'templateImageWidth', 'templateImageHeight', 'startTime', 'stopTime', 'left', 'top', 'trackList', 'data']
      if (Object.keys(proof).some(key => !keys.includes(key))
        || (proof.trackList != null && (!Array.isArray(proof.trackList) || proof.trackList.length > 2048))) return false
      try {
        if (Buffer.byteLength(JSON.stringify(proof)) > 60 * 1024) return false
        return (await call('/verify', { id, data: proof }))?.ok === true
      } catch (e) {
        logFailure('captcha', 'tianai-unavailable', e)
        // Not a rejection: the caller must not mistake an outage for a wrong answer.
        if (e instanceof ProviderUnavailable) throw e
        throw new ProviderUnavailable('tianai', 'invalid-response')
      }
    },
    // Health: the service's own check, then one real generation and a
    // verification of it with a wrong proof (both answered without error).
    async probe({ signal } = {}) {
      if ((await call('/health', {}, signal))?.ok !== true) return { result: 'unavailable', code: 'health' }
      const generated = await call('/generate', { type: configured[0] }, signal)
      if (generated?.code !== 200 || !validId(generated?.data?.id)) return { result: 'unavailable', code: 'generate' }
      const verified = await call('/verify', { id: generated.data.id, data: { bgImageWidth: 1, bgImageHeight: 1, startTime: 0, stopTime: 1, trackList: [] } }, signal)
      return verified && typeof verified === 'object' && verified.ok !== true ? { result: 'ok' } : { result: 'unavailable', code: 'verify' }
    }
  })
}
