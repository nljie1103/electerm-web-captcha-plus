import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { accessSync, closeSync, constants, createReadStream, existsSync, openSync, readSync, statSync } from 'node:fs'
import { readdir, readFile, stat } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { dirname, join, sep } from 'node:path'
import { hostDir } from './environment.js'
export const runtimeDir = fileURLToPath(new URL('../.runtime/', import.meta.url))
export const jar = fileURLToPath(new URL('./tianai-service.jar', import.meta.url))
const binary = process.platform === 'win32' ? 'java.exe' : 'java'
export const bundledJava = join(runtimeDir, 'jre', ...(process.platform === 'darwin' ? ['Contents', 'Home'] : []), 'bin', binary)
export const MIN_JAVA = 21
// ELF e_machine of the architectures Node reports.
const ELF_MACHINE = { x64: 62, arm64: 183, ia32: 3, arm: 40, riscv64: 243, ppc64: 21, s390x: 22 }

// The failure categories (Appendix E §6), in the order they are checked.
export const JAVA_CODES = Object.freeze([
  'java-missing',
  'directory-traversal-denied',
  'java-permission-denied',
  'runtime-wrong-owner',
  'storage-read-only',
  'unsupported-architecture',
  'libraries-missing',
  'unsupported-version',
  'startup-timeout',
  'startup-failed',
  'runtime-unverified',
  'integrity-failed'
])

// A bounded, single-line excerpt of a tool's own output for the authenticated
// console; never shown to sign-in users.
export function excerpt(text, limit = 300) {
  const printable = [...String(text || '')].filter(c => c === '\n' || c === '\t' || (c >= ' ' && c !== '\u007f')).join('')
  const line = printable.split('\n').map(s => s.trim()).filter(Boolean).slice(-3).join(' | ')
  return line.length > limit ? line.slice(0, limit - 1) + '…' : line
}

function elfMachine(path) {
  let fd
  try {
    fd = openSync(path, 'r')
    const head = Buffer.alloc(20)
    if (readSync(fd, head, 0, 20, 0) < 20 || head.readUInt32BE(0) !== 0x7f454c46) return null
    return head[5] === 2 ? head.readUInt16BE(18) : head.readUInt16LE(18)
  } catch {
    return null
  } finally {
    if (fd !== undefined) closeSync(fd)
  }
}

// The first directory on the way to path that this process cannot traverse.
function untraversable(path) {
  const dirs = []
  for (let dir = dirname(path); dir !== dirname(dir); dir = dirname(dir)) dirs.unshift(dir)
  for (const dir of dirs) {
    try {
      accessSync(dir, constants.X_OK)
    } catch (error) {
      if (error.code === 'EACCES') return dir
      return null
    }
  }
  return null
}

const extensionDir = dirname(dirname(jar))
const inside = path => path.startsWith(extensionDir + sep)
/**
 * Who owns the files, for a refusal that may be a matter of ownership: another
 * tool gave the runtime to another user, so that this one may not use it. In a
 * container the whole extension belongs to the host's user and is meant to be
 * read by another one; there only a part that differs from the rest is wrong.
 */
export function wrongOwner(path, { root = extensionDir, uid = process.geteuid?.(), container = existsSync(hostDir), stat = statSync } = {}) {
  if (uid === undefined || (uid === 0 && !container)) return null
  try {
    const expected = container ? stat(root).uid : uid
    const { uid: owner } = stat(path)
    return owner === expected ? null : 'owner ' + owner + ', expected ' + expected
  } catch { return null }
}
// The runtime cannot be installed or repaired where nothing can be written.
// A container's mount is read-only on purpose; the host repairs that one.
export function readOnlyStorage({ root = extensionDir, container = existsSync(hostDir), access = accessSync } = {}) {
  if (container) return false
  try {
    access(root, constants.W_OK)
    return false
  } catch (error) { return error.code === 'EROFS' }
}
// One place that refuses access: an own code when its owner is the reason.
function refusedBy(path, code, owner) {
  const detail = inside(path) || owner ? wrongOwner(path, owner) : null
  return detail ? { ok: false, code: 'runtime-wrong-owner', detail } : { ok: false, code }
}

