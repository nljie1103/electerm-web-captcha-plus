// The script the host loads as the login form (form.js, served by the host
// without caching or compression). It is kept to the few lines that must
// run first: ask for the challenge at once, open connections to the vendors
// that challenge names, and load the form itself (client/form-*.js, cached
// by content hash) at the same time instead of one after the other.
import { fetchChallenge, vendorOrigins } from './early.js'

const early = fetchChallenge(new URL('challenge', import.meta.url))
early.then(({ data }) => {
  for (const { href, cors } of vendorOrigins(data)) {
    document.head.append(Object.assign(document.createElement('link'), { rel: 'preconnect', href, ...(cors ? { crossOrigin: 'anonymous' } : {}) }))
  }
}, () => {})
const form = await import('../form.jsx')
export const createForm = host => form.createForm(host, early)
