// Host-managed state of a Docker deployment, mounted read-only into the
// container by the installer (/opt/electerm-captcha-plus-host):
//   deployment.json   how this container is deployed (for exact host commands)
//   proxy-trust.env   the proxy trust a verified repair wrote
// Values the container environment already sets win, so an administrator's
// explicit Compose setting is never overridden. A missing or malformed file
// changes nothing: without trust every visitor gets the CAPTCHA.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const trustKeys = ['PLUS_LOGIN_IP_SOURCE', 'PLUS_TRUSTED_PROXY_IPS', 'PLUS_TRUSTED_PROXY_TOKEN']

function read(file) {
  try {
    return readFileSync(file, 'utf8')
  } catch {
    return null
  }
}

export function loadHostState(dir, env = process.env) {
  const deployment = read(join(dir, 'deployment.json'))
  if (deployment) {
    try {
      const { compose, service } = JSON.parse(deployment)
      env.PLUS_DEPLOYMENT ??= 'docker'
      if (typeof compose === 'string') env.PLUS_DEPLOYMENT_COMPOSE ??= compose
      if (typeof service === 'string') env.PLUS_DEPLOYMENT_SERVICE ??= service
    } catch {
      console.error('CAPTCHA Plus: ignoring a malformed deployment.json')
    }
  }
  const trust = read(join(dir, 'proxy-trust.env'))
  if (!trust) return
  const values = {}
  for (const line of trust.split('\n')) {
    if (!line || line.startsWith('#')) continue
    const at = line.indexOf('=')
    const key = line.slice(0, at)
    if (at < 1 || !trustKeys.includes(key) || key in values) {
      console.error('CAPTCHA Plus: ignoring a malformed proxy-trust.env')
      return
    }
    values[key] = line.slice(at + 1)
  }
  if (Object.keys(values).length !== trustKeys.length) {
    console.error('CAPTCHA Plus: ignoring an incomplete proxy-trust.env')
    return
  }
  for (const key of trustKeys) env[key] ??= values[key]
}