// One candidate Java: { ok, code, version, detail }.
export function diagnoseCommand(command, { run = spawnSync, owner } = {}) {
  const path = command !== binary
  if (path) {
    try {
      statSync(command)
    } catch (error) {
      const closed = untraversable(command)
      if (error.code === 'EACCES' || closed) return refusedBy(closed || dirname(command), 'directory-traversal-denied', owner)
      return { ok: false, code: 'java-missing' }
    }
    try {
      accessSync(command, constants.X_OK)
    } catch {
      const closed = untraversable(command)
      return closed ? refusedBy(closed, 'directory-traversal-denied', owner) : refusedBy(command, 'java-permission-denied', owner)
    }
    const machine = process.platform === 'linux' ? elfMachine(command) : null
    if (machine !== null && ELF_MACHINE[process.arch] !== undefined && machine !== ELF_MACHINE[process.arch]) return { ok: false, code: 'unsupported-architecture', detail: 'ELF machine ' + machine + ', host ' + process.arch }
  }
  // A cold JVM on a slow disk (after a long idle period) can take several
  // seconds just to print its version.
  const r = run(command, ['-version'], { encoding: 'utf8', timeout: 20_000, windowsHide: true })
  const out = (r.stderr || '') + (r.stdout || '')
  if (r.error) {
    const code = r.error.code
    if (code === 'ENOENT') return { ok: false, code: 'java-missing' }
    if (code === 'EACCES') return { ok: false, code: 'java-permission-denied' }
    if (code === 'ENOEXEC') return { ok: false, code: 'unsupported-architecture' }
    if (code === 'ETIMEDOUT' || r.signal === 'SIGTERM') return { ok: false, code: 'startup-timeout' }
    return { ok: false, code: 'startup-failed', detail: excerpt(code) }
  }
  if (r.signal) return { ok: false, code: 'startup-timeout' }
  if (/error while loading shared libraries|cannot open shared object/i.test(out)) return { ok: false, code: 'libraries-missing', detail: excerpt(out) }
  if (r.status === 126) return { ok: false, code: 'java-permission-denied', detail: excerpt(out) }
  if (/cannot execute binary file|exec format error/i.test(out)) return { ok: false, code: 'unsupported-architecture', detail: excerpt(out) }
  const version = /version "(\d+)/.exec(out)
  if (r.status === 0 && version && Number(version[1]) >= MIN_JAVA) return { ok: true, version: Number(version[1]) }
  if (r.status === 0 && version) return { ok: false, code: 'unsupported-version', version: Number(version[1]) }
  return { ok: false, code: 'startup-failed', detail: excerpt(out) }
}

// The Java runtime CAPTCHA Plus would use: the bundled one, which the
// installer downloaded and verified. JAVA_HOME and java on PATH are tried only
// when the administrator opts in (TIANAI_ALLOW_SYSTEM_JAVA=1), because their
// origin and integrity are unknown; without the opt-in, a broken bundled
// runtime is reported as it is and never silently replaced.
export function diagnoseJava({ run = spawnSync, env = process.env, bundled = bundledJava, readOnly = readOnlyStorage } = {}) {
  const system = env.TIANAI_ALLOW_SYSTEM_JAVA === '1'
  const candidates = [
    ['bundled', bundled],
    ...(system && env.JAVA_HOME ? [['JAVA_HOME', join(env.JAVA_HOME, 'bin', binary)]] : []),
    ...(system ? [['system', binary]] : [])
  ]
  let first = null
  for (const [source, command] of candidates) {
    if (source !== 'bundled' && command !== binary && !existsSync(command)) continue
    const result = { source, ...diagnoseCommand(command, { run }) }
    if (result.ok) return { ...result, command, ...(first && first.source === 'bundled' && first.code !== 'java-missing' ? { bundled: first.code } : {}) }
    if (!first || (first.code === 'java-missing' && result.code !== 'java-missing')) first = result
  }
  // Missing, and nothing can be put there: reinstalling would fail as well.
  if (first?.source === 'bundled' && first.code === 'java-missing' && readOnly()) return { ...first, code: 'storage-read-only' }
  return first
}

export function findJava(options) {
  const result = diagnoseJava(options)
  return result.ok ? result.command : null
}

// The bundled runtime's manifest: every regular file of the verified archive
// with its size, SHA-256 and whether it is executable, written by
// scripts/install-runtime.js. Integrity is checked against it before a start;
// the files are hashed again only when their size, time or inode changed.
export const manifestPath = join(runtimeDir, 'jre.manifest.json')
const jreDir = join(runtimeDir, 'jre')

