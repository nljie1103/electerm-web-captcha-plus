import { readFileSync } from 'node:fs'

const repo = 'nljie1103/electerm-web-captcha-plus'
export const releasePage = 'https://github.com/' + repo + '/releases'
const endpoint = 'https://api.github.com/repos/' + repo + '/releases/latest'
export const currentVersion = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8')).version
const parse = value => typeof value === 'string' && /^v?(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})$/.test(value) ? value.replace(/^v/, '').split('.').map(Number) : null
export function newerVersion(candidate, current = currentVersion) {
  const a = parse(candidate), b = parse(current)
  if (!a || !b) return false
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i]
  return false
}
export function stableRelease(value) {
  if (!value || value.draft !== false || value.prerelease !== false || !parse(value.tag_name) || !value.tag_name.startsWith('v')) return null
  return { version: value.tag_name.slice(1), tag: value.tag_name, url: releasePage + '/tag/' + value.tag_name }
}
export function createReleaseChecker({ fetchRelease = fetch, now = Date.now, ttl = 60000 } = {}) {
  let cache, expires = 0, pending
  return async function check() {
    if (cache && now() < expires) return cache
    if (pending) return pending
    pending = (async () => {
      const response = await fetchRelease(endpoint, { headers: { 'Accept': 'application/vnd.github+json', 'User-Agent': 'Electerm-Web-CAPTCHA-Plus' }, redirect: 'error', signal: AbortSignal.timeout(8000) })
      let latest = null
      if (response.status !== 404) {
        if (!response.ok) throw new Error('release-unavailable')
        latest = stableRelease(await response.json())
      }
      cache = { currentVersion, latest, updateAvailable: !!latest && newerVersion(latest.version) }
      expires = now() + ttl
      return cache
    })()
    try {
      return await pending
    } finally { pending = null }
  }
}
