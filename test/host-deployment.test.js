import test from 'node:test'
import assert from 'node:assert/strict'
import { hostDeployment } from '../settings/host-deployment.js'
import { authorizeRepairCommand } from '../settings/repair-command.js'
import { proxyRepairState } from '../settings/proxy-repair-state.js'

const container = { inContainer: () => true }
const bare = { inContainer: () => false }

test('the console knows its deployment from the installer override', () => {
  assert.deepEqual(hostDeployment({ PLUS_DEPLOYMENT: 'docker', PLUS_DEPLOYMENT_COMPOSE: '/www/server/panel/data/compose/example-project/docker-compose.yaml', PLUS_DEPLOYMENT_SERVICE: 'electerm-web' }, bare), { mode: 'docker', compose: '/www/server/panel/data/compose/example-project/docker-compose.yaml', service: 'electerm-web' })
  assert.deepEqual(hostDeployment({}, container), { mode: 'docker', compose: null, service: null })
  assert.deepEqual(hostDeployment({}, bare), { mode: 'source', compose: null, service: null })
  for (const compose of ['relative/compose.yaml', '/a/../etc/x', '/a b/compose.yaml', '/a;rm -rf/compose.yaml']) {
    assert.equal(hostDeployment({ PLUS_DEPLOYMENT: 'docker', PLUS_DEPLOYMENT_COMPOSE: compose }, bare).compose, null, compose)
  }
  assert.equal(hostDeployment({ PLUS_DEPLOYMENT: 'docker', PLUS_DEPLOYMENT_SERVICE: 'web;id' }, bare).service, null)
})

test('the authorization command matches the deployment', () => {
  const base = 'curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.9.0/bootstrap.sh | bash -s -- '
  // The reported production case: Docker under BaoTa was told to run the source command.
  assert.equal(authorizeRepairCommand({ host: { mode: 'docker', compose: '/www/server/panel/data/compose/example-project/docker-compose.yaml', service: 'electerm-web' }, version: '0.9.0', domain: 'electerm.example.com' }), base + 'docker authorize-repair --compose-file /www/server/panel/data/compose/example-project/docker-compose.yaml --service electerm-web --domain electerm.example.com')
  assert.equal(authorizeRepairCommand({ host: { mode: 'docker', compose: null, service: null }, version: '0.9.0', domain: 'a.example.com' }), base + 'docker authorize-repair --compose-file /path/to/docker-compose.yaml --domain a.example.com')
  assert.equal(authorizeRepairCommand({ host: { mode: 'source' }, version: '0.9.0', domain: 'a.example.com' }), base + 'source authorize-repair --domain a.example.com')
  assert.equal(authorizeRepairCommand({ host: { mode: 'source' }, version: 'dev', domain: 'a.example.com' }), '')
  assert.equal(authorizeRepairCommand({ host: { mode: 'source' }, version: '0.9.0', domain: 'localhost' }), '')
  assert.equal(authorizeRepairCommand({ host: { mode: 'source' }, version: '0.9.0', domain: 'a.example.com;id' }), '')
})

test('reverse proxy states', () => {
  const state = (ipStatus, agent, whitelistEnabled) => proxyRepairState({ ipStatus, agent, whitelistEnabled })
  assert.equal(state({ source: 'disabled', reason: 'disabled' }), 'not-configured')
  assert.equal(state({ source: 'disabled', reason: 'disabled' }, null, true), 'configuration-required')
  assert.equal(state({ source: 'direct', reason: 'local-proxy-peer', peer: '192.0.2.254' }), 'configuration-required')
  assert.equal(state({ source: 'trusted-proxy', reason: 'untrusted-peer' }), 'configured-unverified')
  assert.equal(state({ source: 'trusted-proxy', reason: 'proxy-proof-missing' }), 'degraded')
  assert.equal(state({ source: 'trusted-proxy', reason: 'verified', currentIp: '203.0.113.24' }), 'verified')
  assert.equal(state({ source: 'trusted-proxy', reason: 'verified', currentIp: '203.0.113.24' }, { operation: 'repair-ip', state: 'failed' }), 'repair-failed')
})
