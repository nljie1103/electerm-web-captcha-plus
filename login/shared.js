// Helpers shared by the login engine modules.
import { randomBytes, timingSafeEqual } from 'node:crypto'

export const minute = 60_000
// Upper bound for every in-memory map of challenges or pending sign-ins.
export const maxEntries = 1024
export const token = () => randomBytes(32).toString('hex')

export function flag(value) {
  if (value === undefined || value === '' || value === '0' || value === 'false') return false
  if (value === '1' || value === 'true') return true
  throw new Error('MFA flags must be 0, 1, false or true')
}
export function equal(a, b) {
  return typeof b === 'string' && a.length === b.length
    && Buffer.byteLength(b) === a.length && timingSafeEqual(Buffer.from(a), Buffer.from(b))
}
export function clean(map, now) {
  for (const [id, value] of map) if (value.expires <= now) map.delete(id)
}
export function bound(entry, req, now) {
  return entry && entry.expires > now && entry.ip === req.socket.remoteAddress && entry.origin === req.headers.origin
}
