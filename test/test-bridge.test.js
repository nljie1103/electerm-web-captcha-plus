import test from 'node:test'
import assert from 'node:assert/strict'
import { testAction } from '../settings/test-bridge.js'
const challenge = { id: 'fixture', revision: 3, requestId: 'a'.repeat(32) }
test('sandbox bridge cannot select other routes, requests, credentials or revisions', () => {
  assert.equal(testAction({ action: 'save', captchaId: 'fixture' }, challenge), null)
  assert.equal(testAction({ action: 'verify', captchaId: 'other' }, challenge), null)
  assert.equal(testAction({ action: 'finish', captchaId: 'fixture', captchaReceipt: 'bad' }, challenge), null)
  assert.deepEqual(testAction({ action: 'retry', captchaId: 'fixture', retryPart: 'turnstile', revision: 999, requestId: 'fake', password: 'not-forwarded', url: '/api/save' }, challenge), { action: 'retry', captchaId: 'fixture', retryPart: 'turnstile', revision: 3, requestId: 'a'.repeat(32) })
  assert.equal(testAction({ action: 'verify', captchaId: 'fixture', part: 'turnstile', partId: 'x', proof: { token: 'x'.repeat(40000) } }, challenge), null)
})
