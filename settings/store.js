import { createCipheriv, createDecipheriv, createHash, createHmac, randomBytes } from 'node:crypto'
import { chmodSync, closeSync, constants, existsSync, fstatSync, lstatSync, mkdirSync, openSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { canonicalSecret } from '../login/totp-secret.js'
import { healthEventProviders, healthEvents } from '../captcha/health.js'
import { captchaTypes } from '../captcha/types.js'
import { isDue } from './captcha-change.js'
import { secretFields } from './schema.js'
import { validateSettings } from './validation.js'

const recoveryDigest = (secret, code) => createHash('sha256').update(JSON.stringify(['electerm-plus/recovery/v1', secret, code])).digest('hex')
const validRecoveryCode = code => typeof code === 'string' && code.length === 32 && !/[^a-f0-9]/.test(code)

// What the host terminal changed (settings/captcha-change.js), also per provider.
export const hostEvents = Object.freeze(['captcha-host-enabled', 'captcha-host-disabled', 'captcha-host-temporary'])
const providerEvents = new Set([
  ...healthEvents.flatMap(event => healthEventProviders.map(provider => event + ':' + provider)),
  ...hostEvents.flatMap(event => captchaTypes.map(provider => event + ':' + provider))
])
export const auditEvents = new Set(['captcha-failover-enabled', 'captcha-failover-disabled', 'captcha-failover-reachability-enabled', 'captcha-failover-reachability-disabled', 'settings-save', 'settings-restore', 'recovery-generate', 'recovery-use', 'login-success', 'login-whitelist-success', 'login-failure', 'login-ip-ban', 'login-global-pause', 'logout', 'smtp-test-start', 'smtp-test-success', 'smtp-test-failure', 'provider-secret-reveal', 'deployment-field-reveal', 'credential-field-reveal', 'email-enrollment-send', 'email-enrollment-verified', 'console-password-verified', 'console-password-failure', 'console-password-enabled', 'console-password-disabled', 'email-2fa-enabled', 'email-2fa-disabled', 'totp-enabled', 'totp-disabled', 'totp-replaced', 'ip-whitelist-enabled', 'ip-whitelist-disabled', 'ip-whitelist-changed', 'captcha-disabled', 'captcha-provider-removed', 'captcha-host-recovery', 'captcha-host-restored', 'captcha-host-undone', 'captcha-temporary-expired', 'captcha-temporary-partial', 'rate-limit-engaged', 'resource-overload', 'sessions-ended', 'session-end-failed'])
export const auditEvent = event => typeof event === 'string' && (auditEvents.has(event) || providerEvents.has(event))
const maxAuditEntries = 10000
const maxChanges = 50
const aad = Buffer.from('electerm-web-captcha-plus/security-settings/v1')
// AES-256-GCM: a wrong key or a changed byte fails instead of decrypting.
const opener = key => (data) => {
  const blob = Buffer.from(data)
  const decipher = createDecipheriv('aes-256-gcm', key, blob.subarray(0, 12))
  decipher.setAAD(aad)
  decipher.setAuthTag(blob.subarray(12, 28))
  const value = JSON.parse(Buffer.concat([decipher.update(blob.subarray(28)), decipher.final()]))
  validateSettings(value)
  return value
}
const conflict = () => Object.assign(new Error('Settings revision conflict'), { code: 'PLUS_REVISION_CONFLICT' })
// The settings with these CAPTCHAs; null for a choice that was never saved
// (it came from the environment).
const withTypes = (value, types) => {
  const next = { ...value }
  delete next.CAPTCHA_TYPE
  return types ? { ...next, CAPTCHA_TYPE: types.join(',') } : next
}
// The host terminal's changes of the CAPTCHAs, newest first. One that was
// taken back at once because it did not work is not the last change.
const changesOf = rows => rows.map(row => ({ ...JSON.parse(row.data), seq: Number(row.seq) }))
// Its state now. An earlier release, which does not know these records, may
// have saved another choice since: that choice stands.
function lastChange(rows, value) {
  const change = changesOf(rows).find(c => c.state !== 'undone')
  if (!change) return null
  return change.state === 'active' && value.CAPTCHA_TYPE !== change.after.join(',') ? { ...change, state: 'superseded' } : change
}
const notPrivate = 'Security store requires private non-symlink paths'
function privatePath(path, directory = false) {
  const stat = lstatSync(path)
  if ((directory ? !stat.isDirectory() : !stat.isFile() || stat.nlink !== 1) || (stat.mode & 0o077) !== 0) {
    throw new Error(notPrivate)
  }
}
// What was checked is what is read: one open file, never the name twice. Null
// when there is no such file.
function readPrivate(path) {
  let file
  try {
    file = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  } catch (err) {
    if (err.code === 'ENOENT') return null
    throw err.code === 'ELOOP' ? new Error(notPrivate) : err
  }
  try {
    const stat = fstatSync(file)
    if (!stat.isFile() || stat.nlink !== 1 || (stat.mode & 0o077) !== 0) throw new Error(notPrivate)
    return readFileSync(file)
  } finally { closeSync(file) }
}
// Created by this process or left as another one created it, never replaced.
function createPrivate(path, data) {
  try {
    writeFileSync(path, data, { flag: 'wx', mode: 0o600 })
  } catch (err) {
    if (err.code !== 'EEXIST') throw err
  }
}

// On a new data volume Docker itself creates this directory, readable by
// everyone, as the parent of the console's request folder (a mount). While
// it holds nothing else it is made private, as if it were created here; a
// directory that already has content is judged as it is.
function claimMountParent(dir) {
  const stat = lstatSync(dir)
  if (!stat.isDirectory() || (stat.mode & 0o077) === 0 || stat.uid !== process.getuid?.()) return
  if (readdirSync(dir).every(name => name === 'online-update')) chmodSync(dir, 0o700)
}

export function openSecurityStore(directory, { validateEffective } = {}) {
  const dir = resolve(directory)
  if (!existsSync(dir)) mkdirSync(dir, { recursive: true, mode: 0o700 })
  else claimMountParent(dir)
  privatePath(dir, true)
  const keyPath = resolve(dir, 'settings.key')
  const dbPath = resolve(dir, 'settings.sqlite')
  // Never silently replace a lost key or an unreadable database.
  let key = readPrivate(keyPath)
  if (!key) {
    if (existsSync(dbPath)) throw new Error('Missing security store key; restore the original key')
    createPrivate(keyPath, randomBytes(32))
    key = readPrivate(keyPath)
  }
  if (key?.length !== 32) throw new Error('Invalid security store key')
  createPrivate(dbPath, '')
  privatePath(dbPath)
  const db = new DatabaseSync(dbPath)
  try {
    db.exec('PRAGMA busy_timeout=5000; CREATE TABLE IF NOT EXISTS security_settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS security_previous (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS recovery_codes (digest TEXT PRIMARY KEY); CREATE TABLE IF NOT EXISTS admin_totp_steps (identity TEXT PRIMARY KEY, step INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS security_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, event TEXT NOT NULL, revision INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS captcha_changes (seq INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT NOT NULL)')
    const get = db.prepare('SELECT revision,data FROM security_settings WHERE id=1')
    const put = db.prepare('INSERT INTO security_settings(id,revision,data) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data')
    const previous = db.prepare('SELECT revision,data FROM security_previous WHERE id=1')
    const putPrevious = db.prepare('INSERT INTO security_previous(id,revision,data) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET revision=excluded.revision,data=excluded.data')
    const clearRecovery = db.prepare('DELETE FROM recovery_codes')
    const addRecovery = db.prepare('INSERT INTO recovery_codes VALUES (?)')
    const consumeRecovery = db.prepare('DELETE FROM recovery_codes WHERE digest=?')
    const countRecovery = db.prepare('SELECT COUNT(*) AS count FROM recovery_codes')
    const recordTotpStep = db.prepare('INSERT INTO admin_totp_steps(identity,step) VALUES(?,?) ON CONFLICT(identity) DO UPDATE SET step=excluded.step WHERE excluded.step > admin_totp_steps.step')
    function consumeTotpStep(secret, step) {
      if (typeof secret !== 'string' || !Number.isSafeInteger(step) || step < 0) return false
      const canonical = canonicalSecret(secret)
      if (!/^[A-Z2-7]+$/.test(canonical) || canonical.length < 32 || canonical.length > 4096) return false
      const identity = createHmac('sha256', key).update('electerm-web-captcha-plus/admin-totp-step/v1:' + canonical).digest('hex')
      return recordTotpStep.run(identity, step).changes === 1
    }
    const addAudit = db.prepare('INSERT INTO security_audit(at,event,revision) VALUES (?,?,?)')
    const trimAudit = db.prepare('DELETE FROM security_audit WHERE seq <= (SELECT MAX(seq) FROM security_audit) - ?')
    const getAudit = db.prepare('SELECT seq,at,event,revision FROM security_audit WHERE seq < ? ORDER BY seq DESC LIMIT ?')
    const validAudit = (event, revision, at) => auditEvent(event) && Number.isSafeInteger(revision) && revision >= 0 && Number.isSafeInteger(at) && at >= 0
    function appendAudit(event, revision, at = Date.now()) {
      if (!validAudit(event, revision, at)) throw new TypeError('Invalid audit event')
      addAudit.run(at, event, revision)
      trimAudit.run(maxAuditEntries)
    }
    function recordAudit(event, revision) {
      recordAudits([{ event, at: Date.now() }], revision)
    }
    // Several entries in one transaction (one disk sync), in order, each
    // with the time it happened. All are checked before any is written.
    function recordAudits(entries, revision) {
      if (!Array.isArray(entries) || !entries.every(e => validAudit(e?.event, revision, e?.at))) throw new TypeError('Invalid audit event')
      if (!entries.length) return
      db.exec('BEGIN IMMEDIATE')
      try {
        for (const { event, at } of entries) addAudit.run(at, event, revision)
        trimAudit.run(maxAuditEntries)
        db.exec('COMMIT')
      } catch (err) {
        db.exec('ROLLBACK')
        throw err
      }
    }
    function listAudit(before = Number.MAX_SAFE_INTEGER, limit = 50) {
      if (!Number.isSafeInteger(before) || before < 1 || !Number.isSafeInteger(limit) || limit < 1 || limit > 100) throw new TypeError('Invalid audit page')
      return getAudit.all(before, limit)
    }
    const encrypt = (value) => {
      const nonce = randomBytes(12)
      const cipher = createCipheriv('aes-256-gcm', key, nonce)
      cipher.setAAD(aad)
      const ciphertext = Buffer.concat([cipher.update(JSON.stringify(value)), cipher.final()])
      return Buffer.concat([nonce, cipher.getAuthTag(), ciphertext])
    }
    const decrypt = opener(key)
    function read() {
      const row = get.get()
      return row ? { revision: row.revision, value: decrypt(row.data) } : { revision: 0, value: {} }
    }
    function readPrevious() {
      const row = previous.get()
      return row ? decrypt(row.data) : null
    }
    function publicSettings({ revision, value } = read()) {
      const settings = {}
      const configuredSecrets = {}
      for (const [field, v] of Object.entries(value)) {
        if (secretFields.includes(field)) configuredSecrets[field] = !!v
        else settings[field] = v
      }
      return { revision, settings, configuredSecrets }
    }
    const listChanges = db.prepare('SELECT seq,data FROM captcha_changes ORDER BY seq DESC')
    const addChange = db.prepare('INSERT INTO captcha_changes(data) VALUES (?)')
    const setChange = db.prepare('UPDATE captcha_changes SET data=? WHERE seq=?')
    const trimChanges = db.prepare('DELETE FROM captcha_changes WHERE seq <= (SELECT MAX(seq) FROM captcha_changes) - ?')
    const captchaChange = (value = read().value) => lastChange(listChanges.all(), value)
    const updateChange = ({ seq, ...change }, patch) => setChange.run(JSON.stringify({ ...change, ...patch }), seq)
    // One transaction for everything a change of the settings consists of.
    // step(value, revision) returns { next, events } and, when the version
    // before this one is not what "previous settings" should mean, keep.
    function commit(expectedRevision, step) {
      if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) throw new TypeError('Invalid revision')
      db.exec('BEGIN IMMEDIATE')
      try {
        const { revision, value } = read()
        if (revision !== expectedRevision) throw conflict()
        const { next, events, keep } = step(value, revision)
        validateSettings(next)
        if (validateEffective) validateEffective(Object.freeze(next), Object.freeze(value))
        if (value.TOTP_SECRET !== next.TOTP_SECRET || value.ENABLE_TOTP !== next.ENABLE_TOTP) clearRecovery.run()
        if (!keep) putPrevious.run(revision, encrypt(value))
        put.run(revision + 1, encrypt(next))
        for (const event of events) appendAudit(event, revision + 1)
        db.exec('COMMIT')
        return revision + 1
      } catch (err) {
        db.exec('ROLLBACK')
        throw err
      }
    }
    function update(expectedRevision, patch, restore = false) {
      if (!restore) validateSettings(patch)
      return commit(expectedRevision, (value, revision) => {
        const change = captchaChange(value)
        // What the console shows is then no longer the policy in force; its
        // end comes first (settings/captcha-change.js).
        if (isDue(change)) throw conflict()
        const prior = restore ? previous.get() : null
        if (restore && !prior) throw Object.assign(new Error('No previous settings'), { code: 'PLUS_NO_PREVIOUS' })
        const next = restore ? decrypt(prior.data) : { ...value, ...patch }
        // The administrator's own choice: nothing goes back by itself any more.
        if (change?.state === 'active' && next.CAPTCHA_TYPE !== value.CAPTCHA_TYPE) updateChange(change, { state: 'superseded', endedAt: Date.now(), endedRevision: revision + 1, endedBy: 'console' })
        return { next, events: [restore ? 'settings-restore' : 'settings-save'] }
      })
    }
    // From the host terminal only (scripts/login-captcha.js). change: { op,
    // providers, before, after, by, minutes }; the rest of the record is
    // added here.
    function changeCaptcha(expectedRevision, change, events) {
      return commit(expectedRevision, (value, revision) => {
        const last = captchaChange(value)
        const at = Date.now()
        const superseded = last?.state === 'active' ? last.seq : null
        if (superseded) updateChange(last, { state: 'superseded', endedAt: at, endedRevision: revision + 1, endedBy: change.by })
        addChange.run(JSON.stringify({ ...change, state: 'active', at, revision: revision + 1, saved: value.CAPTCHA_TYPE !== undefined, expiresAt: change.minutes ? at + change.minutes * 60_000 : null, superseded }))
        trimChanges.run(maxChanges)
        return { next: withTypes(value, change.after), events }
      })
    }
    function endCaptchaChange(expectedRevision, seq, { types, left = [], state, by }) {
      return commit(expectedRevision, (value, revision) => {
        const change = captchaChange(value)
        if (change?.seq !== seq || change.state !== 'active') throw conflict()
        const back = change.saved || left.length ? types : null
        // "Previous settings" in the console must not lead back into a
        // change that has ended.
        const before = readPrevious()
        if (before && before.CAPTCHA_TYPE === value.CAPTCHA_TYPE) putPrevious.run(previous.get().revision, encrypt(withTypes(before, back)))
        updateChange(change, { state, endedAt: Date.now(), endedRevision: revision + 1, endedBy: by, restored: types, left })
        return { next: withTypes(value, back), keep: true, events: [state === 'expired' ? 'captcha-temporary-expired' : 'captcha-host-restored', ...(left.length ? ['captcha-temporary-partial'] : [])] }
      })
    }
    // The change, or the end of one, that made this revision did not work
    // (the service does not start, the page shows something else): as before it.
    function undoCaptchaChange(expectedRevision, by) {
      return commit(expectedRevision, (value, revision) => {
        const change = captchaChange(value)
        if (change?.state === 'active' && change.revision === revision) {
          updateChange(change, { state: 'undone', endedAt: Date.now(), endedRevision: revision + 1, endedBy: by })
          const earlier = changesOf(listChanges.all()).find(c => c.seq === change.superseded)
          if (earlier) updateChange(earlier, { state: 'active', endedAt: undefined, endedRevision: undefined, endedBy: undefined })
          return { next: withTypes(value, change.saved ? change.before : null), keep: true, events: ['captcha-host-undone'] }
        }
        // A temporary change whose time is up is not put in force again.
        if (change?.state !== 'restored' || change.endedRevision !== revision || isDue({ ...change, state: 'active' })) throw conflict()
        updateChange(change, { state: 'active', endedAt: undefined, endedRevision: undefined, endedBy: undefined, restored: undefined, left: undefined })
        return { next: withTypes(value, change.after), keep: true, events: ['captcha-host-undone'] }
      })
    }
    function generateRecoveryCodes(expectedRevision, secret) {
      if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0 || typeof secret !== 'string' || !secret) throw new TypeError('Invalid recovery configuration')
      db.exec('BEGIN IMMEDIATE')
      try {
        if (read().revision !== expectedRevision) throw conflict()
        const codes = Array.from({ length: 10 }, () => randomBytes(16).toString('hex'))
        clearRecovery.run()
        for (const code of codes) addRecovery.run(recoveryDigest(secret, code))
        appendAudit('recovery-generate', expectedRevision)
        db.exec('COMMIT')
        return codes
      } catch (err) {
        db.exec('ROLLBACK')
        throw err
      }
    }
    function consumeRecoveryCode(secret, code) {
      if (typeof secret !== 'string' || !secret || !validRecoveryCode(code)) return false
      db.exec('BEGIN IMMEDIATE')
      try {
        const consumed = consumeRecovery.run(recoveryDigest(secret, code)).changes === 1
        if (consumed) appendAudit('recovery-use', read().revision)
        db.exec('COMMIT')
        return consumed
      } catch (err) {
        db.exec('ROLLBACK')
        throw err
      }
    }
    // Authenticate existing data before allowing callers to proceed.
    read()
    return Object.freeze({ read, readPrevious, publicSettings, recordAudit, recordAudits, listAudit, hasPrevious: () => !!previous.get(), generateRecoveryCodes, consumeRecoveryCode, consumeTotpStep, recoveryCount: () => countRecovery.get().count, save: (revision, patch) => update(revision, patch), restore: revision => update(revision, null, true), captchaChange: () => captchaChange(), changeCaptcha, endCaptchaChange, undoCaptchaChange, close: () => db.close() })
  } catch (err) {
    db.close()
    throw err
  }
}

