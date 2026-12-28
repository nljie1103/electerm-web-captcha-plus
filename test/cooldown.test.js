import assert from 'node:assert/strict'
import { test } from 'node:test'
import { cooldownAt, longestWait, startCooldown } from '../ui/use-cooldown.js'
import { canRefreshVerification } from '../ui/login-state.js'

test('the end of a wait is always a new state, however late it is noticed', () => {
  const wait = startCooldown(1, 1000)
  assert.deepEqual(wait, { until: 2000, seconds: 1 })
  assert.equal(cooldownAt(wait, 1500), wait, 'nothing on show changes')
  // The browser was busy for longer than the wait: the first look at the
  // clock already finds it over, and still changes the state.
  const late = cooldownAt(wait, 9000)
  assert.notEqual(late, wait)
  assert.equal(late.seconds, 0)
  assert.equal(cooldownAt(late, 9001), late)
})

test('a wait counts down in whole seconds and has bounds', () => {
  const wait = startCooldown(3, 0)
  assert.deepEqual([1, 1000, 1001, 2999, 3000].map(now => cooldownAt(wait, now).seconds), [3, 2, 2, 1, 0])
  assert.equal(startCooldown(0, 0).seconds, 1)
  assert.equal(startCooldown(undefined, 0).seconds, 1)
  assert.equal(startCooldown(1e9, 0).seconds, longestWait)
})

test('the retry link: only when nothing runs and no wait is on', () => {
  const state = { loading: false, busy: false, retrySeconds: 0, loadFailed: true, failed: false, challenge: null }
  assert.equal(canRefreshVerification(state), true)
  for (const change of [{ loading: true }, { busy: true }, { retrySeconds: 1 }]) assert.equal(canRefreshVerification({ ...state, ...change }), false)
  assert.equal(canRefreshVerification({ ...state, loadFailed: false, challenge: { id: 1 } }), false)
})
