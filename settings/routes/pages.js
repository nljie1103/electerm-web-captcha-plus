// The console page, its assets and the window for commercial CAPTCHA tests.
import { files, route } from './context.js'
import { returnHash } from '../../ui/console-return.js'

// Only the vendors' own hosts, and only on the test window. GeeTest's script
// asks three hosts in turn; the last is a single one of another domain.
const vendorOrigins = 'https://challenges.cloudflare.com https://*.hcaptcha.com https://www.google.com https://www.recaptcha.net https://*.gstatic.com https://*.captcha.qcloud.com https://*.qq.com https://*.tencent.com https://global.turing.captcha.gtimg.com https://turing.captcha.gtimg.com https://www.tycaptcha.com https://www.turingfraud.net https://*.geetest.com https://*.geevisit.com https://gcaptcha4.gsensebot.com'

const signedOut = href => `<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Electerm</title>
<style>:root{color-scheme:light dark}body{margin:0;min-height:100vh;display:grid;place-items:center;font:15px/1.7 system-ui,sans-serif}main{max-width:420px;padding:24px;text-align:center}a{display:inline-block;margin-top:8px;padding:8px 18px;border:1px solid;border-radius:9px;color:inherit;text-decoration:none}</style></head>
<body><main><p>需要登录 Electerm 后才能打开安全控制台。</p><p lang="en">Sign in to Electerm to open the security console.</p><a href="${href.replace(/[&"<>]/g, '')}">登录 / Sign in</a></main></body></html>`

export function mountPages(app, ctx) {
  const { base, bootstrap, headers, manage, protect, runtime } = ctx
  // Opened or reloaded in a browser without a session: still 401, but with a
  // way on instead of one bare word. It says nothing about this deployment.
  const signInPage = (req, res, next) => {
    if (req.accepts(['json', 'html']) !== 'html') return next()
    const send = res.sendStatus.bind(res)
    res.sendStatus = status => status === 401 ? res.status(401).type('html').send(signedOut(base + '/' + returnHash)) : send(status)
    next()
  }
  app.get(route, signInPage, ...protect, (req, res) => {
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
