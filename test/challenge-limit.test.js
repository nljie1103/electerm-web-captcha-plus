import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { createExtension } from '../index.js'

// F1 regression: behind a reverse proxy every visitor shares the TCP peer
// 127.0.0.1. CAPTCHA issuance limits must use the verified client address.
const token = randomBytes(32).toString('hex')
const proxied = {
  ENABLE_AUTH: '1',
  SERVER_PASS: 'fixture-password',
  PLUS_LOGIN_IP_SOURCE: 'trusted-proxy',
  PLUS_TRUSTED_PROXY_IPS: '127.0.0.1',
  PLUS_TRUSTED_PROXY_TOKEN: token,
  // An external Tianai endpoint keeps the embedded Java service from starting.
  TIANAI_URL: 'http://127.0.0.1:1',
  TIANAI_TOKEN: 'unused'
}
const character = async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'data:,' } })
const turnstile = { publicConfig: { sitekey: 'fixture' }, verify: async () => true }

function request(headers, peer = '127.0.0.1') {
  const all = { origin: 'https://electerm.example', ...headers }
  return { body: { browser: true }, headers: all, rawHeaders: Object.entries(all).flat(), socket: { remoteAddress: peer } }
}
const viaProxy = visitor => request({ 'x-electerm-client-ip': visitor, 'x-electerm-proxy-token': token })
function response() {
  const res = { code: 200, headers: {} }
  res.set = (key, value) => {
    if (typeof key === 'string') res.headers[key] = value
    return res
  }
  res.status = (code) => {
    res.code = code
    return res
  }
  res.json = () => res
  res.sendStatus = (code) => {
    res.code = code
    return res
  }
  res.cookie = () => res
  return res
}
async function challenge(login, req) {
  const res = response()
  await login.challenge(req, res)
  return res
}

test('verified visitors behind a trusted proxy have separate issuance limits', async () => {
  const { login } = createExtension({ ...proxied, CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  for (let i = 1; i <= 8; i++) assert.equal((await challenge(login, viaProxy('198.51.100.' + i))).code, 200)
  const administrator = await challenge(login, viaProxy('203.0.113.5'))
  assert.equal(administrator.code, 200, 'another verified visitor must not inherit the shared peer bucket')
})

test('one verified visitor is still limited to eight new challenges a minute', async () => {
  const { login } = createExtension({ ...proxied, CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  for (let i = 0; i < 8; i++) assert.equal((await challenge(login, viaProxy('198.51.100.7'))).code, 200)
  const ninth = await challenge(login, viaProxy('198.51.100.7'))
  assert.equal(ninth.code, 429)
  assert.equal(ninth.headers['Retry-After'], '60')
  assert.equal((await challenge(login, viaProxy('198.51.100.8'))).code, 200)
})

test('a forged client address without the proxy proof shares the peer bucket', async () => {
  const { login } = createExtension({ ...proxied, CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  for (let i = 1; i <= 8; i++) {
    const forged = request({ 'x-electerm-client-ip': '198.51.100.' + i, 'x-electerm-proxy-token': '0'.repeat(64) })
    assert.equal((await challenge(login, forged)).code, 200)
  }
  const forged = request({ 'x-electerm-client-ip': '198.51.100.99', 'x-electerm-proxy-token': '0'.repeat(64) })
  assert.equal((await challenge(login, forged)).code, 429)
})

test('cloud-only challenges do not consume the local rendering budget', async () => {
  const { login } = createExtension({ ...proxied, CAPTCHA_TYPE: 'turnstile' }, { cloudProvider: turnstile })
  for (let i = 0; i < 70; i++) {
    const visitor = '198.51.' + (100 + Math.floor(i / 250)) + '.' + (1 + i % 250)
    assert.equal((await challenge(login, viaProxy(visitor))).code, 200, 'visitor ' + i)
  }
})

test('rendered challenges keep a global budget of sixty a minute', async () => {
  const { login } = createExtension({ ...proxied, CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  for (let i = 1; i <= 60; i++) assert.equal((await challenge(login, viaProxy('198.51.100.' + i))).code, 200)
  assert.equal((await challenge(login, viaProxy('198.51.100.61'))).code, 429)
})
