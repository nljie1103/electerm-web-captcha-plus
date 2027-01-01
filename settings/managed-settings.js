// Read the persisted security policy at startup and check that the settings
// directory is a private absolute path outside the host's public assets.
import { realpathSync, existsSync } from 'node:fs'
import { isAbsolute, resolve, relative, sep } from 'node:path'
import { createLoginMfa } from '../login/engine.js'
import { endDueChange } from './captcha-change.js'
import { openSecurityStore } from './store.js'

export function readManagedSettings(env, options) {
  if (!env.CAPTCHA_SETTINGS_DIR) return { env, revision: null }
  if (!env.ENABLE_AUTH || !env.SERVER_PASS?.trim()) throw new Error('CAPTCHA_SETTINGS_DIR requires host authentication')
  if (!['1', 'true'].includes(env.ENABLE_AUTH)) throw new Error('Managed CAPTCHA settings require ENABLE_AUTH=1')
  if (!isAbsolute(env.CAPTCHA_SETTINGS_DIR)) throw new Error('CAPTCHA_SETTINGS_DIR must be an absolute private path')
  const protectedRoots = ['dist/assets', 'src/client/statics', 'node_modules'].map(p => resolve(process.cwd(), p))
  const path = resolve(env.CAPTCHA_SETTINGS_DIR)
  const outside = (child, parent) => {
    const rel = relative(parent, child)
    return rel === '..' || rel.startsWith('..' + sep) || isAbsolute(rel)
  }
  // Do not put private keys under the host's public static roots.
  let ancestor = path
  while (!existsSync(ancestor)) ancestor = resolve(ancestor, '..')
  const canonical = resolve(realpathSync(ancestor), relative(ancestor, path))
  if (protectedRoots.some(root => !outside(path, root) || !outside(canonical, existsSync(root) ? realpathSync(root) : root))) throw new Error('CAPTCHA_SETTINGS_DIR must not be under a public asset root')
  // Never allow a saved policy to change host authentication or service addresses.
  const store = openSecurityStore(env.CAPTCHA_SETTINGS_DIR)
  try {
    // A temporary CAPTCHA change that ran out while the service was stopped
    // ends here, before anybody can sign in with it.
    const settings = endDueChange(store, env)
    const effective = { ...env, ...settings.value }
    createLoginMfa(effective, options)
    return { env: effective, revision: settings.revision, settings }
  } finally { store.close() }
}
