import test from 'node:test'
import assert from 'node:assert/strict'
import { createFailureLog, describeFailure } from '../failure-log.js'

test('failure lines carry the error class and code, never the message', () => {
  const error = Object.assign(new Error('password=hunter2 at /home/user/.env'), { code: 'EACCES' })
  assert.equal(describeFailure(error), 'Error EACCES')
  const fetchError = new TypeError('fetch failed', { cause: Object.assign(new Error('connect 127.0.0.1:9'), { code: 'ECONNREFUSED' }) })
  assert.equal(describeFailure(fetchError), 'TypeError (cause: Error ECONNREFUSED)')
  assert.equal(describeFailure({ name: 'x y', code: 'secret value with spaces' }), 'Error')
  assert.equal(describeFailure('plain string'), '')
  assert.equal(describeFailure(undefined), '')
})

test('repeats within a minute are folded into the next line', () => {
  let time = 0
  const lines = []
  const log = createFailureLog({ now: () => time, write: line => lines.push(line) })
  assert.equal(log('login', 'captcha-unavailable', Object.assign(new Error('x'), { code: 'ENOENT' })), true)
  time = 1000
  assert.equal(log('login', 'captcha-unavailable', new Error('x')), false)
  assert.equal(log('login', 'captcha-unavailable', new Error('x')), false)
  assert.equal(log('login', 'email-unavailable'), true)
  time = 61 * 1000
  assert.equal(log('login', 'captcha-unavailable', new RangeError('x')), true)
  assert.deepEqual(lines, [
    '[CAPTCHA Plus] login captcha-unavailable: Error ENOENT',
    '[CAPTCHA Plus] login email-unavailable',
    '[CAPTCHA Plus] login captcha-unavailable: RangeError (2 more since the previous line)'
  ])
})
