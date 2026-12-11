import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'
import { createManagedTianai } from '../runtime/managed-tianai.js'
const service = createManagedTianai({ idleMs: 150 })
try {
  assert.equal(service.running(), false)
  const first = await service.generate('SLIDER')
  assert.equal(first.data.type, 'SLIDER')
  assert.equal(service.running(), true)
  await delay(1000)
  assert.equal(service.running(), false)
  const second = await service.generate('SLIDER')
  assert.equal(second.data.type, 'SLIDER')
  assert.notEqual(first.id, second.id)
  assert.equal(service.running(), true)
  console.log('PASS real Java generation, idle shutdown, on-demand restart')
} finally { service.stop() }
