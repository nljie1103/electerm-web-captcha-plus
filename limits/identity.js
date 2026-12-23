// Request identity for the protection layer (docs/rate-limiting.md,
// "Identities"). The client address comes only from the host's trusted IP
// source (settings/ip-whitelist.js), never from a request header the client
// controls; this module only normalizes it.
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { isIP } from 'node:net'

// Eight 16-bit groups of a normalized IPv6 address.
function groups(ip) {
  const [head, tail = ''] = ip.includes('::') ? ip.split('::') : [ip, null]
  const left = head ? head.split(':') : []
  const right = tail === null ? [] : tail ? tail.split(':') : []
  const fill = tail === null ? [] : Array(8 - left.length - right.length).fill('0')
  return [...left, ...fill, ...right].map(part => parseInt(part, 16))
}

// The key that per-client limits use for an address: IPv4 addresses as they
// are, IPv6 addresses by their network prefix (default /64), so rotating
// addresses inside one assigned network does not create new budgets.
// IPv4-mapped IPv6 addresses arrive already converted to IPv4
// (normalizeIp). Anything else is the shared key 'unknown'.
export function clientKey(ip, prefix = 64) {
  if (typeof ip !== 'string' || ip.length > 45) return 'unknown'
  const family = isIP(ip)
  if (family === 4) return ip
  if (family !== 6) return 'unknown'
  let values
  try {
    values = groups(new URL('http://[' + ip + ']/').hostname.slice(1, -1))
  } catch { return 'unknown' }
  if (values.length !== 8 || values.some(v => !Number.isInteger(v))) return 'unknown'
  const bits = Math.min(128, Math.max(32, prefix))
  const masked = values.map((value, i) => {
    const keep = Math.min(16, Math.max(0, bits - i * 16))
    return keep === 16 ? value : keep === 0 ? 0 : value & (0xffff << (16 - keep)) & 0xffff
  })
  return masked.map(v => v.toString(16)).join(':') + '/' + bits
}

// Browser session identity: a server-issued cookie value of 64 hex digits
// whose second half authenticates the first under a per-process key. A
// value the server did not issue is not a session; a forged or copied
// format therefore never gets a budget of its own beyond what any new
// session gets, and per-client and global limits apply to every session.
export function createSessionKeys(secret = randomBytes(32)) {
  const mac = id => createHmac('sha256', secret).update('electerm-plus/session/v1:' + id).digest('hex').slice(0, 32)
  return {
    issue: () => {
      const id = randomBytes(16).toString('hex')
      return id + mac(id)
    },
    valid: (value) => {
      if (typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)) return false
      const expected = Buffer.from(mac(value.slice(0, 32)))
      return timingSafeEqual(expected, Buffer.from(value.slice(32)))
    }
  }
}
