// Reveal one hidden value after password reauthorization, with an audit entry.
import { route } from './context.js'
import { configuredFieldValue, savedCommercialCredentials } from '../field-status.js'

export function mountReveal(app, ctx) {
  const { bootstrap, failed, open, err, proofLimit, protect, reauthorize } = ctx
  app.post(route + '/api/reveal-provider', ...protect, reauthorize, proofLimit, (req, res) => {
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
  app.post(route + '/api/reveal-field', ...protect, reauthorize, proofLimit, (req, res) => {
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
