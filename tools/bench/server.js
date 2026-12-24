// Measures this server's own part of a CAPTCHA: the request to a commercial
// verification API, and the managed Tianai service with the real Java.
//
// Run: node tools/bench/server.js [--runs N] [--rtt MS]
// Needs openssl and the bundled Java (npm run setup). Prints JSON, times in
// milliseconds: median and p95. Simulated: the vendor (a local TLS server)
// and the distance to it (a relay that adds --rtt to every round trip, TCP
// and TLS handshakes included). Real: the HTTP clients, TLS, Java.
import { execFileSync, fork, spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import https from 'node:https'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { parseArgs } from 'node:util'
import { vendorAgent, vendorRequest } from '../../captcha/vendor-http.js'
import { createRuntimeVerifier, diagnoseJava } from '../../runtime/java.js'
import { createManagedTianai } from '../../runtime/managed-tianai.js'
import { createLink } from './link.js'

// Between two sign-ins on a quiet server: fetch closes an idle connection
// after 4 seconds, vendor-http.js after 45.
const idleMs = 10_000
const timed = async (fn) => {
  const start = performance.now()
  await fn()
  return performance.now() - start
}

// Child process: Node's fetch, which the adapters used until v0.13.0. It
// trusts the test certificate only through NODE_EXTRA_CA_CERTS.
if (process.argv[2] === 'fetch') {
  const times = []
  for (let i = 0; i < Number(process.argv[4]); i++) {
    if (i) await delay(idleMs)
    times.push(await timed(() => fetch(process.argv[3], { method: 'POST', body: new URLSearchParams({ secret: 's', response: 't' }) }).then(r => r.json())))
  }
  process.send(times)
  process.exit(0)
}

const { values: options } = parseArgs({ options: { runs: { type: 'string', default: '20' }, rtt: { type: 'string', default: '80' } } })
const runs = Number(options.runs)
const summary = (list) => {
  const sorted = list.toSorted((a, b) => a - b)
  const at = q => Math.round(sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] * 10) / 10
  return { median: at(0.5), p95: at(0.95) }
}

async function verification() {
  const dir = mkdtempSync(join(tmpdir(), 'bench-server-'))
  execFileSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', join(dir, 'k'), '-out', join(dir, 'c'), '-days', '2', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], { stdio: 'ignore' })
  const cert = readFileSync(join(dir, 'c'))
  let connections = 0
  const server = https.createServer({ key: readFileSync(join(dir, 'k')), cert, keepAliveTimeout: 60_000 }, (req, res) => {
    // Like the large vendors, without a Keep-Alive header that would tell
    // the client how long an idle connection stays open.
    req.resume().on('end', () => res.writeHead(200, { 'Content-Type': 'application/json', 'Connection': 'keep-alive' }).end('{"success":true}'))
  }).on('secureConnection', () => connections++).listen(0, '127.0.0.1')
  await once(server, 'listening')
  const link = createLink()
  link.state.rttMs = Number(options.rtt)
  const relay = await link.listen(server.address().port)
  const url = 'https://localhost:' + relay.address().port + '/siteverify'
  Object.assign(vendorAgent.options, { ca: cert, family: 4 })
  const send = () => vendorRequest(url, { method: 'POST', body: new URLSearchParams({ secret: 's', response: 't' }), signal: AbortSignal.timeout(8000) }).then(r => r.json())
  const measure = async (count, prepare) => {
    const times = []
    connections = 0
    for (let i = 0; i < count; i++) {
      await prepare()
      times.push(await timed(send))
    }
    return { ...summary(times), connections }
  }
  try {
    const cold = await measure(runs, async () => {
      vendorAgent.closeIdle()
      await delay(5)
    })
    // The page opened this connection while the visitor solved the widget.
    const prepared = await measure(runs, async () => {
      vendorAgent.closeIdle()
      await delay(5)
      vendorRequest.warm(url)
      await delay(4 * link.state.rttMs + 50)
    })
    const reused = await measure(runs, () => {})
    const later = await measure(5, () => delay(idleMs))
    const child = fork(process.argv[1], ['fetch', url, '5'], { env: { ...process.env, NODE_EXTRA_CA_CERTS: join(dir, 'c'), NODE_OPTIONS: '--dns-result-order=ipv4first' } })
    const [old] = await once(child, 'message')
    return {
      'rttMs': link.state.rttMs,
      'v0.13.0, sign-ins 10 s apart': summary(old),
      'sign-ins 10 s apart': later,
      'connection opened with the challenge': prepared,
      'connection in use a moment ago': reused,
      'no connection yet': cold
    }
  } finally {
    vendorAgent.closeIdle()
    relay.close()
    server.closeAllConnections()
    server.close()
    rmSync(dir, { recursive: true, force: true })
  }
}

// Linux: processor time so far (10 ms ticks) and resident memory.
const cpuMs = (pid) => {
  const fields = readFileSync('/proc/' + pid + '/stat', 'utf8').split(') ')[1].split(' ')
  return (Number(fields[11]) + Number(fields[12])) * 10
}
const rss = pid => Number(/VmRSS:\s+(\d+)/.exec(readFileSync('/proc/' + pid + '/status', 'utf8'))[1]) / 1024
async function tianaiStart(remove, results) {
  let proc
  const service = createManagedTianai({
    java: () => diagnoseJava({ env: { ...process.env, TIANAI_ALLOW_SYSTEM_JAVA: '1' } }),
    environment: () => ({ state: 'supported' }),
    spawnProcess: (file, args, init) => proc = spawn(file, args.filter(arg => !remove.includes(arg)), init)
  })
  service.configure({ enabled: true, sleep: true, idleMs: 600_000, types: ['SLIDER'] })
  try {
    results['start and first challenge'].push(await timed(() => service.generate('SLIDER')))
    results['processor time for it'].push(cpuMs(proc.pid))
    for (let i = 0; i < 20; i++) results['next challenge'].push(await timed(() => service.generate('SLIDER')))
    results['resident memory (MB)'].push(rss(proc.pid))
  } finally { service.stop() }
  // The service lets go of its process; this script waits for it.
  proc.ref()
  if (proc.exitCode === null && proc.signalCode === null) await once(proc, 'exit')
}
// The JVM options added in v0.14.0 against none of them, in turns.
async function tianai() {
  const added = ['-XX:+UseSerialGC', '-XX:TieredStopAtLevel=1']
  const [before, now] = [0, 1].map(() => ({ 'start and first challenge': [], 'processor time for it': [], 'next challenge': [], 'resident memory (MB)': [] }))
  for (let i = 0; i < runs; i++) {
    await tianaiStart(added, before)
    await tianaiStart([], now)
  }
  return Object.fromEntries([['JVM options of v0.13.0', before], ['now', now]].map(([name, results]) => [name, Object.fromEntries(Object.entries(results).map(([key, list]) => [key, summary(list)]))]))
}

// The Java runtime's checksums, before every start.
async function integrity() {
  const first = []
  const again = []
  for (let i = 0; i < 5; i++) {
    const verify = createRuntimeVerifier()
    first.push(await timed(() => verify()))
    again.push(await timed(() => verify()))
  }
  return { first: summary(first), unchanged: summary(again) }
}

const output = { verification: await verification() }
output['Java runtime integrity check'] = await integrity()
output.tianai = await tianai()
console.log(JSON.stringify(output, null, 2))
process.exit(0)
