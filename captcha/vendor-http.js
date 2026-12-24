// Requests from this server to the commercial CAPTCHA verification APIs.
//
// Connections are reused (keep-alive) and one may be opened ahead of time
// while a visitor solves a challenge, because DNS, TCP and TLS cost several
// round trips before the first byte of a verification can leave. Only
// connections are shared; every token is sent once, in its own request, and
// its answer is never cached or reused.
//
// A token is single-use, so a request that may have reached the vendor is
// not repeated unless the vendor documents an idempotency key for it
// (Turnstile). One that failed before it was sent is safe to send again. At
// most one repetition, within the caller's own deadline.
import https from 'node:https'
import { setTimeout as pause } from 'node:timers/promises'

// Idle connections are closed before common server limits (60 s and more).
const idleMs = 45_000
const retryMs = 200
const maxBody = 256 * 1024

class VendorAgent extends https.Agent {
  // Origin -> a connection opened by warm() that no request uses yet.
  #ready = new Map()
  // Connections whose TLS handshake finished: a request written to one of
  // them counts as sent.
  secured = new WeakSet()

  constructor() {
    // Above the per-provider verification ceiling (limits/catalog.js, 16)
    // plus the health monitor's probes, so the agent itself never queues.
    super({ keepAlive: true, maxSockets: 20, maxFreeSockets: 2, timeout: idleMs })
  }

  createConnection(options, callback) {
    const key = options.host + ':' + options.port
    const ready = this.#ready.get(key)
    if (ready) {
      this.#ready.delete(key)
      if (!ready.destroyed && ready.writable) return ready.ref()
    }
    const socket = super.createConnection(options, callback)
    socket.once('secureConnect', () => this.secured.add(socket))
    return socket
  }

  // One connection per origin, and none while an idle one is available.
  warm(origin) {
    const { hostname: host, port: explicit } = new URL(origin)
    const port = Number(explicit) || 443
    const key = host + ':' + port
    const idle = Object.entries(this.freeSockets).some(([name, sockets]) => name.startsWith(key + ':') && sockets.some(socket => !socket.destroyed))
    if (idle || this.#ready.has(key)) return
    const options = { ...this.options, host, port, servername: host }
    options._agentKey = this.getName(options)
    const socket = this.createConnection(options)
    this.#ready.set(key, socket)
    const forget = () => {
      if (this.#ready.get(key) === socket) this.#ready.delete(key)
    }
    socket.unref()
    // A failure here is not an answer about the vendor: the verification
    // opens its own connection.
    socket.on('error', forget).once('close', forget).setTimeout(idleMs, () => {
      if (this.#ready.get(key) === socket) socket.destroy()
    })
  }

  closeIdle() {
    for (const socket of this.#ready.values()) socket.destroy()
    this.#ready.clear()
    this.destroy()
  }
}

export const vendorAgent = new VendorAgent()

function send(url, { method, headers, body, signal }) {
  return new Promise((resolve, reject) => {
    let sent = false
    const fail = error => reject(Object.assign(error, { sent }))
    const payload = body === undefined ? undefined : String(body)
    const request = https.request(url, {
      method,
      signal,
      agent: vendorAgent,
      headers: {
        Accept: 'application/json',
        ...(body instanceof URLSearchParams ? { 'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8' } : {}),
        ...headers,
        ...(payload === undefined ? {} : { 'Content-Length': Buffer.byteLength(payload) })
      }
    })
    request.on('socket', (socket) => {
      if (request.reusedSocket || vendorAgent.secured.has(socket)) sent = true
      else {
        socket.once('secureConnect', () => {
          sent = true
        })
      }
    })
    request.on('error', fail)
    request.on('response', (response) => {
      const chunks = []
      let size = 0
      response.on('data', (chunk) => {
        size += chunk.length
        if (size > maxBody) request.destroy(new Error('Vendor response too large'))
        else chunks.push(chunk)
      })
      response.on('error', fail)
      response.on('end', () => {
        const status = response.statusCode
        // Like fetch with redirect: 'error'; a token never follows a redirect.
        if (status >= 300 && status < 400) return fail(new Error('Unexpected vendor redirect'))
        const text = Buffer.concat(chunks).toString('utf8')
        resolve({ ok: status >= 200 && status < 300, status, json: async () => JSON.parse(text) })
      })
    })
    request.end(payload)
  })
}

// An administrator who sends Node's own traffic through a proxy
// (NODE_USE_ENV_PROXY) keeps that: fetch honours it, this agent does not.
const proxied = () => process.env.NODE_USE_ENV_PROXY === '1' || [...process.execArgv, ...(process.env.NODE_OPTIONS || '').split(/\s+/)].includes('--use-env-proxy')

/**
 * The part of fetch the adapters use: resolves to { ok, status, json() } and
 * rejects when there is no answer. `idempotent`: the request carries the
 * vendor's idempotency key and may be repeated after it was sent.
 */
export async function vendorRequest(url, { idempotent = false, redirect = 'error', ...options } = {}) {
  if (proxied()) return globalThis.fetch(url, { redirect, ...options })
  try {
    return await send(url, options)
  } catch (error) {
    if (options.signal?.aborted || (error.sent && !idempotent)) throw error
    await pause(retryMs, undefined, { signal: options.signal })
    return send(url, options)
  }
}

vendorRequest.proxied = proxied

/** Open a connection to a vendor's API in advance; never fails, never waits. */
vendorRequest.warm = (origin) => {
  if (!proxied()) vendorAgent.warm(origin)
}
