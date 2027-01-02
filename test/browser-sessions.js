// Two browsers on a real host: a stricter policy saved in one signs the other
// out, after a confirmation that says so, and closes its terminals.
import assert from 'node:assert/strict'
import { fork } from 'node:child_process'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import { host } from './host.js'
import { requireTool } from './tools.js'
import { createTotp } from '../login/totp.js'

const { chromium } = requireTool('playwright')
const password = 'sessions-fixture-password'

test('a stricter policy signs other browsers out and says so first', { timeout: 90000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-sessions-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  for (const name of ['home', 'db']) await mkdir(join(dir, name), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import {createExtension} from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions=[createExtension()]')
  const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: {
    ...process.env,
    ELECTERM_WEB_DIR: host,
    NODE_ENV: 'production',
    HOST: '127.0.0.1',
    PUBLIC_ORIGIN: '',
    ENABLE_AUTH: '1',
    SERVER_PASS: password,
    HOME: join(dir, 'home'),
    DB_PATH: join(dir, 'db'),
    CAPTCHA_SETTINGS_DIR: join(dir, 'private-settings'),
    BASE_PATH: '/terminal',
    DISABLE_LOCAL_TERMINAL: '1',
    CAPTCHA_TYPE: 'none'
  }, stdio: ['ignore', 'inherit', 'inherit', 'ipc'] })
  t.after(async () => {
    if (child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
  })
  const [{ port }] = await Promise.race([once(child, 'message'), once(child, 'exit').then(([code]) => {
    throw new Error('Host exited ' + code)
  })])
  const base = 'http://127.0.0.1:' + port + '/terminal'
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  // Each one has its own cookies.
  async function signIn(locale) {
    const page = await (await browser.newContext({ locale })).newPage()
    await page.route(/^https?:\/\//, route => new URL(route.request().url()).origin === new URL(base).origin ? route.continue() : route.abort())
    const socket = page.waitForEvent('websocket')
    await page.goto(base + '/')
    await page.getByPlaceholder(locale === 'zh-CN' ? '密码' : 'Password', { exact: true }).fill(password)
    await page.keyboard.press('Enter')
    return { page, socket: await socket, status: async () => (await page.request.get(base + '/api/get-constants')).status() }
  }
  const other = await signIn('en-US')
  const closed = other.socket.waitForEvent('close', { timeout: 30000 })
  const admin = await signIn('zh-CN')
  assert.deepEqual([await other.status(), await admin.status()], [200, 200])

  const { page } = admin
  page.setDefaultTimeout(8000)
  await page.goto(base + '/captcha-settings/')
  await page.getByLabel('Electerm 登录密码', { exact: true }).fill(password)
  await page.getByRole('button', { name: '进入安全控制台', exact: true }).click()
  await page.getByRole('navigation', { name: '设置导航' }).getByRole('button', { name: '二次验证', exact: true }).click()
  await page.getByRole('switch', { name: '启用二次验证', exact: true }).click()
  await page.getByRole('switch', { name: '身份验证器（TOTP）', exact: true }).click()
  await page.getByRole('button', { name: '手动输入密钥', exact: true }).click()
  const secret = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
  await page.getByLabel('身份验证器 Base32 密钥', { exact: true }).fill(secret)
  const code = page.getByLabel('六位动态验证码', { exact: true })
  const save = page.getByRole('button', { name: '确认绑定并保存', exact: true })
  const ask = page.getByRole('dialog').filter({ hasText: '此修改会结束已有的登录' })

  // Declined: nothing is saved and nobody is signed out.
  await code.fill(createTotp(secret).generate())
  await save.click()
  await ask.getByText('有 1 个已登录的浏览器不符合新要求').waitFor()
  assert.equal(await ask.getByText('其中包括当前浏览器').count(), 0)
  await ask.getByRole('button', { name: '取 消' }).or(ask.getByRole('button', { name: '取消' })).click()
  await ask.waitFor({ state: 'detached' })
  assert.equal(await other.status(), 200)

  await code.fill(createTotp(secret).generate())
  await save.click()
  await ask.getByRole('button', { name: '保存并退出这些登录', exact: true }).click()
  await page.getByText('已退出 1 个不符合新要求的登录。').waitFor()
  await closed
  assert.deepEqual([await other.status(), await admin.status()], [401, 200])
})