export async function manifestOf(dir) {
  const files = {}
  async function walk(rel) {
    for (const entry of await readdir(join(dir, rel), { withFileTypes: true })) {
      const name = rel ? rel + '/' + entry.name : entry.name
      if (entry.isDirectory()) await walk(name)
      else if (entry.isFile()) {
        const path = join(dir, name)
        const info = await stat(path)
        files[name] = { size: info.size, sha256: await digest(path), exec: (info.mode & 0o111) !== 0 }
      }
    }
  }
  await walk('')
  return { version: 1, files }
}

const sha256 = /^[0-9a-f]{64}$/
// The record of a runtime as manifestOf writes it, or null: one that is cut
// off, empty or of another shape proves nothing, and must not pass for a
// runtime without a fault.
function recordedFiles(manifest) {
  const files = manifest?.version === 1 ? manifest.files : null
  if (!files || typeof files !== 'object' || Array.isArray(files)) return null
  const names = Object.keys(files)
  const whole = names.every((name) => {
    const item = files[name]
    return name.split('/').every(part => part && part !== '.' && part !== '..') && item && Number.isSafeInteger(item.size) && item.size >= 0 && typeof item.exec === 'boolean' && typeof item.sha256 === 'string' && sha256.test(item.sha256)
  })
  return whole && names.some(name => name.endsWith('bin/' + binary)) ? files : null
}

// The service file and its checksum belong to the extension, not to the Java
// runtime: true when the file is the released one. A checksum that is missing,
// empty or malformed vouches for nothing.
export async function serviceIntact({ file = jar, sums = fileURLToPath(new URL('./SHA256SUMS', import.meta.url)) } = {}) {
  try {
    const expected = (await readFile(sums, 'utf8')).trim().split(/\s+/)[0]
    return sha256.test(expected) && await digest(file) === expected
  } catch (error) {
    if (['ENOENT', 'ENOTDIR', 'EISDIR', 'EACCES', 'EPERM', 'EIO'].includes(error?.code)) return false
    throw error
  }
}

async function digest(path) {
  const hash = createHash('sha256')
  // Larger reads than the default hash the 160 MB runtime about a fifth faster.
  for await (const chunk of createReadStream(path, { highWaterMark: 256 * 1024 })) hash.update(chunk)
  return hash.digest('hex')
}

// { ok } or { ok: false, code, detail }: integrity-failed (a file is missing
// or changed), runtime-unverified (no usable manifest), java-permission-denied
// (an executable lost its execute bit), directory-traversal-denied, or
// runtime-wrong-owner when the file refused belongs to another user.
export function createRuntimeVerifier({ dir = jreDir, manifest = manifestPath, owner } = {}) {
  let verified = null
  return async function verify() {
    let files
    try {
      files = recordedFiles(JSON.parse(await readFile(manifest, 'utf8')))
    } catch (error) {
      if (error?.code === 'EACCES') return refusedBy(manifest, 'directory-traversal-denied', owner)
      if (error?.code !== 'ENOENT' && !(error instanceof SyntaxError)) throw error
    }
    if (!files) return { ok: false, code: 'runtime-unverified' }
    const names = Object.keys(files).sort()
    const stamps = []
    for (const name of names) {
      let info
      try {
        info = await stat(join(dir, name))
      } catch (error) {
        return error?.code === 'EACCES' ? refusedBy(untraversable(join(dir, name)) || dir, 'directory-traversal-denied', owner) : { ok: false, code: 'integrity-failed', detail: 'missing ' + name }
      }
      if (!info.isFile() || info.size !== files[name].size) return { ok: false, code: 'integrity-failed', detail: 'changed ' + name }
      if (files[name].exec && process.platform !== 'win32') {
        try {
          accessSync(join(dir, name), constants.X_OK)
        } catch {
          return { detail: 'not executable: ' + name, ...refusedBy(join(dir, name), 'java-permission-denied', owner) }
        }
      }
      stamps.push(name + ':' + info.size + ':' + info.mtimeMs + ':' + info.ino)
    }
    const stamp = stamps.join('|')
    if (verified === stamp) return { ok: true }
    for (const name of names) {
      let actual
      try {
        actual = await digest(join(dir, name))
      } catch (error) {
        return { detail: 'unreadable ' + name, ...(error?.code === 'EACCES' ? refusedBy(join(dir, name), 'java-permission-denied', owner) : { ok: false, code: 'integrity-failed' }) }
      }
      if (actual !== files[name].sha256) return { ok: false, code: 'integrity-failed', detail: 'changed ' + name }
    }
    verified = stamp
    return { ok: true }
  }
}
