import { existsSync, lstatSync, readFileSync, writeFileSync, unlinkSync, realpathSync } from 'node:fs'
import { resolve, join } from 'node:path'
import { hostFiles } from '../host-compat.js'

const [action, directory] = process.argv.slice(2)
if (!['install', 'status', 'uninstall'].includes(action) || !directory || process.argv.length !== 4) {
  console.error('Usage: node scripts/manage-host.js install|status|uninstall /path/to/electerm-web')
  process.exit(2)
}
const host = realpathSync(resolve(directory))
const config = join(host, 'config.js')
const hostPackage = JSON.parse(readFileSync(join(host, 'package.json'), 'utf8'))
if (hostPackage.name !== 'electerm-web' || !existsSync(join(host, hostFiles.browserAuth))) throw new Error('Expected a compatible Electerm Web source installation')
const entry = new URL('../index.js', import.meta.url)
const content = '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.\nimport { createExtension } from ' + JSON.stringify(entry.href) + '\nexport const extensions = [createExtension()]\n'
let state = 'absent'
if (existsSync(config) || (() => {
  try {
    lstatSync(config)
    return true
  } catch { return false }
})()) {
  const info = lstatSync(config)
  state = info.isFile() && !info.isSymbolicLink() && readFileSync(config, 'utf8') === content ? 'managed' : 'custom'
}
if (action === 'status') console.log('Host extension registration: ' + state)
if (action === 'install') {
  if (!existsSync(new URL('./form.js', entry)) || !existsSync(new URL('./settings/native.js', entry))) throw new Error('Run npm ci in the extension directory first')
  if (state === 'custom') {
    console.error('Existing config.js preserved. Register the extension manually alongside unrelated extensions:\n' + content.split('\n').slice(1).join('\n'))
    process.exitCode = 1
  } else {
    if (state === 'absent') writeFileSync(config, content, { flag: 'wx', mode: 0o600 })
    console.log('Extension registered. Ensure ENABLE_AUTH=1 and a private SERVER_PASS in the host; restart Electerm Web.')
  }
}
if (action === 'uninstall') {
  if (state === 'custom') {
    console.error('Existing custom config.js preserved. Remove only the extension import and createExtension() entry manually.')
    process.exitCode = 1
  } else {
    if (state === 'managed')unlinkSync(config)
    console.log('Extension unregistered. Restart the host; encrypted configuration and all host data are preserved.')
  }
}
