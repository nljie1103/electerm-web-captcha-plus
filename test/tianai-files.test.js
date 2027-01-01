// The files of the built-in Tianai as the extension's own programs judge them:
// scripts/check-runtime.js, scripts/install-runtime.js, the check before every
// start of the service and the Java runtime's record. Run in a copy of the
// extension, with files that are missing, empty, cut off or of another shape.
// The installer judges the same files in test/test_tianai_location.py.
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { chmodSync, cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, truncateSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { createRuntimeVerifier, manifestOf } from '../runtime/java.js'

const root = fileURLToPath(new URL('..', import.meta.url))
const java = '#!/bin/sh\necho \'openjdk version "21.0.13"\' >&2\n'

async function copy(t) {
  const dir = mkdtempSync(join(tmpdir(), 'tianai-files-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  for (const name of ['package.json', 'captcha', 'failure-log.js', 'runtime', 'scripts']) cpSync(join(root, name), join(dir, name), { recursive: true })
  symlinkSync(join(root, 'node_modules'), join(dir, 'node_modules'))
  const jre = join(dir, '.runtime', 'jre')
  mkdirSync(join(jre, 'bin'), { recursive: true })
  writeFileSync(join(jre, 'bin', 'java'), java)
  chmodSync(join(jre, 'bin', 'java'), 0o755)
  const manifest = join(dir, '.runtime', 'jre.manifest.json')
  writeFileSync(manifest, JSON.stringify(await manifestOf(jre)))
  const run = name => spawnSync(process.execPath, [join(dir, 'scripts', name)], { cwd: dir, encoding: 'utf8', env: { PATH: '/usr/bin:/bin', CAPTCHA_PLUS_LANG: 'zh', HTTPS_PROXY: '', https_proxy: '' } })
  return { dir, jre, manifest, run, jar: join(dir, 'runtime', 'tianai-service.jar'), sums: join(dir, 'runtime', 'SHA256SUMS') }
}

const damage = {
  'service file cut off': f => truncateSync(f.jar, 1000),
  'service file empty': f => truncateSync(f.jar, 0),
  'service file missing': f => rmSync(f.jar),
  'checksum empty': f => writeFileSync(f.sums, ''),
  'checksum cut off': f => truncateSync(f.sums, 20),
  'checksum of another shape': f => writeFileSync(f.sums, 'null\n'),
  'checksum missing': f => rmSync(f.sums)
}

test('a damaged service file or checksum: no Java is installed for it, and the way out is named', async (t) => {
  const whole = await copy(t)
  assert.equal(whole.run('check-runtime.js').status, 0)
  assert.match(whole.run('install-runtime.js').stdout, /Java 运行时已就绪/)
  for (const [name, change] of Object.entries(damage)) {
    const f = await copy(t)
    change(f)
    const before = readFileSync(join(f.jre, 'bin', 'java'), 'utf8')
    for (let round = 0; round < 2; round++) {
      const checked = f.run('check-runtime.js')
      assert.deepEqual([checked.status, checked.stderr], [2, ''], name)
      const installed = f.run('install-runtime.js')
      assert.deepEqual([installed.status, installed.stderr], [65, ''], name)
      assert.match(installed.stdout, /未安装 Java 运行时。请重新安装当前版本的 CAPTCHA Plus：electerm-captcha repair/)
    }
    assert.equal(readFileSync(join(f.jre, 'bin', 'java'), 'utf8'), before, name)
    // The service itself says the same instead of starting.
    const { createManagedTianai } = await import(pathToFileURL(join(f.dir, 'runtime', 'managed-tianai.js')))
    const service = createManagedTianai({ java: () => '/usr/bin/java', environment: () => ({ state: 'supported' }), integrity: async () => ({ ok: true }), spawnProcess: () => assert.fail('started') })
    await assert.rejects(service.generate('SLIDER'))
    assert.equal(service.status().lastError.code, 'jar-checksum', name)
    await service.stop()
  }
})

test('a record of the Java files that proves nothing is not taken for a whole runtime', async (t) => {
  const f = await copy(t)
  const verify = createRuntimeVerifier({ dir: f.jre, manifest: f.manifest })
  const good = JSON.parse(readFileSync(f.manifest, 'utf8'))
  assert.deepEqual(await verify(), { ok: true })
  const entry = good.files['bin/java']
  for (const text of [
    '',
    'null',
    '[]',
    '7',
    '{"version":1',
    '{}',
    ...[null, [], {}, 'x', { release: entry }, { 'bin/java': null }, { 'bin/java': { ...entry, size: '4' } }, { 'bin/java': { ...entry, sha256: null } }, { 'bin/java': { ...entry, exec: undefined } }, { 'bin/java': entry, '../x': entry }].map(files => JSON.stringify({ version: 1, files })),
    JSON.stringify({ ...good, version: 2 })
  ]) {
    writeFileSync(f.manifest, text)
    assert.deepEqual(await verify(), { ok: false, code: 'runtime-unverified' }, text)
    assert.equal(f.run('check-runtime.js').status, 1, text)
  }
  rmSync(f.manifest)
  assert.equal((await verify()).code, 'runtime-unverified')
  writeFileSync(f.manifest, JSON.stringify(good))
  assert.deepEqual(await verify(), { ok: true })
})
