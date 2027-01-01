// Online update and proxy repair requests, handed to the host update agent.
// They start work outside this process: besides the authorization the host
// gave its agent, they need the password once in this session (elevated).
import { route } from './context.js'
import { logFailure } from '../../failure-log.js'
import { currentVersion } from '../updates.js'

export function mountUpdates(app, ctx) {
  const { change, checkRelease, elevated, err, manage, proofLimit, runtime, updateQueue } = ctx
  // What the host's task service last wrote, and what this process knows
  // better: without a trusted proxy no repair is in force, whatever a task
  // that ended earlier (or a service removed since) reports.
  const hostTask = () => {
    const status = updateQueue.status()
    if (runtime.proxyTrusted() || status.proof?.state === 'restored') return status
    return { ...status, proof: { state: 'off', at: null, checked: null, full: status.proof?.full, domains: [], refused: [], listed: false } }
  }
  app.get(route + '/api/update', ...manage, async (_req, res) => {
    try {
      res.json({ ...await checkRelease(), agent: hostTask() })
    } catch (e) {
      logFailure('updates', 'release-unavailable', e)
      res.status(503).json({ error: 'release-unavailable', currentVersion })
    }
  })
  app.get(route + '/api/update/status', ...manage, (_req, res) => res.json(hostTask()))
  app.post(route + '/api/update/start', ...change, elevated, proofLimit, async (req, res) => {
    if (req.body.backupConfirmed !== true) return err(res, 400, 'backup-required')
    try {
      const release = await checkRelease()
      if (!release.updateAvailable || req.body.tag !== release.latest?.tag) return err(res, 409, 'no-stable-update')
      return res.status(202).json(updateQueue.enqueue(release.latest.tag))
    } catch (e) {
      logFailure('updates', 'update-unavailable-or-busy', e)
      return err(res, 503, 'update-unavailable-or-busy')
    }
  })
  app.post(route + '/api/proxy-repair/start', ...change, elevated, proofLimit, (req, res) => {
    if (Object.keys(req.body).sort().join(',') !== 'backupConfirmed,directProxyConfirmed' || req.body.backupConfirmed !== true || req.body.directProxyConfirmed !== true) return err(res, 400, 'repair-confirmation-required')
    const agent = updateQueue.status()
    if (!agent.available || !agent.repairDomain) return err(res, 503, 'repair-not-authorized')
    // The console is open on one of the domains the repair covers. The host
    // has already checked that the origin is its own.
    const origin = URL.canParse(req.headers.origin) ? new URL(req.headers.origin) : null
    if (origin?.protocol !== 'https:' || !agent.repairDomains.includes(origin.hostname)) return err(res, 403, 'repair-origin-mismatch')
    if (runtime.ipStatus(req).currentIp) return err(res, 409, 'ip-already-verified')
    try {
      return res.status(202).json(updateQueue.enqueueRepair())
    } catch (e) {
      logFailure('updates', 'repair-unavailable-or-busy', e)
      return err(res, 503, 'repair-unavailable-or-busy')
    }
  })
}
