// The console's view of the login hostnames: the server's report
// (captcha/hostnames.js) beside the name this console is open on. That name
// is the one in the visitor's own address bar, the same the sign-in page
// sends as its Origin. What reaches the server as Host is what the last proxy
// wrote, often 127.0.0.1, and forwarded headers are anybody's claim, so the
// server says nothing about it. Display only: it decides no sign-in, and a
// name that is listed is not one the vendor has confirmed.
const label = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/

/** A browser's location.hostname in the spelling of the lists: no trailing
 * dot. Null where there is none (a page without an address). */
export function browserHostname(location) {
  const name = String(location?.hostname || '').toLowerCase().replace(/\.$/, '')
  return name || null
}

/**
 * { current, canonical, providers: { id: { ...report, state } } }. state:
 * 'expected' (current is on the provider's list), 'unauthorized' (it is not)
 * or 'unknown' (no list, or no name that could be on one, such as an IPv6
 * address), as captcha/hostnames.js hostnameState decides for a sign-in.
 */
export function hostnameView(report, current) {
  const comparable = !!current && current.length <= 253 && current.split('.').every(part => label.test(part))
  const providers = Object.fromEntries(Object.entries(report?.providers || {}).map(([id, row]) => {
    const state = !row.expected.length || !comparable ? 'unknown' : row.expected.some(({ name }) => name === current) ? 'expected' : 'unauthorized'
    return [id, { ...row, state }]
  }))
  return { current: current || null, canonical: report?.canonical || null, providers }
}
