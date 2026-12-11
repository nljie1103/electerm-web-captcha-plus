import test from 'node:test'
import assert from 'node:assert/strict'
import { createIpSource, createIpWhitelist } from '../settings/ip-whitelist.js'
const token = 'a'.repeat(64)
const env = { ENABLE_AUTH: '1', PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '127.0.0.1', PLUS_TRUSTED_PROXY_TOKEN: token, ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '203.0.113.24' }
function req(peer = '127.0.0.1', headers = {}) {
  return { socket: { remoteAddress: peer }, headers, rawHeaders: Object.entries(headers).flat() }
}
test('authenticated proxy resolves only exactly one private proof and address', () => {
  const source = createIpSource(env)
  const whitelist = createIpWhitelist(env, source)
  const trusted = { 'x-electerm-client-ip': '203.0.113.24', 'x-electerm-proxy-token': token, 'x-forwarded-for': '198.51.100.99' }
  assert.equal(source.resolve(req('::ffff:127.0.0.1', trusted)), '203.0.113.24')
  assert.equal(whitelist.matches(req('127.0.0.1', trusted)), '203.0.113.24')
  assert.equal(whitelist.matches(req('127.0.0.1', { ...trusted, 'x-electerm-client-ip': '198.51.100.99' })), null)
  assert.equal(source.resolve(req('198.51.100.12', trusted)), null)
  assert.equal(source.resolve(req('127.0.0.1', { 'x-forwarded-for': '203.0.113.24' })), null)
  assert.equal(source.resolve(req('127.0.0.1', { ...trusted, 'x-electerm-proxy-token': 'b'.repeat(64) })), null)
  for (const key of ['x-electerm-client-ip', 'x-electerm-proxy-token']) {
    const duplicate = req('127.0.0.1', trusted)
    duplicate.rawHeaders.push(key, trusted[key])
    assert.equal(source.resolve(duplicate), null)
  }
  assert.equal(source.resolve(req('127.0.0.1', { ...trusted, 'x-electerm-client-ip': '127.0.0.1' })), null)
  assert.equal(source.resolve(req('127.0.0.1', { ...trusted, 'x-electerm-client-ip': '203.0.113.24, 198.51.100.99' })), null)
  assert.equal(JSON.stringify(source.diagnose(req('127.0.0.1', trusted))).includes(token), false)
  assert.equal(source.diagnose(req('127.0.0.1', trusted)).reason, 'verified')
  assert.equal(source.diagnose(req()).reason, 'proxy-proof-missing')
})
test('legacy direct and overwritten single XFF modes remain fail closed', () => {
  assert.equal(createIpSource({}).resolve(req()), null)
  assert.equal(createIpSource({ PLUS_LOGIN_IP_SOURCE: 'direct' }).resolve(req('203.0.113.24')), '203.0.113.24')
  assert.equal(createIpSource({ PLUS_LOGIN_IP_SOURCE: 'direct' }).resolve(req('203.0.113.24', { 'x-forwarded-for': '203.0.113.24' })), null)
  const source = createIpSource({ ...env, PLUS_TRUSTED_PROXY_TOKEN: '' })
  assert.equal(source.resolve(req('127.0.0.1', { 'x-forwarded-for': '203.0.113.24' })), '203.0.113.24')
  assert.equal(source.resolve(req('127.0.0.1', { 'x-forwarded-for': '203.0.113.24, 198.51.100.99' })), null)
})
