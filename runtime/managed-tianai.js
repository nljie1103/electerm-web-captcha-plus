import { spawn } from 'node:child_process'
import { randomBytes, createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { findJava, jar } from './java.js'
import { createTianai } from '../captcha/tianai.js'
import { tianaiTypes } from '../captcha/tianai-policy.js'
export function createManagedTianai({ idleMs = 5 * 60 * 1000 } = {}) {
  let child, adapter, starting, lastFailure = 0
  let closed = false
  let idleTimer, active = 0
  function releaseChild() {
    adapter = null
    if (child) {
      const proc = child
      child = null
      proc.stdin.end()
      proc.kill()
    }
  }
  function clearIdle() {
    clearTimeout(idleTimer)
    idleTimer = null
  }
  function scheduleIdle() {
    clearIdle()
    if (closed || active || starting || !child) return
    idleTimer = setTimeout(() => {
      if (!active && !starting)releaseChild()
    }, idleMs)
    idleTimer.unref()
  }
  function running() {
    return !!child && child.exitCode === null && !child.killed
  }
  function stop() {
    closed = true
    clearIdle()
    releaseChild()
  }
  async function ensure() {
    if (closed) throw new Error('Tianai stopped')
    if (adapter && running()) {
      scheduleIdle()
      return adapter
    }
    if (starting) return starting
    if (Date.now() - lastFailure < 5000) throw new Error('Tianai startup cooling down')
    clearIdle()
    starting = (async () => {
      const java = findJava()
      if (!java) throw new Error('Tianai runtime missing; run npm run setup')
      const expected = readFileSync(new URL('./SHA256SUMS', import.meta.url), 'utf8').split(/\s+/)[0]
      if (createHash('sha256').update(readFileSync(jar)).digest('hex') !== expected) throw new Error('Tianai JAR checksum mismatch')
      const token = randomBytes(32).toString('hex')
      const proc = spawn(java, ['-Djava.awt.headless=true', '-Xmx192m', '-XX:ActiveProcessorCount=2', '-jar', jar], {
        env: { ...Object.fromEntries(['PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TEMP', 'TMP', 'SystemRoot', 'WINDIR', 'USERPROFILE'].filter(k => process.env[k]).map(k => [k, process.env[k]])), TIANAI_TOKEN: token, TIANAI_BIND: '127.0.0.1', TIANAI_PORT: '0', TIANAI_MANAGED: '1', JAVA_TOOL_OPTIONS: '', JDK_JAVA_OPTIONS: '', _JAVA_OPTIONS: '' },
        stdio: ['pipe', 'pipe', 'pipe'],
        windowsHide: true
      })
      child = proc
      proc.stdin.on('error', () => {})
      proc.stderr.resume()
      proc.on('error', () => {})
      proc.on('exit', () => {
        if (child === proc) {
          child = null
          adapter = null
          lastFailure = Date.now()
        }
      })
      const port = await new Promise((resolve, reject) => {
        let buffer = ''
        const timer = setTimeout(() => finish(new Error('Tianai startup timed out')), 15000)
        function finish(error, port) {
          clearTimeout(timer)
          proc.stdout.off('data', read)
          proc.off('exit', exited)
          proc.off('error', finish)
          if (error)reject(error); else
            resolve(port)
        }
        function exited() {
          finish(new Error('Tianai child exited'))
        }
        function read(chunk) {
          buffer = (buffer + chunk).slice(-4096)
          const match = /TIANAI_READY (\d+)\r?\n/.exec(buffer)
          if (match)finish(null, Number(match[1]))
        }
        proc.stdout.on('data', read)
        proc.once('error', finish)
        proc.once('exit', exited)
      })
      proc.stdout.resume()
      const url = 'http://127.0.0.1:' + port
      const health = await fetch(url + '/health', { method: 'POST', headers: { Authorization: 'Bearer ' + token }, signal: AbortSignal.timeout(3000), redirect: 'error' })
      if (!health.ok || !(await health.json()).ok || child !== proc || closed) throw new Error('Tianai health check failed')
      adapter = createTianai({ TIANAI_URL: url, TIANAI_TOKEN: token, TIANAI_TYPE: tianaiTypes.join(',') })
      // The parent pipe also closes on abrupt parent death.
      proc.unref()
      proc.stdin.unref?.()
      proc.stdout.unref?.()
      proc.stderr.unref?.()
      return adapter
    })().catch((err) => {
      lastFailure = Date.now()
      if (child) {
        child.stdin.end()
        child.kill()
        child = null
      }
      adapter = null
      throw err
    }).finally(() => {
      starting = null
      scheduleIdle()
    })
    return starting
  }
  async function use(fn) {
    active++
    clearIdle()
    try {
      return await fn()
    } finally {
      active--
      scheduleIdle()
    }
  }
  return { ensure, stop, running, generate: type => use(async () => (await ensure()).generate(type)), verify: (id, proof) => use(async () => {
    const current = adapter
    if (!current || !running()) return false
    return current.verify(id, proof)
  }) }
}
