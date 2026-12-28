// SIMULATED verification services of the five commercial CAPTCHA vendors, for
// the vendor-login scenarios. The extension under test is the ordinary build
// and calls the vendors' real addresses over HTTPS; only the name resolution
// of the disposable host leads here, and its certificate authority is trusted
// by that host alone.
//
//   node vendor-server.js <port> <certificate> <key> <settings.json> [<address>]
//
// settings.json holds the throwaway credentials that the extension was given.
// Each service checks them, and answers a token once, as the vendor documents.
// The stand-in widgets (vendor-widgets.js) write into a token what became of
// the challenge: "right", "wrong" or "stale".
const { createHmac } = require('node:crypto')
const { readFileSync } = require('node:fs')
const https = require('node:https')

const [port, certificate, key, file, address = '0.0.0.0'] = process.argv.slice(2)
const settings = JSON.parse(readFileSync(file, 'utf8'))
const used = new Set()

// { outcome, action, cdata, hostname } of a token; outcome "invalid" for
// anything a widget did not make for this vendor, "used" for a second use.
function open(vendor, token) {
  let made
  try {
    made = JSON.parse(Buffer.from(String(token), 'base64url').toString('utf8'))
  } catch { return { outcome: 'invalid' } }
  if (made?.vendor !== vendor || !['right', 'wrong', 'stale'].includes(made.outcome)) return { outcome: 'invalid' }
  if (used.has(token)) return { ...made, outcome: 'used' }
  used.add(token)
  return made
}

const siteverify = (vendor, codes) => (req, body) => {
  const form = new URLSearchParams(body)
  const secret = settings[vendor.toUpperCase() + '_SECRET_KEY']
  if (form.get('secret') !== secret) return [vendor === 'turnstile' ? 400 : 200, { 'success': false, 'error-codes': ['invalid-input-secret'] }]
  const { outcome, action, cdata, hostname } = open(vendor, form.get('response'))
  if (outcome === 'right') return [200, { 'success': true, 'error-codes': [], 'challenge_ts': new Date().toISOString(), hostname, action, cdata }]
  return [200, { 'success': false, 'error-codes': [codes[outcome]] }]
}

const services = {
  'challenges.cloudflare.com': siteverify('turnstile', { invalid: 'invalid-input-response', wrong: 'invalid-input-response', stale: 'timeout-or-duplicate', used: 'timeout-or-duplicate' }),
  'api.hcaptcha.com': siteverify('hcaptcha', { invalid: 'invalid-input-response', wrong: 'invalid-input-response', stale: 'expired-input-response', used: 'already-seen-response' }),
  'recaptchaenterprise.googleapis.com': (req, body) => {
    if (req.headers['x-goog-api-key'] !== settings.RECAPTCHA_API_KEY) return [403, { error: { code: 403 } }]
    if (req.url !== '/v1/projects/' + settings.RECAPTCHA_PROJECT_ID + '/assessments') return [404, { error: { code: 404 } }]
    const { event } = JSON.parse(body)
    const { outcome, hostname } = open('recaptcha', event.token)
    if (outcome === 'right') return [200, { tokenProperties: { valid: true, hostname, action: '' }, riskAnalysis: { score: 0.9 } }]
    return [200, { tokenProperties: { valid: false, invalidReason: { stale: 'EXPIRED', used: 'DUPE' }[outcome] || 'MALFORMED' }, riskAnalysis: { score: 0 } }]
  },
  'gcaptcha4.geetest.com': (req, body) => {
    const form = new URLSearchParams(body)
    const lot = form.get('lot_number') || ''
    if (new URL(req.url, 'https://x').searchParams.get('captcha_id') !== settings.GEETEST_ID) return [200, { status: 'error', code: '-50101', msg: 'illegal captcha_id' }]
    if (form.get('sign_token') !== createHmac('sha256', settings.GEETEST_KEY).update(lot).digest('hex')) return [200, { status: 'error', code: '-50102', msg: 'illegal sign_token' }]
    const { outcome } = open('geetest', lot)
    if (outcome === 'right') return [200, { status: 'success', result: 'success', reason: '' }]
    if (outcome === 'wrong') return [200, { status: 'success', result: 'fail', reason: 'pass_token error' }]
    return [200, { status: 'error', code: outcome === 'invalid' ? '-50303' : '-50305', msg: outcome }]
  },
  'captcha.tencentcloudapi.com': (req, body) => {
    const answer = response => [200, { Response: { RequestId: 'simulated', ...response } }]
    const refused = (Code, Message) => answer({ Error: { Code, Message } })
    if (!String(req.headers.authorization).includes('Credential=' + settings.TENCENT_SECRET_ID + '/')) return refused('AuthFailure.SecretIdNotFound', 'unknown SecretId')
    if (req.headers['x-tc-action'] !== 'DescribeCaptchaResult') return refused('InvalidAction', 'unknown action')
    const asked = JSON.parse(body)
    if (asked.AppSecretKey !== settings.TENCENT_APP_SECRET || String(asked.CaptchaAppId) !== settings.TENCENT_APP_ID) return answer({ CaptchaCode: 100, CaptchaMsg: 'appid-secretkey-ticket mismatch' })
    const { outcome } = open('tencent', asked.Ticket)
    const code = { right: 1, wrong: 21, invalid: 15, stale: 8, used: 9 }[outcome]
    return answer({ CaptchaCode: code, CaptchaMsg: outcome, EvilLevel: 0 })
  }
}

https.createServer({ cert: readFileSync(certificate), key: readFileSync(key) }, (req, res) => {
  const name = String(req.headers.host).split(':')[0]
  let body = ''
  req.setEncoding('utf8')
  req.on('data', (chunk) => {
    body += chunk
  }).on('end', () => {
    let status = 404
    let answer = { error: 'no such service' }
    try {
      if (Object.hasOwn(services, name) && req.method === 'POST') [status, answer] = services[name](req, body)
    } catch (e) { [status, answer] = [400, { error: e.message }] }
    // Which service was asked and how it answered; no token and no key.
    console.log('%s %s %d %s', Object.hasOwn(services, name) ? name : 'unknown name', req.method === 'POST' ? 'POST' : 'other', status, JSON.stringify(answer).replace(/[^ -~]/g, '').slice(0, 120))
    res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(answer))
  })
}).listen(Number(port), address, () => console.log('SIMULATED vendor services on port ' + port))
