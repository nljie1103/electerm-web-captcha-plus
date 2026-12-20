// How this console is deployed, so it can print exact host commands. The
// Docker installer's override sets PLUS_DEPLOYMENT*; a container without them
// (manual integration) is still recognized, without its Compose file.
import { existsSync } from 'node:fs'

const composePattern = /^\/[A-Za-z0-9._@+/-]{1,4096}$/
const servicePattern = /^[A-Za-z0-9_-]{1,128}$/

export function hostDeployment(env = process.env, { inContainer = () => existsSync('/.dockerenv') || existsSync('/run/.containerenv') } = {}) {
  if (env.PLUS_DEPLOYMENT === 'docker' || inContainer()) {
    const compose = composePattern.test(env.PLUS_DEPLOYMENT_COMPOSE || '') && !env.PLUS_DEPLOYMENT_COMPOSE.split('/').includes('..') ? env.PLUS_DEPLOYMENT_COMPOSE : null
    const service = servicePattern.test(env.PLUS_DEPLOYMENT_SERVICE || '') ? env.PLUS_DEPLOYMENT_SERVICE : null
    return { mode: 'docker', compose, service }
  }
  return { mode: 'source', compose: null, service: null }
}
