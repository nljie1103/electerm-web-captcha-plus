import { constants, lstatSync, openSync, closeSync, fstatSync, readFileSync, writeFileSync, linkSync, unlinkSync, existsSync } from 'node:fs'
import { join } from 'node:path'
import { randomUUID } from 'node:crypto'
import { jobErrorCodes } from './job-errors.js'

const states = new Set(['idle', 'queued', 'running', 'succeeded', 'failed'])
const tagPattern = /^v(?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5})\.(?:0|[1-9]\d{0,5})$/
const domainPattern = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/
const phases = new Set(['checking', 'backup', 'download', 'install', 'health'])
const errors = new Set(['failed-checking', 'failed-backup', 'failed-download', 'failed-install', 'failed-health', 'interrupted'])
const unavailable = { available: false, state: 'unavailable' }
// What the host authorized, each on its own: online update, and the console
// repair (a Docker host agent reports the state of its single-use grant).
const grants = new Set(['none', 'usable', 'expired', 'consumed'])
// The installed root helper's condition (scripts/proxy_repair/root_helper.py).
const helpers = new Set(['current', 'outdated', 'incompatible', 'modified', 'missing'])
// No repair covers more (scripts/proxy-root.py, MAX_SITES).
const mostDomains = 16
// Domains a finished repair left as they were, each with its reason.
const notRepaired = value => (Array.isArray(value) ? value.slice(0, mostDomains) : []).filter(item => Array.isArray(item) && domainOf(item[0]) && jobErrorCodes.includes(item[1])).map(([domain, code]) => ({ domain, code }))
const domainOf = value => typeof value === 'string' && domainPattern.test(value) ? value : null
// Whether the sites of the last verified repair still carry the private proof
// (scripts/proxy_repair/verification.py). undefined: an agent that does not
// say; null: no repair is in force, for example after it was undone. What an
// agent that no longer runs wrote is not known to hold.
const answers = new Set(['holds', 'lost', 'unknown'])
function proofOf(value, fresh) {
  if (value === undefined || value === null) return fresh ? value : undefined
  if (typeof value !== 'object' || !Number.isSafeInteger(value.at) || !Array.isArray(value.domains)) return undefined
  return {
    at: value.at * 1000,
    checked: fresh && Number.isSafeInteger(value.checked) ? value.checked * 1000 : null,
    domains: value.domains.slice(0, mostDomains).filter(item => Array.isArray(item) && domainOf(item[0]) && answers.has(item[1])).map(([domain, answer]) => ({ domain, answer: fresh ? answer : 'unknown' })),
    // undefined: an agent of an earlier release does not name them here.
    refused: Array.isArray(value.refused) ? notRepaired(value.refused) : undefined
  }
}
function privateDirectory(path) {
  const stat = lstatSync(path)
  if (!stat.isDirectory() || (stat.mode & 0o077) !== 0 || (process.getuid && stat.uid !== process.getuid())) throw new Error('private-directory-required')
}
function readPrivate(path) {
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  try {
    const stat = fstatSync(fd)
    if (!stat.isFile() || stat.nlink !== 1 || (stat.mode & 0o077) !== 0 || stat.size > 16384 || (process.getuid && stat.uid !== process.getuid())) throw new Error('invalid-status')
    return JSON.parse(readFileSync(fd, 'utf8'))
  } finally { closeSync(fd) }
}
export function createUpdateQueue(settingsDir, { now = Date.now } = {}) {
  const dir = join(settingsDir, 'online-update')
  const request = join(dir, 'request.json')
  const active = join(dir, 'active.json')
  // Worker notices: an interrupted repair was undone, or the helper predates protocol 2.
  const notices = new Set(['repair-recovered', 'helper-upgrade-required'])
  function status() {
    try {
      privateDirectory(settingsDir)
      privateDirectory(dir)
      const raw = readPrivate(join(dir, 'status.json'))
      if (!states.has(raw.state) || !Number.isSafeInteger(raw.updatedAt)) return unavailable
      const fresh = now() - raw.updatedAt >= -5000 && now() - raw.updatedAt < 30000
      const working = existsSync(active) || existsSync(request)
      const state = working ? (existsSync(active) ? 'running' : 'queued') : raw.state
      let operation = raw.operation === 'repair-ip' ? 'repair-ip' : raw.operation === 'update' || tagPattern.test(raw.tag) ? 'update' : null
      if (working) {
        try {
          const job = readPrivate(request)
          operation = job.action === 'repair-ip' ? 'repair-ip' : tagPattern.test(job.tag) ? 'update' : operation
        } catch { /* The request may already be claimed; keep the status file's operation. */ }
      }
      const repairDomain = domainOf(raw.repairDomain)
      // Every domain the authorized repair covers; earlier agents name one.
      const listed = Array.isArray(raw.repairDomains) ? raw.repairDomains.slice(0, mostDomains).filter(domainOf) : []
      const repairDomains = repairDomain ? [...new Set([repairDomain, ...listed])] : []
      const capabilities = raw.capabilities && typeof raw.capabilities === 'object' ? { update: raw.capabilities.update === true, repair: grants.has(raw.capabilities.repair) ? raw.capabilities.repair : 'none', guard: raw.capabilities.guard === true } : null
      return { available: fresh, deployment: raw.deployment === 'docker' ? 'docker' : 'source', capabilities, state, tag: tagPattern.test(raw.tag) ? raw.tag : null, phase: phases.has(raw.phase) ? raw.phase : null, error: errors.has(raw.error) ? raw.error : null, errorCode: jobErrorCodes.includes(raw.errorCode) ? raw.errorCode : null, operation, repairDomain, repairDomains, failedDomain: domainOf(raw.failedDomain), notRepaired: notRepaired(raw.notRepaired), finishedAt: Number.isSafeInteger(raw.finishedAt) ? raw.finishedAt : null, proof: proofOf(raw.proof, fresh), helper: helpers.has(raw.helper) ? raw.helper : null, notice: notices.has(raw.notice) ? raw.notice : null }
    } catch { return unavailable }
  }
  function publish(payload, repair = false) {
    const s = status()
    if (!s.available || ['queued', 'running'].includes(s.state) || existsSync(active) || existsSync(request) || (repair ? !s.repairDomain : s.capabilities && !s.capabilities.update)) throw new Error('agent-unavailable-or-busy')
    const id = randomUUID()
    const temp = join(dir, '.request-' + id)
    try {
      writeFileSync(temp, JSON.stringify({ id, ...payload }), { flag: 'wx', mode: 0o600 })
      linkSync(temp, request)
    } finally {
      try {
        unlinkSync(temp)
      } catch { /* Already gone; nothing to clean up. */ }
    }
    return { id, ...payload, state: 'queued' }
  }
  function enqueue(tag) {
    if (typeof tag !== 'string' || !tagPattern.test(tag)) throw new Error('invalid-tag')
    return publish({ tag })
  }
  function enqueueRepair() {
    return publish({ action: 'repair-ip' }, true)
  }
  return { status, enqueue, enqueueRepair }
}
