// Where this deployment really lives, and whether the local Tianai provider
// may run there (the same rules as scripts/manager/environment.py).
//
// BaoTa (BT Panel) resets the owner and mode of some directory trees on its
// own schedule (class/jobs.py files_set_mode(): chown -R, chmod -R 600). A Java
// runtime inside such a tree loses its execute bit at the next run, so Tianai
// is not supported there even while its permissions still pass. CAPTCHA Plus
// itself and the remote providers are unaffected.
//
// States: supported, protected_environment, unknown. An unknown environment
// is never treated as safe.
//
// Docker: the container cannot see the host's paths, so the host agent (or the
// installer) writes host/environment.json for one container; a record written
// for another container (a copied deployment, an older container) counts as
// unknown until the agent of this deployment writes a fresh one.
// Source deployments: the extension's own directory is assessed here.
import { readFileSync, realpathSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { isAbsolute, join, resolve, sep } from 'node:path'

export const ENVIRONMENT_STATES = Object.freeze(['supported', 'protected_environment', 'unknown'])
export const hostDir = '/opt/electerm-captcha-plus-host'
const extensionDir = fileURLToPath(new URL('..', import.meta.url))
const paths = JSON.parse(readFileSync(new URL('./protected-paths.json', import.meta.url), 'utf8')).baota
const JOBS_LIMIT = 2 * 1024 * 1024
// ["/www/server/panel/data", "", "root", 600, True]: whole-tree recursive entries.
const JOBS_ENTRY = /\[\s*["'](\/[^"'\s]*)["']\s*,\s*["']([^"']*)["']\s*,\s*["'][^"']*["']\s*,\s*\d+\s*,\s*True\s*\]/g

export function jobsRoots(text) {
  const found = []
  for (const match of String(text).matchAll(JOBS_ENTRY)) {
    const root = match[1].replace(/\/+$/, '') || '/'
    if (!match[2] && !found.includes(root)) found.push(root)
  }
  return found
}

// True when path is root or below it, by path components.
export function within(path, root) {
  const a = resolve(path).split(sep).filter(Boolean)
  const b = resolve(root).split(sep).filter(Boolean)
  return a.length >= b.length && b.every((part, i) => a[i] === part)
}

function baota({ marker = paths.marker, roots = paths.roots, read = readFileSync, stat = statSync } = {}) {
  try {
    if (!stat(marker).isFile()) return { present: false, source: 'builtin', roots: [...roots] }
  } catch (error) {
    // The panel's directory is closed to ordinary users (mode 600): being
    // refused means that the panel is there.
    if (error?.code !== 'EACCES') return { present: false, source: 'builtin', roots: [...roots] }
  }
  try {
    const extra = jobsRoots(read(marker).subarray(0, JOBS_LIMIT).toString('utf8'))
    if (extra.length) return { present: true, source: 'jobs.py', roots: [...new Set([...roots, ...extra])] }
  } catch {
    // An unreadable jobs.py: the built-in list still applies.
  }
  return { present: true, source: 'builtin', roots: [...roots] }
}

// The environment of a directory on this machine (source deployments).
export function assessDirectory(directory, { marker, roots, realpath = realpathSync, read, stat } = {}) {
  const written = resolve(directory)
  let canonical
  try {
    canonical = realpath(written)
  } catch {
    return { state: 'unknown', reason: 'path-unresolved', path: written }
  }
  const found = baota({ marker, roots, read, stat })
  let hit = null
  if (found.present) {
    for (const root of found.roots) {
      const forms = [root]
      try {
        forms.push(realpath(root))
      } catch {
        // A root that does not exist here: its written form still counts.
      }
      if (forms.some(form => within(canonical, form))) {
        hit = root
        break
      }
    }
  }
  return {
    state: hit ? 'protected_environment' : 'supported',
    path: written,
    canonical,
    symlinked: canonical !== written,
    baota: { present: found.present, source: found.source, root: hit }
  }
}

// This container's id, from the bind mounts Docker adds for every container
// (/etc/hostname, /etc/hosts, /etc/resolv.conf come from containers/<id>/).
export function containerId({ read = readFileSync } = {}) {
  try {
    const match = /containers\/([0-9a-f]{64})\//.exec(read('/proc/self/mountinfo', 'utf8'))
    return match ? match[1] : null
  } catch {
    return null
  }
}

const str = v => typeof v === 'string' && v.length <= 4096
function validRecord(r) {
  return r && typeof r === 'object' && r.version === 1 && ENVIRONMENT_STATES.includes(r.state)
    && str(r.path) && Number.isFinite(r.checkedAt) && (r.container === null || str(r.container))
}

// The environment record of a Docker deployment, as the host wrote it.
export function dockerEnvironment({ dir = hostDir, read = readFileSync, id = containerId() } = {}) {
  let record
  try {
    record = JSON.parse(read(join(dir, 'environment.json'), 'utf8'))
  } catch (error) {
    return { state: 'unknown', reason: error?.code === 'ENOENT' ? 'environment-not-recorded' : 'environment-unreadable' }
  }
  if (!validRecord(record)) return { state: 'unknown', reason: 'environment-unreadable' }
  const facts = {
    path: record.path,
    canonical: str(record.canonical) ? record.canonical : null,
    symlinked: record.symlinked === true,
    baota: record.baota && typeof record.baota === 'object' ? { present: record.baota.present === true, source: str(record.baota.source) ? record.baota.source : null, root: str(record.baota.root) ? record.baota.root : null } : null,
    compose: str(record.compose) ? record.compose : null,
    identity: record.identity && typeof record.identity === 'object' ? record.identity : null,
    ownership: str(record.ownership) ? record.ownership : null,
    mounts: Array.isArray(record.mounts) ? record.mounts.filter(m => m && str(m.source) && str(m.destination)).slice(0, 32) : [],
    conflict: record.conflict && typeof record.conflict === 'object' ? record.conflict : null,
    checkedAt: record.checkedAt
  }
  if (!id || !record.container || record.container !== id) return { ...facts, state: 'unknown', reason: 'environment-stale' }
  if (record.state === 'unknown') return { ...facts, state: 'unknown', reason: str(record.reason) ? record.reason : 'path-unresolved' }
  return { ...facts, state: record.state }
}

// The current environment of this deployment. Cheap: a small file read (Docker)
// or a few stat and realpath calls (source).
export function currentEnvironment({ env = process.env, dir = hostDir, read = readFileSync, id, assess = assessDirectory, root = extensionDir } = {}) {
  if (env.PLUS_DEPLOYMENT === 'docker') return { mode: 'docker', ...dockerEnvironment({ dir, read, ...(id !== undefined ? { id } : {}) }) }
  const directory = env.PLUS_DEPLOYMENT_DIR && isAbsolute(env.PLUS_DEPLOYMENT_DIR) ? env.PLUS_DEPLOYMENT_DIR : root
  return { mode: 'source', checkedAt: Date.now(), ...assess(directory) }
}

// A new container starts about a second before the host has recorded it: for a
// moment nothing is known about its location, which says nothing about whether
// Tianai is supported there.
const unregistered = new Set(['environment-not-recorded', 'environment-stale'])
export const awaitsRegistration = environment => environment?.mode === 'docker' && environment.state === 'unknown' && unregistered.has(environment.reason)

// Why Tianai may not run in this environment, or null when it may.
export function environmentBlock(environment) {
  if (environment?.state === 'supported') return null
  if (environment?.state === 'protected_environment') return 'environment-protected'
  return 'environment-unknown'
}
