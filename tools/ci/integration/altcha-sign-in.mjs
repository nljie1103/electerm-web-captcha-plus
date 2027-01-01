// node altcha-sign-in.mjs <base-url> <installed extension>
// Signs in where ALTCHA guards the sign-in, as an API client does: asks for the
// challenge, does its proof of work with the extension's own library, and
// sends it with the password (SIGN_IN_PASSWORD). Exit 0 when a session was
// issued and the console's page opens with it.
import { createRequire } from 'node:module'
import { join } from 'node:path'

const [base, extension] = process.argv.slice(2)
const load = async name => import('file://' + createRequire(join(extension, 'package.json')).resolve(name))
const { solveChallenge } = await load('altcha-lib')
const { deriveKey } = await load('altcha-lib/algorithms/pbkdf2')
let cookies = ''
const post = async (path, body) => {
  const response = await fetch(base + path, { method: 'POST', headers: { 'Origin': base, 'Content-Type': 'application/json', 'Cookie': cookies }, body: JSON.stringify(body) })
  cookies = [cookies, ...response.headers.getSetCookie().map(line => line.split(';')[0])].filter(Boolean).join('; ')
  return { status: response.status, wait: Number(response.headers.get('retry-after')) || 1, body: await response.json().catch(() => ({})) }
}
// Asked for too often within a second: later, as the sign-in page does.
let asked = await post('/api/login/challenge', {})
for (let i = 0; i < 3 && asked.status === 429; i++) {
  await new Promise(resolve => setTimeout(resolve, asked.wait * 1000))
  asked = await post('/api/login/challenge', {})
}
const challenge = asked.body
if (challenge.type !== 'altcha') throw new Error(`the sign-in answered ${asked.status} and asks for ${challenge.type || JSON.stringify(challenge)}`)
const solution = await solveChallenge({ challenge: challenge.challenge, deriveKey })
const payload = Buffer.from(JSON.stringify({ challenge: challenge.challenge, solution })).toString('base64')
const answer = await post('/api/login', { password: process.env.SIGN_IN_PASSWORD, captchaId: challenge.id, captchaAnswer: { payload } })
if (answer.status !== 200) throw new Error('the sign-in answered ' + answer.status)
const page = await fetch(base + '/captcha-settings/', { headers: { Cookie: cookies } })
if (page.status !== 200) throw new Error('the console answered ' + page.status)
console.log('ok   signed in with ALTCHA')
