import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
const script = fileURLToPath(new URL('../scripts/manage-host.js', import.meta.url))
test('installer registers and unregisters only its own config, preserves unrelated host config and data', (t) => {
  const root = mkdtempSync(join(tmpdir(), 'ext-installer-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  mkdirSync(join(root, 'src/app/lib'), { recursive: true })
  writeFileSync(join(root, 'package.json'), '{"name":"electerm-web"}')
  writeFileSync(join(root, 'src/app/lib/browser-auth.js'), '')
  const config = join(root, 'config.js'), data = join(root, 'private-data.fixture')
  writeFileSync(data, 'preserve')
  const run = action => spawnSync(process.execPath, [script, action, root], { encoding: 'utf8' })
  assert.equal(run('install').status, 0)
  const original = readFileSync(config, 'utf8')
  assert.match(original, /createExtension/)
  assert.equal(run('install').status, 0)
  assert.equal(readFileSync(config, 'utf8'), original)
  assert.match(run('status').stdout, /managed/)
  assert.equal(run('uninstall').status, 0)
  assert.equal(existsSync(config), false)
  assert.equal(readFileSync(data, 'utf8'), 'preserve')
  writeFileSync(config, '// custom\n')
  assert.equal(run('install').status, 1)
  assert.equal(run('uninstall').status, 1)
  assert.equal(readFileSync(config, 'utf8'), '// custom\n')
})
