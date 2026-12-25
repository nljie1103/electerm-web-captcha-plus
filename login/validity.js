// How long a verified CAPTCHA counts (CAPTCHA_VALIDITY_SECONDS), one rule for
// every provider. This is the life of this server's own record, not of a
// vendor's token: a token is checked once, within its own lifetime, and is
// never kept.
//
// The minimum leaves time to type a password after a CAPTCHA; the maximum is
// the longest a browser left alone may go on being trusted as "just
// verified". Neither can be exceeded, whatever a stored value says.
import { validity } from '../settings/schema.js'

export function validitySeconds(env) {
  const value = env.CAPTCHA_VALIDITY_SECONDS
  if (value === undefined || value === '') return validity.default
  if (typeof value !== 'string' || !/^[0-9]{1,4}$/.test(value) || +value < validity.min || +value > validity.max) {
    throw new TypeError('CAPTCHA_VALIDITY_SECONDS must be a whole number of seconds from ' + validity.min + ' to ' + validity.max)
  }
  return +value
}

export const validityMs = env => validitySeconds(env) * 1000
