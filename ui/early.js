// The part of the login form that runs before it is loaded (entry.js). Small
// on purpose and self-contained: anything shared with the form would become
// one more file to download first.

// The connections a vendor's own documentation says its SDK needs. Only for
// providers in the visitor's challenge, never for one that is not enabled.
const origins = {
  turnstile: () => ['https://challenges.cloudflare.com'],
  hcaptcha: () => ['https://js.hcaptcha.com'],
  recaptcha: () => ['https://www.google.com', ['https://www.gstatic.com', true]],
  tencent: part => [part.tencentRegion === 'intl' ? 'https://ca.turing.captcha.qcloud.com' : 'https://turing.captcha.qcloud.com'],
  geetest: () => ['https://static.geetest.com']
}

// [{ href, cors }] for the commercial widgets a challenge will show.
export function vendorOrigins(challenge) {
  const parts = challenge?.type === 'multiple' ? challenge.challenges : [challenge]
  return (Array.isArray(parts) ? parts : [])
    .filter(part => part && !part.fallback && Object.hasOwn(origins, part.type))
    .flatMap(part => origins[part.type](part))
    .map(origin => Array.isArray(origin) ? { href: origin[0], cors: origin[1] } : { href: origin, cors: false })
}

// The first challenge request, as form.jsx sends it for every later one; the
// answer has the shape of ui/request.js. Deadline: request.js, challenge.
export async function fetchChallenge(url, timeoutMs = 30_000) {
  const response = await fetch(url, {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: '{"browser":true,"refresh":true}',
    signal: AbortSignal.timeout(timeoutMs)
  })
  const data = await response.json().catch(() => null)
  const seconds = Number(response.headers.get('Retry-After'))
  return { status: response.status, ok: response.ok, data, retryAfter: seconds > 0 ? seconds : null }
}
