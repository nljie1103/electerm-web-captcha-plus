import { BlockList, isIP } from 'node:net'
import { timingSafeEqual } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'

// Canonicalize mapped IPv4 addresses as IPv4. No ports, zones or hostnames.
export function normalizeIp(value) {
  if (typeof value !== 'string' || value.includes('%')) return null
  const family = isIP(value)
  if (family === 4) return value
  if (family !== 6) return null
  const ip = new URL('http://[' + value + ']/').hostname.slice(1, -1)
  const mapped = /^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/.exec(ip)
  if (mapped) {
    const a = parseInt(mapped[1], 16)
    const b = parseInt(mapped[2], 16)
    return [a >> 8, a & 255, b >> 8, b & 255].join('.')
  }
  return ip
}

export function parseWhitelist(value = '') {
  if (typeof value !== 'string' || value.length > 4096) throw new TypeError('Invalid IP whitelist')
  if (!value.trim()) return []
  const entries = value.split(',').map(item => item.trim())
  if (entries.length > 128 || entries.some(item => !item)) throw new TypeError('Invalid IP whitelist')
  const seen = new Set()
  return entries.map((item) => {
    const [address, prefix, ...extra] = item.split('/')
    const ip = normalizeIp(address)
    if (!ip || extra.length) throw new TypeError('Invalid IP whitelist address')
    const family = isIP(ip)
    const bits = family === 4 ? 32 : 128
    // Mapped IPv6 literals are accepted as individual IPv4 addresses only.
    if (prefix !== undefined && (isIP(address) !== family || !/^[0-9]{1,3}$/.test(prefix) || Number(prefix) < 1 || Number(prefix) > bits)) throw new TypeError('Invalid IP whitelist prefix')
    const length = prefix === undefined ? bits : Number(prefix)
    const key = ip + '/' + length
    if (seen.has(key)) throw new TypeError('Duplicate IP whitelist address')
    seen.add(key)
    return { ip, family, length }
  })
}

const forwarded = ['forwarded', 'x-forwarded-for', 'x-real-ip', 'cf-connecting-ip', 'true-client-ip', 'x-electerm-client-ip', 'x-electerm-proxy-token']

// The container's default IPv4 gateway, read from the kernel routing table.
// Docker's port publishing connects from that address for every client.
export function containerGateway({ fs = { existsSync, readFileSync } } = {}) {
  if (!fs.existsSync('/.dockerenv') && !fs.existsSync('/run/.containerenv')) return null
  try {
    for (const line of fs.readFileSync('/proc/net/route', 'utf8').split('\n').slice(1)) {
      const [, destination, gateway] = line.trim().split(/\s+/)
      if (destination !== '00000000' || !/^[0-9A-F]{8}$/i.test(gateway || '') || gateway === '00000000') continue
      // Little-endian hexadecimal, as the kernel prints it.
      return [6, 4, 2, 0].map(i => parseInt(gateway.slice(i, i + 2), 16)).join('.')
    }
  } catch {
    // No routing table: no gateway to exclude.
  }
  return null
}

// In direct mode the peer must be the client itself. A loopback peer, or the
// container's gateway, is a local hop that every client would share.
function localHop(ip, gateway) {
  return ip === '::1' || ip.startsWith('127.') || ip === gateway
}

// Host-only trust boundary. A web setting must never make a proxy trusted.
export function createIpSource(env, { gateway = containerGateway() } = {}) {
  const mode = env.PLUS_LOGIN_IP_SOURCE || 'disabled'
  if (!['disabled', 'direct', 'trusted-proxy'].includes(mode)) throw new TypeError('Invalid login IP source')
  const proxies = new Set()
  const token = env.PLUS_TRUSTED_PROXY_TOKEN || ''
  if (token && (typeof token !== 'string' || !/^[a-f0-9]{64}$/.test(token))) throw new TypeError('Invalid trusted proxy token')
  const header = (req, name) => {
    if (!Array.isArray(req.rawHeaders)) return null
    const values = []
    for (let i = 0; i < req.rawHeaders.length; i += 2) if (req.rawHeaders[i].toLowerCase() === name)values.push(req.rawHeaders[i + 1])
    return values.length === 1 && values[0] === req.headers?.[name] ? values[0] : null
  }
  if (mode === 'trusted-proxy') {
    const values = String(env.PLUS_TRUSTED_PROXY_IPS || '').split(',').map(v => v.trim())
    if (values.length > 32 || values.some(v => !normalizeIp(v))) throw new TypeError('Trusted proxies require exact IP addresses')
    for (const value of values) proxies.add(normalizeIp(value))
  }
  const resolve = (req) => {
    const peer = normalizeIp(req.socket?.remoteAddress)
    if (!peer || mode === 'disabled') return null
    if (mode === 'direct') {
      // Unexpected forwarding headers are evidence of a different topology.
      if (forwarded.some(name => Object.hasOwn(req.headers || {}, name))) return null
      return localHop(peer, gateway) ? null : peer
    }
    if (!proxies.has(peer)) return null
    // Docker's published port connects from the container's gateway for
    // every local process, so that peer alone proves nothing: it must also
    // carry the private proof.
    if (!token && peer === gateway) return null
    // A managed proxy proves its identity with a private header and
    // overwrites a dedicated address header. Legacy manual setup uses XFF.
    if (token) {
      const proof = header(req, 'x-electerm-proxy-token')
      if (typeof proof !== 'string' || !/^[a-f0-9]{64}$/.test(proof) || !timingSafeEqual(Buffer.from(proof), Buffer.from(token))) return null
    }
    const ip = normalizeIp(header(req, token ? 'x-electerm-client-ip' : 'x-forwarded-for'))
    if (!ip || proxies.has(ip)) return null
    return ip
  }
  const diagnose = (req) => {
    const peer = normalizeIp(req.socket?.remoteAddress)
    return { peer, authenticatedProxy: !!token, reason: resolve(req) ? 'verified' : mode === 'disabled' ? 'disabled' : mode === 'direct' ? (peer && localHop(peer, gateway) ? 'local-proxy-peer' : 'unexpected-forwarding') : !proxies.has(peer) ? 'untrusted-peer' : token ? 'proxy-proof-missing' : peer === gateway ? 'proxy-proof-required' : 'invalid-forwarding' }
  }
  return { mode, resolve, diagnose }
}

export function createIpWhitelist(env, source = createIpSource(env)) {
  const flag = env.ENABLE_IP_WHITELIST || '0'
  if (!['0', '1', 'false', 'true'].includes(flag)) throw new TypeError('Invalid IP whitelist flag')
  const enabled = ['1', 'true'].includes(flag)
  const entries = parseWhitelist(env.IP_WHITELIST)
  if (enabled && (!entries.length || !env.ENABLE_AUTH || source.mode === 'disabled')) throw new TypeError('IP whitelist requires authentication, entries and a trusted IP source')
  const lists = { 4: new BlockList(), 6: new BlockList() }
  for (const { ip, family, length } of entries) lists[family].addSubnet(ip, length, family === 4 ? 'ipv4' : 'ipv6')
  // An address this source verified earlier, never one from a request as is.
  const includes = (ip) => {
    const family = isIP(ip || '')
    return enabled && !!family && lists[family].check(ip, family === 4 ? 'ipv4' : 'ipv6')
  }
  const matches = (req) => {
    const ip = enabled ? source.resolve(req) : null
    return includes(ip) ? ip : null
  }
  return { enabled, matches, includes }
}
