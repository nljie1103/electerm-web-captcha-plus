// Comparing a password with the one Electerm Web has (SERVER_PASS).
//
// Passwords are compared in blocks of one size, with their length in front:
// the time says neither how long the right one is nor where a wrong one
// differs. Nothing is derived from a password or kept beyond the one the host
// already holds.
import { timingSafeEqual } from 'node:crypto'

const longest = 4096
const block = 4 + 3 * longest
function blockOf(value) {
  const bytes = Buffer.alloc(block)
  bytes.writeUInt32BE(Buffer.byteLength(value))
  bytes.write(value, 4)
  return bytes
}

/** A function that says whether a supplied value is this password. */
export function passwordCheck(password) {
  const expected = blockOf(password)
  return supplied => typeof supplied === 'string' && supplied.length <= longest && timingSafeEqual(expected, blockOf(supplied))
}
