// Every request of the login form has a deadline, so a stalled network ends
// in an error the visitor can act on, never in an endless loading state.
// Nothing here repeats a request: answers and receipts are single-use.
export const deadlines = Object.freeze({
  // Issuing a challenge: the server's own work is bounded to a few seconds.
  challenge: 30_000,
  // One part on demand: Tianai may have to start its service first (45 s).
  part: 60_000,
  // Checking a proof: the server gives a provider 8 seconds.
  verify: 30_000,
  // Sign-in may wait for the mail server.
  login: 60_000
})

/**
 * POST JSON and read the whole answer within `timeoutMs`:
 * { status, ok, data, retryAfter } with data null when it is not JSON and
 * retryAfter in seconds or null. Rejects on a network failure; error.name is
 * 'TimeoutError' after the deadline and 'AbortError' when `signal` aborted.
 */
export async function postJson(url, body, { timeoutMs, signal, request = fetch } = {}) {
  const controller = new AbortController()
  const abort = () => controller.abort(signal.reason)
  let timer
  // The race also covers a transport that ignores the signal (the console's
  // isolated provider test).
  const stopped = new Promise((_resolve, reject) => {
    controller.signal.addEventListener('abort', () => reject(controller.signal.reason), { once: true })
    timer = setTimeout(() => controller.abort(new DOMException('No answer in time', 'TimeoutError')), timeoutMs)
  })
  signal?.addEventListener('abort', abort, { once: true })
  if (signal?.aborted) abort()
  const answer = async () => {
    const response = await request(url, {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: controller.signal
    })
    return readAnswer(response)
  }
  try {
    return await Promise.race([answer(), stopped])
  } finally {
    clearTimeout(timer)
    signal?.removeEventListener('abort', abort)
    stopped.catch(() => {})
  }
}

export async function readAnswer(response) {
  const data = await response.json().catch(() => null)
  const seconds = Number(response.headers.get('Retry-After'))
  return { status: response.status, ok: response.ok, data, retryAfter: seconds > 0 ? seconds : null }
}
