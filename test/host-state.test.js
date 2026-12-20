import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { loadHostState } from '../host-state.js'

const trust = '# Managed\nPLUS_LOGIN_IP_SOURCE=trusted-proxy\nPLUS_TRUSTED_PROXY_IPS=192.0.2.254\nPLUS_TRUSTED_PROXY_TOKEN=' + 'a'.repeat(64) + '\n'

test('host state fills the deployment and proxy trust without overriding explicit settings', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'host-state-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  writeFileSync(join(dir, 'deployment.json'), JSON.stringify({ compose: '/srv/app/docker-compose.yaml', service: 'electerm-web' }))
  writeFileSync(join(dir, 'proxy-trust.env'), trust)
  const env = {}
  loadHostState(dir, env)
  assert.deepEqual(env, {
    PLUS_DEPLOYMENT: 'docker',
    PLUS_DEPLOYMENT_COMPOSE: '/srv/app/docker-compose.yaml',
    PLUS_DEPLOYMENT_SERVICE: 'electerm-web',
    PLUS_LOGIN_IP_SOURCE: 'trusted-proxy',
    PLUS_TRUSTED_PROXY_IPS: '192.0.2.254',
    PLUS_TRUSTED_PROXY_TOKEN: 'a'.repeat(64)
  })
  const explicit = { PLUS_LOGIN_IP_SOURCE: 'disabled' }
  loadHostState(dir, explicit)
  assert.equal(explicit.PLUS_LOGIN_IP_SOURCE, 'disabled')
})

test('missing, malformed or partial host state changes nothing', (t) => {
  const dir = mkdtempSync(join(tmpdir(), 'host-state-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  const env = {}
  loadHostState(dir, env)
  assert.deepEqual(env, {})
  writeFileSync(join(dir, 'deployment.json'), '{')
  for (const text of [trust.replace(/^PLUS_TRUSTED_PROXY_TOKEN=.*$/m, ''), trust + 'OTHER=1\n', trust + 'PLUS_LOGIN_IP_SOURCE=direct\n']) {
    writeFileSync(join(dir, 'proxy-trust.env'), text)
    const errors = []
    const original = console.error
    console.error = message => errors.push(message)
    try {
      loadHostState(dir, env)
    } finally {
      console.error = original
    }
    assert.deepEqual(env, {})
    assert.ok(errors.length >= 1)
  }
})
