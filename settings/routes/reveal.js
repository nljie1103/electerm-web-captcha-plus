// Show one hidden value, with an audit entry. Needs the password once in this
// session (elevated in context.js), also where the console itself does not.
import { route } from './context.js'
import { configuredFieldValue, savedCommercialCredentials } from '../field-status.js'

export function mountReveal(app, ctx) {
  const { bootstrap, change, changeLimit, elevated, failed, open, err } = ctx
  app.post(route + '/api/reveal-provider', ...change, elevated, changeLimit, (req, res) => {
    let store
    try {
      store = open()
      const saved = store.read()
      if (saved.revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const credentials = savedCommercialCredentials(req.body.provider, saved.value)
      store.recordAudit('provider-secret-reveal', saved.revision)
      res.json({ credentials })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/reveal-field', ...change, elevated, changeLimit, (req, res) => {
    let store
    try {
      store = open()
      const saved = store.read()
      if (saved.revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const result = configuredFieldValue(req.body.field, bootstrap, saved.value)
      if (!result) return err(res, 404, 'field-not-configured')
      store.recordAudit(result.deployment ? 'deployment-field-reveal' : 'credential-field-reveal', saved.revision)
      res.json({ value: result.value })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
}
