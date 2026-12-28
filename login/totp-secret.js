// Apart from totp.js and without a package: the security store needs it also
// where only the extension's own files are (a backup checked in a container).
const longest = 4096
/**
 * An authenticator secret in one form: upper case, without padding. Empty for
 * anything longer than a secret can be, before it is looked at.
 */
export function canonicalSecret(value) {
  if (typeof value !== 'string' || value.length > longest) return ''
  let end = value.length
  while (end > 0 && value[end - 1] === '=') end--
  return value.slice(0, end).toUpperCase()
}
