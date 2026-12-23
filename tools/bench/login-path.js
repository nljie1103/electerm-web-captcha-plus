// Measures the per-attempt costs on the sign-in path that are not part of
// the protection engine (tools/bench/limits.js covers that):
// - the login guard (settings/login-guard.js) with 4000 clients tracked;
// - audit entries in a settings directory on the disk under test: one entry
//   in its own transaction (as v0.12 wrote every sign-in), and a burst of 20
//   entries written one by one versus in one transaction (as index.js
//   writes the entries of one event-loop turn since v0.13.0).
// Run: node tools/bench/login-path.js [directory for the audit store]
// The directory defaults to a new one under the system temporary directory;
// pass one on the real disk to include its fsync cost.
// Prints JSON with median and p99 in microseconds. Numbers depend on the
// machine; they are measured, never assumed.
import { chmodSync, mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { performance } from 'node:perf_hooks'
import { createLoginGuard } from '../../settings/login-guard.js'
import { openSecurityStore } from '../../settings/store.js'

const ipOf = n => '10.' + ((n >> 16) & 255) + '.' + ((n >> 8) & 255) + '.' + (n & 255)
const quantile = (list, q) => list.slice().sort((a, b) => a - b)[Math.min(list.length - 1, Math.floor(q * list.length))]
const summary = list => ({ medianUs: +(quantile(list, 0.5) * 1000).toFixed(2), p99Us: +(quantile(list, 0.99) * 1000).toFixed(2), samples: list.length })

function guard() {
  let now = 1_000_000
  const g = createLoginGuard({ ENABLE_LOGIN_IP_BAN: '1', LOGIN_IP_FAILURE_LIMIT: '5', LOGIN_IP_WINDOW_SECONDS: '600', LOGIN_IP_BAN_SECONDS: '900' }, { clock: () => now })
  const req = ip => ({ socket: { remoteAddress: ip } })
  for (let i = 0; i < 4000; i++) {
    now++
    g.admit(req(ipOf(i)), ipOf(i)).finish?.(true)
  }
  const samples = []
  for (let i = 0; i < 2000; i++) {
    now++
    const start = performance.now()
    const attempt = g.admit(req('203.0.113.1'), '203.0.113.1')
    samples.push(performance.now() - start)
    if (attempt.retry) throw new Error('the measured client was refused: ' + attempt.reason)
    attempt.finish(false)
  }
  return summary(samples)
}

function audit(parent) {
  const dir = mkdtempSync(join(parent, 'captcha-plus-bench-'))
  chmodSync(dir, 0o700)
  try {
    openSecurityStore(dir).close()
    const write = (count, batched) => {
      const start = performance.now()
      if (batched) {
        const store = openSecurityStore(dir)
        try {
          store.recordAudits(Array.from({ length: count }, () => ({ event: 'login-failure', at: Date.now() })), store.read().revision)
        } finally { store.close() }
      } else {
        for (let i = 0; i < count; i++) {
          const store = openSecurityStore(dir)
          try {
            store.recordAudit('login-failure', store.read().revision)
          } finally { store.close() }
        }
      }
      return performance.now() - start
    }
    return {
      oneEntry: summary(Array.from({ length: 300 }, () => write(1, false))),
      burst20Separate: summary(Array.from({ length: 30 }, () => write(20, false))),
      burst20Batched: summary(Array.from({ length: 30 }, () => write(20, true)))
    }
  } finally { rmSync(dir, { recursive: true, force: true }) }
}

console.log(JSON.stringify({ node: process.version, loginGuardAdmitFullTable: guard(), auditWrite: audit(process.argv[2] || tmpdir()) }, null, 2))
