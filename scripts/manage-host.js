// Register CAPTCHA Plus with an Electerm Web source host through its config.js.
//
//   install    write the generated config.js (refuses a custom one)
//   status     print the registration state
//   uninstall  remove the generated config.js (keeps a custom one)
//   ensure     before every service start (systemd ExecStartPre): restore a
//              missing registration, refuse to start with a custom config.js
//              that would drop CAPTCHA Plus or with a host that would not
//              enforce it (fail closed)
//   verify     after every service start (ExecStartPost): CAPTCHA Plus must
//              answer on its management route, or the start fails. A process
//              with PLUS_SINGLE_ACTIVE=1 may also be waiting for its turn
import { closeSync, constants, existsSync, fstatSync, openSync, readFileSync, realpathSync, unlinkSync, writeFileSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { request } from 'node:http'
import { parseEnv } from 'node:util'
import { hostFiles } from '../host-compat.js'
import { hostProblems } from '../host-guard.js'
import { say } from './say.js'

const [action, directory] = process.argv.slice(2)
if (!['install', 'status', 'uninstall', 'ensure', 'verify'].includes(action) || !directory || process.argv.length !== 4) {
  console.error('Usage: node scripts/manage-host.js install|status|uninstall|ensure|verify /path/to/electerm-web')
  process.exit(2)
}
const host = realpathSync(resolve(directory))
const config = join(host, 'config.js')
const hostPackage = JSON.parse(readFileSync(join(host, 'package.json'), 'utf8'))
if (hostPackage.name !== 'electerm-web' || !existsSync(join(host, hostFiles.browserAuth))) throw new Error('Expected a compatible Electerm Web source installation')
const entry = new URL('../index.js', import.meta.url)
const guard = new URL('../host-guard.js', import.meta.url)
const header = '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.\n'
const content = header
  + 'import { assertCompatibleHost } from ' + JSON.stringify(guard.href) + '\n'
  + 'import { createExtension } from ' + JSON.stringify(entry.href) + '\n'
  + '// Refuse to start rather than run without CAPTCHA Plus.\n'
  + 'assertCompatibleHost(new URL(\'.\', import.meta.url))\n'
  + 'export const extensions = [createExtension()]\n'
// What releases before 0.9.0 generated; upgraded in place.
const legacy = header + 'import { createExtension } from ' + JSON.stringify(entry.href) + '\nexport const extensions = [createExtension()]\n'

// The registration as it is: its text, null for anything that is not a plain
// file of its own, undefined when there is none. Checked and read as one open
// file.
function registration() {
  let file
  try {
    file = openSync(config, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
  } catch (error) { return error.code === 'ENOENT' ? undefined : null }
  try {
    return fstatSync(file).isFile() ? readFileSync(file, 'utf8') : null
  } finally { closeSync(file) }
}

const text = registration()
const state = text === undefined ? 'absent' : text === content ? 'managed' : text === legacy ? 'legacy' : 'custom'

function built() {
  if (!['./form.js', './client', './settings/native.js'].every(name => existsSync(new URL(name, entry)))) throw new Error('Run npm ci in the extension directory first')
}

function write() {
  // Never through a link that appeared meanwhile.
  if (state === 'legacy') writeFileSync(config, content, { flag: constants.O_WRONLY | constants.O_TRUNC | constants.O_NOFOLLOW })
  else writeFileSync(config, content, { flag: 'wx', mode: 0o600 })
}

if (action === 'status') console.log('Host extension registration: ' + (state === 'legacy' ? 'managed (previous format)' : state))
if (action === 'install') {
  built()
  if (state === 'custom') {
    console.error('Existing config.js preserved. Register the extension manually alongside unrelated extensions:\n' + content.split('\n').slice(1).join('\n'))
    process.exitCode = 1
  } else {
    if (state !== 'managed') write()
    say('Extension registered. Ensure ENABLE_AUTH=1 and a private SERVER_PASS in the host; restart Electerm Web.', '扩展已注册。请确认宿主已设置 ENABLE_AUTH=1 与私有的 SERVER_PASS，并重启 Electerm Web。')
  }
}
if (action === 'uninstall') {
  if (state === 'custom') {
    console.error('Existing custom config.js preserved. Remove only the extension import and createExtension() entry manually.')
    process.exitCode = 1
  } else {
    if (state !== 'absent') unlinkSync(config)
    say('Extension unregistered. Restart the host; encrypted configuration and all host data are preserved.', '扩展已注销。请重启宿主；加密配置与全部宿主数据均已保留。')
  }
}
if (action === 'ensure') {
  built()
  const problems = hostProblems(host)
  if (problems.length) {
    console.error('CAPTCHA Plus: refusing to start; this Electerm Web would not enforce CAPTCHA Plus: ' + problems.join('; '))
    process.exit(1)
  }
  if (state === 'custom') {
    console.error('CAPTCHA Plus: refusing to start; ' + config + ' was replaced and no longer loads CAPTCHA Plus. Restore it with the installer (install.sh source upgrade) or uninstall CAPTCHA Plus.')
    process.exit(1)
  }
  if (state !== 'managed') {
    write()
    console.log('CAPTCHA Plus: registration ' + (state === 'absent' ? 'restored' : 'updated') + ' in ' + config)
  }
}
if (action === 'verify') {
  // The listener the service actually uses: its own environment first.
  const env = existsSync(join(host, '.env')) ? parseEnv(readFileSync(join(host, '.env'), 'utf8')) : {}
  const pid = process.env.MAINPID
  if (/^[0-9]+$/.test(pid || '')) {
    try {
      for (const item of readFileSync(`/proc/${pid}/environ`, 'utf8').split('\0')) {
        const at = item.indexOf('=')
        if (['PORT', 'HOST', 'BASE_PATH', 'DB_PATH', 'CAPTCHA_SETTINGS_DIR', 'PLUS_SINGLE_ACTIVE'].includes(item.slice(0, at))) env[item.slice(0, at)] = item.slice(at + 1)
      }
    } catch {
      // Not readable: the .env values stand.
    }
  }
  const port = Number(env.PORT || 5577)
  const base = (env.BASE_PATH || '').replace(/^\/+|\/+$/g, '')
  // At its own address: another deployment may have this port on 127.0.0.1.
  const address = { '': '127.0.0.1', '0.0.0.0': '127.0.0.1', '::': '::1' }[env.HOST || ''] ?? env.HOST
  const path = (base ? '/' + base : '') + '/captcha-settings/'
  const probe = () => new Promise((resolve) => {
    const req = request({ host: address, port, path, timeout: 1500 }, (res) => {
      res.resume()
      resolve(res.statusCode)
    })
    req.on('error', () => resolve(0))
    req.on('timeout', () => req.destroy())
    req.end()
  })
  // A second process of one site (runtime/instances.js): its port is closed
  // until the first one ends, and CAPTCHA Plus itself keeps it closed.
  const { addressOf, isWaiting } = env.PLUS_SINGLE_ACTIVE === '1' ? await import('../runtime/instances.js') : {}
  const directory = env.CAPTCHA_SETTINGS_DIR || join(env.DB_PATH || 'data', 'captcha-plus')
  const waits = () => {
    try {
      return !!isWaiting?.(resolve(host, directory), addressOf(env))
    } catch { return false }
  }
  // Well within systemd's default start timeout (90 s); a host that answers
  // without CAPTCHA Plus for five seconds fails at once.
  const deadline = Date.now() + 45000
  let status = 0
  let without = 0
  while (Date.now() < deadline && ![401, 403].includes(status) && without < 5) {
    status = await probe()
    if (!status && waits()) {
      say('CAPTCHA Plus: another process is active for these settings; this one waits with its port closed.', 'CAPTCHA Plus：已有另一进程在使用这份设置；当前进程保持端口关闭并等待。')
      process.exit(0)
    }
    if (status) without++
    if (![401, 403].includes(status)) await new Promise(resolve => setTimeout(resolve, 1000))
  }
  if (![401, 403].includes(status)) {
    console.error('CAPTCHA Plus: stopping the service; CAPTCHA Plus did not answer on ' + path + ' (status ' + status + '). Sign-in would not be protected.')
    process.exit(1)
  }
}
