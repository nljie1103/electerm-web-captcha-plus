// Authenticated management routes under /captcha-settings, mounted through
// the host's appExtend. Each group lives in settings/routes/.
import { createRouteContext } from './routes/context.js'
import { mountPages } from './routes/pages.js'
import { mountPolicy } from './routes/policy.js'
import { mountReveal } from './routes/reveal.js'
import { mountSession } from './routes/session.js'
import { mountTests } from './routes/tests.js'
import { mountUpdates } from './routes/updates.js'

export function mountSettings(app, requireSession, bootstrap, runtime, options = {}) {
  if (runtime.revision() === null) return
  // The host's requireSession is a no-op when host authentication is off.
  // Require the actual host process to use the same authentication settings.
  if (!['1', 'true'].includes(process.env.ENABLE_AUTH) || process.env.SERVER_PASS !== bootstrap.SERVER_PASS) throw new Error('Managed settings require matching host authentication')
  const ctx = createRouteContext(requireSession, bootstrap, runtime, options)
  mountPages(app, ctx)
  mountSession(app, ctx)
  mountPolicy(app, ctx)
  mountUpdates(app, ctx)
  mountReveal(app, ctx)
  mountTests(app, ctx)
}
