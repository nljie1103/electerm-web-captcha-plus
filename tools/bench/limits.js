// Measures the cost of the protection engine (docs/rate-limiting.md).
// Run: node --expose-gc tools/bench/limits.js
// Prints JSON: admission latency (median and p99, microseconds) for
// admitted and refused requests, and the memory of full tracking tables.
// Numbers depend on the machine; they are measured, never assumed.
import { execFileSync } from 'node:child_process'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'
import { stateCeilings } from '../../limits/catalog.js'
import { createProtection } from '../../limits/engine.js'
import { WindowMap } from '../../limits/window.js'

const ipOf = n => '10.' + ((n >> 16) & 255) + '.' + ((n >> 8) & 255) + '.' + (n & 255)
const quantile = (list, q) => list.slice().sort((a, b) => a - b)[Math.min(list.length - 1, Math.floor(q * list.length))]
const summary = list => ({ medianUs: +(quantile(list, 0.5) * 1000).toFixed(2), p99Us: +(quantile(list, 0.99) * 1000).toFixed(2), samples: list.length })
const gc = () => {
  globalThis.gc?.()
  globalThis.gc?.()
}

// One memory case, run in its own process: heap growth with the state kept.
async function memory(name) {
  let now = 0
  gc()
  const before = process.memoryUsage().heapUsed
  let kept
  let clients
  if (name === 'engineClients') {
    // Rate limiting on; 2900 new clients each get a CAPTCHA within one
    // minute (the mandatory ceiling is 3000 issuances a minute), so all are
    // tracked at the same time.
    kept = createProtection({ env: { RL_GLOBAL_ISSUE_PER_SECOND: '100', RL_GLOBAL_ISSUE_PER_MINUTE: '3000' }, clock: () => now })
    for (clients = 0; clients < 2900; clients++) {
      now += 20
      const r = await kept.issue({ ip: ipOf(clients) })
      if (!r.ok) throw new Error('not admitted: ' + r.reason)
      r.release()
    }
    if (kept.snapshot().tracked.clients !== clients) throw new Error('not all clients tracked')
  } else {
    // One full table (8192 clients, the absolute capacity), one event each.
    kept = new WindowMap(stateCeilings.trackedClients, 60_000)
    for (clients = 0; clients < stateCeilings.trackedClients; clients++) kept.get(ipOf(clients), 1).window.add(1, 1)
  }
  gc()
  const heapBytes = process.memoryUsage().heapUsed - before
  // Read the kept state after measuring, so it is still live when measured.
  const tracked = name === 'engineClients' ? kept.snapshot().tracked.clients : kept.size
  console.log(JSON.stringify({ clients: tracked, heapBytes, bytesPerClient: Math.round(heapBytes / tracked) }))
}
if (process.argv[2]) {
  await memory(process.argv[2])
  process.exit(0)
}

// Every admitted sample must really be admitted, or the numbers mean nothing.
const admitted = (r) => {
  if (!r.ok) throw new Error('not admitted: ' + r.reason)
  return r
}

async function timed(n, fn) {
  const out = []
  for (let i = 0; i < n; i++) {
    const t = performance.now()
    await fn(i)
    out.push(performance.now() - t)
  }
  return out
}

// A test clock moved between calls keeps the admitted cases under the
// mandatory ceilings (for example 3000 issuances a minute).
function engine(env) {
  let now = 0
  const protection = createProtection({ env, clock: () => now })
  return {
    protection,
    tick: (ms) => {
      now += ms
    }
  }
}

const ceilings = { RATE_LIMIT_ENABLED: '0' }
const results = {}

{
  const { protection, tick } = engine(ceilings)
  results.issueAdmitted = summary(await timed(5000, async (i) => {
    tick(21)
    const t = admitted(await protection.issue({ ip: ipOf(i), resources: ['native'] }))
    await t.render('native', () => null)
    t.release()
  }))
}
{
  const { protection } = engine({ RL_GLOBAL_ISSUE_PER_SECOND: '1', RL_GLOBAL_ISSUE_PER_MINUTE: '1' })
  ;(await protection.issue({ ip: '192.0.2.1' })).release()
  results.issueRefused = summary(await timed(5000, i => protection.issue({ ip: ipOf(i) })))
}
{
  const { protection, tick } = engine(ceilings)
  results.verifyAdmitted = summary(await timed(5000, async (i) => {
    tick(26)
    admitted(await protection.verify({ ip: ipOf(i), resource: 'tianai' })).release()
  }))
}
{
  const { protection, tick } = engine(ceilings)
  results.loginAdmitted = summary(await timed(5000, (i) => {
    tick(21)
    admitted(protection.login({ ip: ipOf(i) })).finish({ succeeded: true })
  }))
}
results.snapshot = await (async () => {
  const { protection } = engine(ceilings)
  return summary(await timed(200, () => JSON.stringify(protection.snapshot())))
})()
{
  const map = new WindowMap(stateCeilings.trackedClients, 60_000)
  for (let i = 0; i < stateCeilings.trackedClients; i++) map.get(ipOf(i), 1).window.add(1, 1)
  results.fullTableNewClientLookup = summary(await timed(5000, i => map.get(ipOf(1_000_000 + i), 2)))
}
// Memory is measured in a separate process for each case, so that garbage
// from the other cases cannot distort it.
for (const name of ['engineClients', 'windowMapFull']) {
  const out = execFileSync(process.execPath, ['--expose-gc', fileURLToPath(import.meta.url), name], { encoding: 'utf8' })
  results[name] = JSON.parse(out)
}
results.node = process.version
console.log(JSON.stringify(results, null, 2))
