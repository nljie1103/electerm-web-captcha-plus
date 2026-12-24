import test from 'node:test'
import assert from 'node:assert/strict'
import { containerGateway, createIpSource, createIpWhitelist } from '../settings/ip-whitelist.js'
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

test('direct mode never takes a local proxy hop for the client', () => {
  const direct = { ENABLE_AUTH: '1', PLUS_LOGIN_IP_SOURCE: 'direct', ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '192.0.2.254,127.0.0.1,203.0.113.24' }
  const source = createIpSource(direct, { gateway: '192.0.2.254' })
  const whitelist = createIpWhitelist(direct, source)
  // Docker's published port connects from the container's gateway for every
  // client; a local Nginx without forwarding headers connects from loopback.
  for (const peer of ['192.0.2.254', '127.0.0.1', '127.0.0.53', '::1', '::ffff:127.0.0.1']) {
    assert.equal(source.resolve(req(peer)), null, peer)
    assert.equal(whitelist.matches(req(peer)), null, peer)
    assert.equal(source.diagnose(req(peer)).reason, 'local-proxy-peer', peer)
  }
  assert.equal(source.resolve(req('203.0.113.24')), '203.0.113.24')
  assert.equal(whitelist.matches(req('203.0.113.24')), '203.0.113.24')
  // Outside a container no address but loopback is a local hop.
  assert.equal(createIpSource(direct, { gateway: null }).resolve(req('192.0.2.254')), '192.0.2.254')
})

test('the container gateway comes from the default route, only inside a container', () => {
  const routes = 'Iface\tDestination\tGateway\tFlags\n'
    + 'eth0\t0013A8C0\t00000000\t0001\n'
    + 'eth0\t00000000\tFE0200C0\t0003\n'
  const fs = marker => ({ existsSync: path => path === marker, readFileSync: () => routes })
  assert.equal(containerGateway({ fs: fs('/.dockerenv') }), '192.0.2.254')
  assert.equal(containerGateway({ fs: fs('/run/.containerenv') }), '192.0.2.254')
  assert.equal(containerGateway({ fs: fs('/nowhere') }), null)
  const missing = { existsSync: () => true, readFileSync: () => {
    throw new Error('no proc')
  } }
  assert.equal(containerGateway({ fs: missing }), null)
})

test('a container gateway is trusted only with the private proxy proof', () => {
  const legacy = { ENABLE_AUTH: '1', PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '192.0.2.254' }
  const xff = { 'x-forwarded-for': '203.0.113.24' }
  const source = createIpSource(legacy, { gateway: '192.0.2.254' })
  assert.equal(source.resolve(req('192.0.2.254', xff)), null)
  assert.equal(source.diagnose(req('192.0.2.254', xff)).reason, 'proxy-proof-required')
  // Outside a container the legacy single-XFF mode is unchanged.
  assert.equal(createIpSource(legacy, { gateway: null }).resolve(req('192.0.2.254', xff)), '203.0.113.24')
  const managed = createIpSource({ ...legacy, PLUS_TRUSTED_PROXY_TOKEN: token }, { gateway: '192.0.2.254' })
  const proof = { 'x-electerm-client-ip': '203.0.113.24', 'x-electerm-proxy-token': token }
  assert.equal(managed.resolve(req('192.0.2.254', proof)), '203.0.113.24')
  assert.equal(managed.resolve(req('192.0.2.254', { ...proof, 'x-electerm-proxy-token': 'c'.repeat(64) })), null)
})

test('a resolved address that is a CDN\'s or a private one is told apart; the ranges are those of the repair', async () => {
  const { addressKind, cloudflareRanges } = await import('../settings/address-kind.js')
  const { readFileSync } = await import('node:fs')
  const python = /^CLOUDFLARE=.*?\(([\s\S]*?)\)\)$/m.exec(readFileSync(new URL('../scripts/proxy_config.py', import.meta.url), 'utf8'))[1]
  assert.deepEqual([...python.matchAll(/'([0-9a-f.:]+\/\d+)'/g)].map(m => m[1]), [...cloudflareRanges])
  for (const [ip, kind] of [...cloudflareRanges.map(range => [range.split('/')[0], 'cloudflare']), ['127.0.0.1', 'private'], ['::1', 'private'], ['198.51.100.7', 'public'], ['2001:db8::1', 'public'], [null, null], ['x', null]]) assert.equal(addressKind(ip), kind, String(ip))
})
