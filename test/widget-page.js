// One Electerm with this extension in a directory of its own, and a browser that
// reaches nothing else: every vendor's script is a stand-in of the test.
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { host } from './host.js'
import { functionalLimits } from './limits-env.js'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')
export const password = 'widgets-test-password'
export const vendors = ['turnstile', 'hcaptcha', 'recaptcha', 'geetest', 'tencent']

// types: CAPTCHA_TYPE. sdks: { host of a vendor's script: its stand-in }.
// frame(origin): the page of a stand-in's own frame. verify: whether a vendor
// accepts an answer.
export async function open(t, types, { sdks, frame = () => '', verify = 'async () => true' }) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-widgets-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), `
    import { createExtension } from ${JSON.stringify(new URL('../index.js', import.meta.url).href)}
    const real = Date.now
    let shift = 0
    Date.now = () => real() + shift
    process.on('message', (message) => { shift += message.shift; process.send({ shifted: shift }) })
    export const extensions = [createExtension(process.env, {
      cloudProviders: Object.fromEntries(${JSON.stringify(vendors)}.map(type => [type, { publicConfig: { sitekey: 'fixture', captchaAppId: 'fixture', captchaId: 'fixture', tencentRegion: 'cn' }, verify: ${verify} }]))
    })]
  `)
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ...functionalLimits, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: join(dir, 'settings'), NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1', CAPTCHA_TYPE: types }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
  t.after(async () => {
    if (child.exitCode !== null || child.signalCode) return
    const exited = once(child, 'exit')
    child.kill('SIGKILL')
    await exited
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited: ' + code)
  })])
  const origin = 'http://127.0.0.1:' + port
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  const context = await browser.newContext({ locale: 'en-US', viewport: { width: 900, height: 1300 } })
  const refused = []
  await context.route(url => url.origin !== origin, (route) => {
    const { host: name, pathname } = new URL(route.request().url())
    if (pathname === '/recaptcha/widget') return route.fulfill({ contentType: 'text/html', body: frame(origin) })
    return sdks[name] ? route.fulfill({ contentType: 'application/javascript', body: sdks[name] }) : route.abort()
  })
  context.on('page', page => page.on('console', message => /Content Security Policy/.test(message.text()) && refused.push(message.text())))
  const later = async (seconds) => {
    const shifted = once(child, 'message')
    child.send({ shift: seconds * 1000 })
    await shifted
  }
  return { context, origin, later, refused }
}
