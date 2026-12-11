import { createCipheriv, createDecipheriv, createHash, createHmac, randomBytes } from 'node:crypto'
import { mkdirSync, lstatSync, readFileSync, writeFileSync, existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { parseTianaiTypes, parseTianaiMode, parseMfaMode } from '../captcha/tianai-policy.js'
import { loginGuardDefaults, validateLoginGuardField } from './login-guard.js'
import { parseWhitelist } from './ip-whitelist.js'
import { parseCaptchaTypes } from '../captcha/types.js'

const recoveryDigest = (secret, code) => createHash('sha256').update(JSON.stringify(['electerm-plus/recovery/v1', secret, code])).digest('hex')
const validRecoveryCode = code => typeof code === 'string' && code.length === 32 && !/[^a-f0-9]/.test(code)

const auditEvents = new Set(['settings-save', 'settings-restore', 'recovery-generate', 'recovery-use', 'login-success', 'login-whitelist-success', 'login-failure', 'login-ip-ban', 'login-global-pause', 'logout', 'smtp-test-start', 'smtp-test-success', 'smtp-test-failure', 'provider-secret-reveal', 'deployment-field-reveal', 'credential-field-reveal', 'email-enrollment-send', 'email-enrollment-verified'])
const maxAuditEntries = 10000
const aad = Buffer.from('electerm-web-captcha-plus/security-settings/v1')
const secretFields = new Set(['SMTP_PASS', 'TOTP_SECRET', 'TENCENT_SECRET_KEY', 'TENCENT_SECRET_ID', 'TENCENT_APP_SECRET', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY'])
const fields = new Set([
  ...Object.keys(loginGuardDefaults),
  'ENABLE_IP_WHITELIST',
  'IP_WHITELIST',
  'CAPTCHA_TYPE',
  'ENABLE_EMAIL_2FA',
  'SMTP_HOST',
  'SMTP_PORT',
  'SMTP_USER',
  'SMTP_PASS',
  'SMTP_FROM',
  'AUTH_EMAIL',
  'ENABLE_TOTP',
  'TOTP_SECRET',
  'TENCENT_REGION',
  'TENCENT_APP_ID',
  'TENCENT_SECRET_ID',
  'TENCENT_SECRET_KEY',
  'TENCENT_APP_SECRET',
  'GEETEST_ID',
  'GEETEST_KEY',
  'TIANAI_TYPE',
  'TIANAI_MODE',
  'MFA_MODE',
  'TURNSTILE_SITE_KEY',
  'TURNSTILE_SECRET_KEY',
  'TURNSTILE_HOSTNAME',
  'HCAPTCHA_SITE_KEY',
  'HCAPTCHA_SECRET_KEY',
  'RECAPTCHA_PROJECT_ID',
  'RECAPTCHA_SITE_KEY',
  'RECAPTCHA_API_KEY',
  'RECAPTCHA_HOSTNAME',
  'RECAPTCHA_MIN_SCORE'
])
export const managedSecurityFields = Object.freeze([...fields])

export function validate(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new TypeError('Invalid settings')
  for (const [key, v] of Object.entries(value)) {
    if (!fields.has(key) || typeof v !== 'string' || v.length > 4096 || [0, 10, 13].some(code => v.includes(String.fromCharCode(code)))) {
      throw new TypeError('Invalid settings field')
    }
    validateLoginGuardField(key, v)
    if (key === 'TENCENT_REGION' && !['cn', 'intl'].includes(v)) throw new TypeError('Invalid Tencent region')
    if (key === 'TIANAI_TYPE') parseTianaiTypes(v)
    if (key === 'TIANAI_MODE') parseTianaiMode(v)
    if (key === 'MFA_MODE') parseMfaMode(v)
    if (key === 'IP_WHITELIST') parseWhitelist(v)
    if (key === 'CAPTCHA_TYPE') parseCaptchaTypes(v)
    if (['ENABLE_EMAIL_2FA', 'ENABLE_TOTP', 'ENABLE_IP_WHITELIST'].includes(key) && !['0', '1'].includes(v)) throw new TypeError('Invalid flag')
    if (key === 'SMTP_PORT' && !/^[0-9]{1,5}$/.test(v)) throw new TypeError('Invalid port')
    if (key === 'SMTP_PORT' && (+v < 1 || +v > 65535)) throw new TypeError('Invalid port')
  }
}

function privatePath(path, directory = false) {
  const stat = lstatSync(path)
  if ((directory ? !stat.isDirectory() : !stat.isFile() || stat.nlink !== 1) || (stat.mode & 0o077) !== 0) {
    throw new Error('Security store requires private non-symlink paths')
  }
}

export function openSecurityStore(directory, { validateEffective } = {}) {
  const dir = resolve(directory)
  if (!existsSync(dir)) mkdirSync(dir, { recursive: true, mode: 0o700 })
  privatePath(dir, true)
  const keyPath = resolve(dir, 'settings.key')
  const dbPath = resolve(dir, 'settings.sqlite')
  // Never silently replace a lost key or an unreadable database.
  if (!existsSync(keyPath)) {
    if (existsSync(dbPath)) throw new Error('Missing security store key; restore the original key')
    try {
      writeFileSync(keyPath, randomBytes(32), { flag: 'wx', mode: 0o600 })
    } catch (err) {
      if (err.code !== 'EEXIST') throw err
    }
  }
  privatePath(keyPath)
  const key = readFileSync(keyPath)
  if (key.length !== 32) throw new Error('Invalid security store key')
  if (!existsSync(dbPath)) {
    try {
      writeFileSync(dbPath, '', { flag: 'wx', mode: 0o600 })
    } catch (err) {
      if (err.code !== 'EEXIST') throw err
    }
  }
  privatePath(dbPath)
  const db = new DatabaseSync(dbPath)
  try {
    db.exec('PRAGMA busy_timeout=5000; CREATE TABLE IF NOT EXISTS security_settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS security_previous (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, data BLOB NOT NULL); CREATE TABLE IF NOT EXISTS recovery_codes (digest TEXT PRIMARY KEY); CREATE TABLE IF NOT EXISTS admin_totp_steps (identity TEXT PRIMARY KEY, step INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS security_audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, at INTEGER NOT NULL, event TEXT NOT NULL, revision INTEGER NOT NULL)')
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
      const canonical = secret.toUpperCase().replace(/=+$/, '')
      if (!/^[A-Z2-7]+$/.test(canonical) || canonical.length < 32 || canonical.length > 4096) return false
      const identity = createHmac('sha256', key).update('electerm-web-captcha-plus/admin-totp-step/v1:' + canonical).digest('hex')
      return recordTotpStep.run(identity, step).changes === 1
    }
    const addAudit = db.prepare('INSERT INTO security_audit(at,event,revision) VALUES (?,?,?)')
    const trimAudit = db.prepare('DELETE FROM security_audit WHERE seq <= (SELECT MAX(seq) FROM security_audit) - ?')
    const getAudit = db.prepare('SELECT seq,at,event,revision FROM security_audit WHERE seq < ? ORDER BY seq DESC LIMIT ?')
    function appendAudit(event, revision) {
      if (!auditEvents.has(event) || !Number.isSafeInteger(revision) || revision < 0) throw new TypeError('Invalid audit event')
      addAudit.run(Date.now(), event, revision)
      trimAudit.run(maxAuditEntries)
    }
    function recordAudit(event, revision) {
      db.exec('BEGIN IMMEDIATE')
      try {
        appendAudit(event, revision)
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
    const decrypt = (data) => {
      const blob = Buffer.from(data)
      const decipher = createDecipheriv('aes-256-gcm', key, blob.subarray(0, 12))
      decipher.setAAD(aad)
      decipher.setAuthTag(blob.subarray(12, 28))
      const value = JSON.parse(Buffer.concat([decipher.update(blob.subarray(28)), decipher.final()]))
      validate(value)
      return value
    }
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
        if (secretFields.has(field)) configuredSecrets[field] = !!v
        else settings[field] = v
      }
      return { revision, settings, configuredSecrets }
    }
    function update(expectedRevision, patch, restore = false) {
      if (!restore) validate(patch)
      if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0) throw new TypeError('Invalid revision')
      db.exec('BEGIN IMMEDIATE')
      try {
        const { revision, value } = read()
        if (revision !== expectedRevision) throw Object.assign(new Error('Settings revision conflict'), { code: 'PLUS_REVISION_CONFLICT' })
        const prior = restore ? previous.get() : null
        if (restore && !prior) throw Object.assign(new Error('No previous settings'), { code: 'PLUS_NO_PREVIOUS' })
        const next = restore ? decrypt(prior.data) : { ...value, ...patch }
        validate(next)
        if (validateEffective) validateEffective(Object.freeze(next), Object.freeze(value))
        if (value.TOTP_SECRET !== next.TOTP_SECRET || value.ENABLE_TOTP !== next.ENABLE_TOTP) clearRecovery.run()
        putPrevious.run(revision, encrypt(value))
        put.run(revision + 1, encrypt(next))
        appendAudit(restore ? 'settings-restore' : 'settings-save', revision + 1)
        db.exec('COMMIT')
        return revision + 1
      } catch (err) {
        db.exec('ROLLBACK')
        throw err
      }
    }
    function generateRecoveryCodes(expectedRevision, secret) {
      if (!Number.isSafeInteger(expectedRevision) || expectedRevision < 0 || typeof secret !== 'string' || !secret) throw new TypeError('Invalid recovery configuration')
      db.exec('BEGIN IMMEDIATE')
      try {
        if (read().revision !== expectedRevision) throw Object.assign(new Error('Settings revision conflict'), { code: 'PLUS_REVISION_CONFLICT' })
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
    return Object.freeze({ read, readPrevious, publicSettings, recordAudit, listAudit, hasPrevious: () => !!previous.get(), generateRecoveryCodes, consumeRecoveryCode, consumeTotpStep, recoveryCount: () => countRecovery.get().count, save: (revision, patch) => update(revision, patch), restore: revision => update(revision, null, true), close: () => db.close() })
  } catch (err) {
    db.close()
    throw err
  }
}
