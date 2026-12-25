// A real Electerm Web session around the console's API: the host's own
// browser-auth.js, its login route and requireSession, with the extension
// mounted as the host mounts it.
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createExtension } from '../index.js'
import { host } from './host.js'
import { functionalLimits } from './limits-env.js'

const requireHost = createRequire(join(host, 'package.json'))
const express = requireHost('express')
const { createBrowserAuth } = await import(pathToFileURL(join(host, 'src/app/lib/browser-auth.js')))
export const origin = 'https://fixture.example'
export const password = 'fixture-only-settings-password'

export async function temporary(t) {
  const path = await mkdtemp(join(tmpdir(), 'captcha-settings-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  return path
}
export async function fixture(t, dir, options = {}, overrides = {}) {
  const env = { ...functionalLimits, ENABLE_AUTH: '1', SERVER_PASS: password, HOST: '127.0.0.1', PUBLIC_ORIGIN: origin, CAPTCHA_TYPE: 'none', CAPTCHA_SETTINGS_DIR: dir, ...overrides }
  const ext = createExtension(env, options)
  const auth = createBrowserAuth(env, '', { loginExtension: ext.login })
  const app = express()
  app.use(express.json())
  app.post('/api/login', auth.login)
  app.post('/api/logout', auth.logout)
  if (auth.challenge)app.post('/api/login/challenge', auth.challenge)
  const beforeAuth = process.env.ENABLE_AUTH, beforePassword = process.env.SERVER_PASS
  process.env.ENABLE_AUTH = env.ENABLE_AUTH
  process.env.SERVER_PASS = env.SERVER_PASS
  try {
    await ext.appExtend(app, auth.requireSession)
  } finally {
    if (beforeAuth === undefined) delete process.env.ENABLE_AUTH; else
      process.env.ENABLE_AUTH = beforeAuth
    if (beforePassword === undefined) delete process.env.SERVER_PASS; else
      process.env.SERVER_PASS = beforePassword
  }
  const server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  let cookie = ''
  const base = 'http://127.0.0.1:' + server.address().port
  async function req(path, body, headers = {}) {
    return fetch(base + path, { method: body === undefined ? 'GET' : 'POST', headers: { origin, cookie, ...(body === undefined ? {} : { 'content-type': 'application/json' }), ...headers }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })
  }
  function setCookie(r) {
    cookie = r.headers.get('set-cookie').split(';')[0]
  }
  // What opening the console takes since v0.15.0: the password once in this
  // Electerm session, unless the setting is off.
  async function enter(login) {
    setCookie(login)
    assert.equal((await req('/captcha-settings/api')).status, 403, 'nothing before the password')
    assert.equal((await req('/captcha-settings/api/session', { password })).status, 200)
  }
  // Another browser on the same host: the same requests, its own cookie.
  const browser = () => {
    let own = ''
    const send = (path, body, headers = {}) => req(path, body, { cookie: own, ...headers })
    return {
      req: send,
      cookie: () => own,
      login: async (body = { password }) => {
        const response = await send('/api/login', body)
        if (response.ok && response.headers.get('set-cookie')) own = response.headers.get('set-cookie').split(';')[0]
        return response
      },
      unlock: (value = password) => send('/captcha-settings/api/session', { password: value })
    }
  }
  return { req, setCookie, enter, browser }
}