// A store that is only looked at: a backup, or the live one from the host
// terminal. Nothing is created, changed or repaired; a key that does not
// belong to the database throws. Returns the settings with their secrets, so
// callers must reduce them before printing anything.
export function inspectSecurityStore(directory) {
  const dir = resolve(directory)
  const key = readFileSync(resolve(dir, 'settings.key'))
  if (key.length !== 32) throw new Error('Invalid security store key')
  const db = new DatabaseSync(resolve(dir, 'settings.sqlite'), { readOnly: true })
  try {
    if (db.prepare('PRAGMA quick_check').get()?.quick_check !== 'ok') throw new Error('Security database is damaged')
    const tables = new Set(db.prepare('SELECT name FROM sqlite_master WHERE type=\'table\'').all().map(t => t.name))
    const decrypt = opener(key)
    const row = tables.has('security_settings') ? db.prepare('SELECT revision,data FROM security_settings WHERE id=1').get() : null
    const previous = tables.has('security_previous') ? db.prepare('SELECT data FROM security_previous WHERE id=1').get() : null
    if (previous) decrypt(previous.data)
    const audit = tables.has('security_audit') ? db.prepare('SELECT at,event,revision FROM security_audit ORDER BY seq DESC LIMIT 2000').all() : []
    const value = row ? decrypt(row.data) : {}
    return {
      revision: row ? row.revision : 0,
      value,
      change: tables.has('captcha_changes') ? lastChange(db.prepare('SELECT seq,data FROM captcha_changes ORDER BY seq DESC').all(), value) : null,
      hasPrevious: !!previous,
      recoveryCodes: tables.has('recovery_codes') ? db.prepare('SELECT COUNT(*) AS count FROM recovery_codes').get().count : 0,
      audit
    }
  } finally { db.close() }
}
