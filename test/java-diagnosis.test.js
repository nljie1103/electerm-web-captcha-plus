// Java runtime diagnosis: each failure has its own code (Appendix E §6, §11).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { chmod, mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { diagnoseCommand, excerpt, JAVA_CODES } from '../runtime/java.js'

const root = process.getuid?.() === 0
const ok = () => ({ status: 0, stderr: 'openjdk version "21.0.13" 2026-11-17 LTS\n' })

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), 'java-diagnosis-'))
  t.after(async () => {
    await chmod(join(dir, 'jre'), 0o755).catch(() => {})
    await chmod(join(dir, 'jre', 'bin'), 0o755).catch(() => {})
    await rm(dir, { recursive: true, force: true })
  })
  await mkdir(join(dir, 'jre', 'bin'), { recursive: true })
  const java = join(dir, 'jre', 'bin', 'java')
  await writeFile(java, '#!/bin/sh\necho \'openjdk version "21.0.13"\' >&2\n', { mode: 0o755 })
  return { dir, java }
}

test('a runnable Java 21 is accepted', async (t) => {
  const { java } = await fixture(t)
  assert.deepEqual(diagnoseCommand(java), { ok: true, version: 21 })
})

test('a missing Java is java-missing', async (t) => {
  const { dir } = await fixture(t)
  assert.equal(diagnoseCommand(join(dir, 'jre', 'bin', 'nojava'), { run: ok }).code, 'java-missing')
})

test('Java without its execute bit (0600) is java-permission-denied, not missing', async (t) => {
  const { java } = await fixture(t)
  await chmod(java, 0o600)
  assert.equal(diagnoseCommand(java, { run: ok }).code, 'java-permission-denied')
})

test('a runtime directory without traversal permission is directory-traversal-denied', { skip: root && 'root traverses any directory' }, async (t) => {
  const { dir, java } = await fixture(t)
  await chmod(join(dir, 'jre', 'bin'), 0o600)
  assert.equal(diagnoseCommand(java, { run: ok }).code, 'directory-traversal-denied')
})

test('a binary for another architecture is unsupported-architecture', { skip: process.platform !== 'linux' && 'ELF only' }, async (t) => {
  const { java } = await fixture(t)
  const head = Buffer.alloc(64)
  head.writeUInt32BE(0x7f454c46, 0)
  head[4] = 2
  head[5] = 1
  head.writeUInt16LE(process.arch === 'arm64' ? 62 : 183, 18)
  await writeFile(java, head, { mode: 0o755 })
  assert.equal(diagnoseCommand(java, { run: ok }).code, 'unsupported-architecture')
})

test('missing shared libraries are libraries-missing', async (t) => {
  const { java } = await fixture(t)
  const run = () => ({ status: 127, stderr: 'java: error while loading shared libraries: libz.so.1: cannot open shared object file\n' })
  const result = diagnoseCommand(java, { run })
  assert.equal(result.code, 'libraries-missing')
  assert.match(result.detail, /libz/)
})

test('an older Java is unsupported-version', async (t) => {
  const { java } = await fixture(t)
  const result = diagnoseCommand(java, { run: () => ({ status: 0, stderr: 'openjdk version "17.0.9"\n' }) })
  assert.deepEqual([result.code, result.version], ['unsupported-version', 17])
})

test('a Java that does not answer is startup-timeout', async (t) => {
  const { java } = await fixture(t)
  assert.equal(diagnoseCommand(java, { run: () => ({ error: Object.assign(new Error('t'), { code: 'ETIMEDOUT' }) }) }).code, 'startup-timeout')
  assert.equal(diagnoseCommand(java, { run: () => ({ status: null, signal: 'SIGTERM' }) }).code, 'startup-timeout')
})

test('any other failure is startup-failed with a bounded excerpt', async (t) => {
  const { java } = await fixture(t)
  const result = diagnoseCommand(java, { run: () => ({ status: 1, stderr: 'x'.repeat(5000) }) })
  assert.equal(result.code, 'startup-failed')
  assert.ok(result.detail.length <= 300)
  for (const code of ['java-missing', 'java-permission-denied', 'directory-traversal-denied', 'unsupported-architecture', 'libraries-missing', 'unsupported-version', 'startup-timeout', 'startup-failed']) assert.ok(JAVA_CODES.includes(code))
})

test('excerpts keep the last lines and drop control characters', () => {
  assert.equal(excerpt('a\nb\x1b[31m\nc\nd\n'), 'b[31m | c | d')
})
