// Every request of the console to its API. A session that ended, a password
// that is asked for on entry and one that is asked for before a single kind
// of operation are handled here once, not in each section.
//
//   401  the Electerm session is over: back to the sign-in page;
//   403  console-password-required: the gate again (settings/console/gate.jsx);
//   403  password-verification-required: ask once, then repeat the request.
const json = async (response) => {
  try {
    return await response.clone().json()
  } catch { return null }
}

export function createClient({ onSessionEnd, onGate, askPassword, request = fetch }) {
  return async function call(path, { method = 'GET', body, ...options } = {}) {
    const send = () => request(path, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      ...(method === 'GET' ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body ?? {}) }),
      ...options
    })
    let response = await send()
    if (response.status === 403 && (await json(response))?.error === 'password-verification-required' && await askPassword()) response = await send()
    if (response.status === 401) {
      // A refused CAPTCHA proof answers 401 as well, with a code of its own.
      const error = (await json(response))?.error
      if (!error || error === 'session-required') onSessionEnd()
    } else if (response.status === 403 && (await json(response))?.error === 'console-password-required') onGate()
    return response
  }
}

/** Give the password for this Electerm session. '' or the reason it failed. */
export async function verifyPassword(password, request = fetch) {
  try {
    const response = await request('api/session', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) })
    if (response.ok) return { access: await response.json() }
    const error = (await json(response))?.error
    if (response.status === 401) return { error: 'session-ended' }
    return { error: error || 'request-failed', retryAfter: Number(response.headers.get('Retry-After')) || 0 }
  } catch { return { error: 'request-failed' } }
}
