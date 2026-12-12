// The console page, its assets and the sandboxed provider test page.
import { files, route } from './context.js'

export function mountPages(app, ctx) {
  const { base, headers, nativeCsp, protect, runtime } = ctx
  app.get(route, ...protect, (req, res) => {
    if (!req.path.endsWith('/')) return res.redirect(302, base + route + '/')
    res.set('Content-Security-Policy', 'default-src \'none\'; script-src \'self\' \'wasm-unsafe-eval\'; style-src \'self\' \'unsafe-inline\'; connect-src \'self\'; img-src \'self\' data: blob:; frame-src \'self\'; worker-src \'self\' blob:; font-src \'self\' data:; base-uri \'none\'; form-action \'none\'; frame-ancestors \'none\'').sendFile(files['native.html'])
  })
  // Public static sandbox document, no session or credentials needed. The
  // browser enforces opaque origin even if opened outside the parent iframe.
  app.get(route + '/isolated-test.html', headers, (req, res) => {
    res.removeHeader('X-Frame-Options')
    res.set('Content-Security-Policy', nativeCsp.replace('frame-ancestors \'none\'', 'frame-ancestors \'self\'') + '; sandbox allow-scripts allow-forms')
    res.sendFile(files['isolated-test.html'])
  })
  app.get(route + '/test-assets/native.css', headers, (req, res) => res.sendFile(files['native.css']))
  app.get(route + '/isolated-test.js', headers, (req, res) => res.sendFile(files['isolated-test.js']))
  for (const name of ['native.js', 'native.css']) app.get(route + '/' + name, ...protect, (req, res) => res.sendFile(files[name]))
  // Host repair's loopback-only proof probe returns no configuration or IP data.
  app.get(route + '/proxy-check', headers, (req, res) => res.status(runtime.proxyProbe(req) ? 204 : 404).end())
}
