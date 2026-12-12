import test from 'node:test'
import assert from 'node:assert/strict'
import { saveBlockMessages, saveBlockReason } from '../settings/console/save-rules.js'

const ready = {
  data: {},
  dirty: true,
  restoreRequirements: null,
  whitelistEnabled: false,
  ipSourceReady: true,
  whitelistEntries: [],
  selectedProviders: [],
  invalidTianai: false,
  mfaEnabled: false,
  policy: {},
  needsEmailProof: false,
  emailReady: false,
  needsTotpProof: false,
  totpProof: '',
  patch: {},
  enrollmentUri: ''
}

test('a clean or unloaded draft is never blocked', () => {
  assert.equal(saveBlockReason({ ...ready, dirty: false, restoreRequirements: {} }), '')
  assert.equal(saveBlockReason({ ...ready, data: null, restoreRequirements: {} }), '')
  assert.equal(saveBlockReason(ready), '')
})

test('blocking reasons are reported in priority order', () => {
  const all = {
    ...ready,
    restoreRequirements: {},
    whitelistEnabled: true,
    ipSourceReady: false,
    selectedProviders: ['tianai'],
    invalidTianai: true,
    mfaEnabled: true,
    needsEmailProof: true,
    needsTotpProof: true,
    totpProof: '1'
  }
  const order = []
  let draft = all
  for (const fix of [
    { restoreRequirements: null },
    { whitelistEnabled: false },
    { invalidTianai: false },
    { policy: { ENABLE_TOTP: '1' } },
    { emailReady: true },
    { totpProof: '123456' }
  ]) {
    order.push(saveBlockReason(draft))
    draft = { ...draft, ...fix }
  }
  assert.deepEqual(order, ['restore-pending', 'whitelist-incomplete', 'tianai-type-missing', 'second-factor-missing', 'email-binding-incomplete', 'totp-enrollment-incomplete'])
  assert.equal(saveBlockReason(draft), '')
  for (const id of order) assert.equal(saveBlockMessages[id].length, 2, id)
})

test('a new TOTP secret also needs its enrollment QR code', () => {
  const draft = { ...ready, needsTotpProof: true, totpProof: '123456', patch: { TOTP_SECRET: 'ABC' } }
  assert.equal(saveBlockReason(draft), 'totp-enrollment-incomplete')
  assert.equal(saveBlockReason({ ...draft, enrollmentUri: 'otpauth://totp/x' }), '')
  assert.equal(saveBlockReason({ ...ready, whitelistEnabled: true, whitelistEntries: ['192.0.2.1'] }), '')
})
