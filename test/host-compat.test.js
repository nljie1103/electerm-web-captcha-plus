// Every assumption in host-compat.js and scripts/manager/host_compat.py,
// checked against the pinned host this suite runs with (ELECTERM_WEB_DIR).
import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { existsSync, readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { host } from './host.js'
import { hostFiles, loginHook, sessionBinding, sessionCookie } from '../host-compat.js'
import { createExtension } from '../index.js'
import { hostProblems } from '../host-guard.js'

test('the host has the files the extension and installers identify it by', () => {
  for (const file of Object.values(hostFiles)) assert.ok(existsSync(join(host, file)), file)
  assert.match(readFileSync(join(host, hostFiles.extensions), 'utf8'), new RegExp(`\\b${loginHook}\\b`))
})

test('the installers check the same host files', () => {
  const python = readFileSync(new URL('../scripts/manager/host_compat.py', import.meta.url), 'utf8')
  const value = name => new RegExp(`^${name} = '([^']*)'$`, 'm').exec(python)?.[1]
  assert.deepEqual(
    { browserAuth: value('BROWSER_AUTH'), extensions: value('EXTENSIONS'), appEntry: value('APP_ENTRY'), server: value('SERVER'), loginHook: value('LOGIN_HOOK') },
    { ...hostFiles, loginHook }
  )
})

test('a host login issues the session cookie the management API binds to', async (t) => {
  const requireHost = createRequire(join(host, 'package.json'))
  const express = requireHost('express')
  const { createBrowserAuth } = await import(pathToFileURL(join(host, hostFiles.browserAuth)))
  const app = express()
  const server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  const settings = { ENABLE_AUTH: '1', HOST: '127.0.0.1', PORT: server.address().port, SERVER_PASS: '1', PUBLIC_ORIGIN: 'https://terminal.example' }
  const auth = createBrowserAuth(settings, '/app', { loginExtension: createExtension(settings).login })
  app.use(express.json())
  app.post('/app/login', auth.login)
  const response = await fetch(`http://127.0.0.1:${server.address().port}/app/login`, {
    method: 'POST',
    headers: { 'origin': settings.PUBLIC_ORIGIN, 'content-type': 'application/json' },
    body: JSON.stringify({ password: '1' })
  })
  assert.equal(response.status, 200)
  const cookie = response.headers.get('set-cookie').split(';')[0]
  assert.ok(cookie.startsWith(sessionCookie + '='), cookie.split('=')[0])
  assert.equal(sessionBinding({ headers: { cookie: 'other=1; ' + cookie } }), cookie)
  assert.equal(sessionBinding({ headers: { cookie: sessionCookie + '=short' } }), undefined)
})

test('the startup guard accepts this host', () => {
  assert.deepEqual(hostProblems(host), [])
})
