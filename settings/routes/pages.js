// The console page, its assets and the window for commercial CAPTCHA tests.
import { files, route } from './context.js'

// Only the vendors' own hosts, and only on the test window.
const vendorOrigins = 'https://challenges.cloudflare.com https://*.hcaptcha.com https://www.google.com https://www.recaptcha.net https://*.gstatic.com https://*.captcha.qcloud.com https://*.qq.com https://*.tencent.com https://global.turing.captcha.gtimg.com https://turing.captcha.gtimg.com https://www.tycaptcha.com https://www.turingfraud.net https://*.geetest.com https://*.geevisit.com'

export function mountPages(app, ctx) {
  const { base, bootstrap, headers, manage, protect, runtime } = ctx
  app.get(route, ...protect, (req, res) => {
    if (!req.path.endsWith('/')) return res.redirect(302, base + route + '/')
    res.set('Content-Security-Policy', 'default-src \'none\'; script-src \'self\' \'wasm-unsafe-eval\'; style-src \'self\' \'unsafe-inline\'; connect-src \'self\'; img-src \'self\' data: blob:; frame-src \'self\'; worker-src \'self\' blob:; font-src \'self\' data:; base-uri \'none\'; form-action \'none\'; frame-ancestors \'none\'').sendFile(files['native.html'])
  })
  // Where commercial CAPTCHAs are tested: a window of its own, never a part
  // of the console. The vendors' widgets need a real origin (their own
  // frames, too, lose theirs inside an opaque sandbox and then fail), so
  // this document is same-origin, and what a vendor's script may do in it is
  // limited instead: no opener, no popups, no frame of this origin, and of
  // this server's API only api/test/, which cannot read or change a setting.
  app.get(route + '/test-window.html', ...manage, (req, res) => {
    const self = bootstrap.PUBLIC_ORIGIN || (/^[a-z0-9.:[\]-]{1,255}$/i.test(req.headers.host || '') ? req.headers.host : null)
    if (!self) return res.sendStatus(400)
    res.set('Cross-Origin-Opener-Policy', 'same-origin')
    res.set('Content-Security-Policy', [
      'default-src \'none\'',
      'script-src \'self\' \'wasm-unsafe-eval\' ' + vendorOrigins,
      'style-src \'self\' \'unsafe-inline\' ' + vendorOrigins,
      'connect-src ' + self + base + route + '/api/test/ ' + vendorOrigins,
      'img-src data: blob: ' + vendorOrigins,
      'frame-src ' + self + base + '/api/login/client/ ' + vendorOrigins,
      'worker-src blob:',
      'font-src data: ' + vendorOrigins,
      'base-uri \'none\'',
      'form-action \'none\'',
      'frame-ancestors \'none\'',
      'sandbox allow-scripts allow-same-origin allow-forms'
    ].join('; '))
    res.sendFile(files['test-window.html'])
  })
  app.get(route + '/test-window.js', ...manage, (req, res) => res.sendFile(files['isolated-test.js']))
  for (const name of ['native.js', 'native.css']) app.get(route + '/' + name, ...protect, (req, res) => res.sendFile(files[name]))
  // Host repair's loopback-only proof probe returns no configuration or IP data.
  app.get(route + '/proxy-check', headers, (req, res) => res.status(runtime.proxyProbe(req) ? 204 : 404).end())
}
