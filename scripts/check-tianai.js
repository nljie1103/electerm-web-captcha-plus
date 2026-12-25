// Release self-test of the managed Tianai service (handover Appendix E §10).
//
// Run by the installer in the staged copy whenever Tianai is set up, before
// the new release can be marked healthy: the Java service must start, issue
// a real challenge, stop itself when idle, start again on demand and issue
// another real challenge. Exit 0 on success; otherwise one line naming the
// step and its fixed code, never paths, output or secrets.
import { createManagedTianai } from '../runtime/managed-tianai.js'
import { say } from './say.js'

const idleMs = 1500
const tianai = createManagedTianai({ idleMs, sleep: true, challengeTtl: 500 })
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))

function fail(step, error) {
  const code = error?.code || (typeof error === 'string' ? error : 'failed')
  console.error(`Tianai self-test failed at ${step}: ${String(code).replace(/[^a-z0-9-]/gi, '').slice(0, 60)}`)
  tianai.stop()
  process.exit(1)
}

async function challenge(step) {
  try {
    const result = await tianai.generate('SLIDER')
    if (!result || typeof result.id !== 'string' || !result.id) fail(step, 'no-challenge')
    return result.id
  } catch (error) {
    return fail(step, error)
  }
}

tianai.configure({ enabled: true, sleep: true, idleMs })
const first = await challenge('first-challenge')
const deadline = Date.now() + 30_000
while (tianai.state() !== 'sleeping' && Date.now() < deadline) await delay(200)
if (tianai.state() !== 'sleeping') fail('idle-shutdown', tianai.state())
const second = await challenge('challenge-after-restart')
if (second === first) fail('challenge-after-restart', 'same-challenge')
tianai.stop()
say('Tianai self-test: started, challenge issued, stopped when idle, started again, challenge issued', '天爱自检：启动、签发挑战、空闲停止、再次启动、签发挑战均正常')
process.exit(0)
