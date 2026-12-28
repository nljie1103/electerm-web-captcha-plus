// The login page's built files (scripts/build.js, client/), served to
// visitors who have not signed in. A fixed list read once at startup: no
// path from a request ever reaches the file system. Each name contains the
// hash of its content, so browsers and proxies may keep a file for good and
// an upgrade can never mix old and new files: the login form names the files
// of its own build. Challenges, answers and settings are never served here.
import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const builtName = /^(?:[A-Za-z0-9_-]+-[A-Z0-9]{8}\.js|frame-[a-f0-9]{16}\.html)$/
export const clientDirectory = fileURLToPath(new URL('../client/', import.meta.url))
const sha256 = (value, encoding) => createHash('sha256').update(value).digest(encoding)

// The Tianai document runs only its own two scripts, named by their hashes,
// in an opaque origin without network access.
// scripts/tianai-frame.js writes exactly these two marks around each; a script
// the marks do not find has no hash and is refused by the browser.
const [opening, closing] = ['<script>', '</script>']
export function inlineScripts(html) {
  const found = []
  for (let at = html.indexOf(opening); at !== -1;) {
    const from = at + opening.length
    const to = html.indexOf(closing, from)
    if (to === -1) throw new Error('The login page is not built correctly. Run npm run build in the extension directory.')
    found.push(html.slice(from, to))
    at = html.indexOf(opening, to + closing.length)
  }
  return found
}
function framePolicy(html) {
  const scripts = inlineScripts(html).map(code => '\'sha256-' + sha256(code, 'base64') + '\'')
  return 'sandbox allow-scripts; default-src \'none\'; script-src ' + scripts.join(' ') + ' \'wasm-unsafe-eval\'; style-src \'unsafe-inline\'; img-src data: blob:; worker-src blob:; connect-src \'none\'; base-uri \'none\'; form-action \'none\'; frame-ancestors \'self\''
}

/** { files, frame }: name -> { body, br, gzip, type, etag, policy }. */
export function readClientFiles(dir = clientDirectory) {
  let names = []
  try {
    names = readdirSync(dir).filter(name => builtName.test(name))
  } catch { /* reported below */ }
  const frame = names.find(name => name.startsWith('frame-'))
  if (!frame || !names.some(name => name.startsWith('form-'))) throw new Error('The login page is not built. Run npm run build in the extension directory.')
  const optional = (name) => {
    try {
      return readFileSync(join(dir, name))
    } catch { return null }
  }
  const files = new Map(names.map((name) => {
    const body = readFileSync(join(dir, name))
    const html = name.endsWith('.html')
    return [name, {
      body,
      br: optional(name + '.br'),
      gzip: optional(name + '.gz'),
      type: html ? 'text/html; charset=utf-8' : 'text/javascript; charset=utf-8',
      etag: '"' + sha256(body, 'hex').slice(0, 32) + '"',
      ...(html ? { policy: framePolicy(body.toString('utf8')) } : {})
    }]
  }))
  return { files, frame }
}

// The encodings a request accepts, brotli first; q=0 refuses one.
export function acceptedEncoding(header, file) {
  const accepted = new Map(String(header || '').toLowerCase().split(',').map((item) => {
    const [name, ...params] = item.trim().split(';').map(part => part.trim())
    return [name, !params.some(param => /^q=0(?:\.0*)?$/.test(param))]
  }))
  return ['br', 'gzip'].find(name => file[name] && accepted.get(name) === true) || null
}

function send(req, res, file, immutable) {
  const encoding = acceptedEncoding(req.headers['accept-encoding'], file)
  const etag = encoding ? file.etag.slice(0, -1) + '-' + encoding + '"' : file.etag
  res.set({
    'Cache-Control': immutable ? 'public, max-age=31536000, immutable' : 'no-cache',
    'Content-Type': file.type,
    'ETag': etag,
    'Vary': 'Accept-Encoding',
    'X-Content-Type-Options': 'nosniff',
    ...(file.policy ? { 'Content-Security-Policy': file.policy } : {})
  })
  if (String(req.headers['if-none-match'] || '').split(',').some(tag => tag.trim().replace(/^W\//, '') === etag)) return res.status(304).end()
  const body = encoding ? file[encoding] : file.body
  res.set({ 'Content-Length': String(body.length), ...(encoding ? { 'Content-Encoding': encoding } : {}) })
  res.end(body)
}

export function mountClientFiles(app, { files, frame }) {
  for (const [name, file] of files) app.get('/api/login/client/' + name, (req, res) => send(req, res, file, true))
  // A login page opened before an upgrade from v0.13 or earlier still asks
  // for the document under its old, unversioned name.
  app.get('/api/login/captcha-assets/frame.html', (req, res) => send(req, res, files.get(frame), false))
}
