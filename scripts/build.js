// Builds the browser bundles (npm run build; run by npm ci on every host):
//   form.js            what the host serves as the login form (ui/entry.js)
//   client/            the login page's files, each named by its content hash
//                      and with .br and .gz copies: form-*.js, altcha-*.js,
//                      other chunks, and frame-*.html (the Tianai widget)
//   settings/native.js, settings/isolated-test.js   the security console (its
//     pages and its test window; installers since v0.8 look for these names
//     in any release they build, so neither may be renamed)
// login/client-files.js serves client/ and settings/routes/pages.js the rest.
import { createHash } from 'node:crypto'
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { brotliCompressSync, gzipSync } from 'node:zlib'
import { build } from 'esbuild'
import { frameDocument } from './tianai-frame.js'

const root = fileURLToPath(new URL('../', import.meta.url))
const client = join(root, 'client')
const common = {
  absWorkingDir: root,
  bundle: true,
  minify: true,
  logLevel: 'warning',
  loader: { '.css': 'text', '.png': 'dataurl' }
}
const production = { 'process.env.NODE_ENV': '"production"' }

// Never keep a file of an earlier build: everything in client/ is served.
rmSync(client, { recursive: true, force: true })
mkdirSync(client)
await Promise.all([
  build({ ...common, entryPoints: [{ in: 'ui/entry.js', out: 'form' }], outdir: root, splitting: true, format: 'esm', chunkNames: 'client/[name]-[hash]' }),
  build({ ...common, entryPoints: ['settings/native-entry.jsx'], outfile: 'settings/native.js', format: 'esm', define: production }),
  build({ ...common, entryPoints: ['settings/test-window.jsx'], outfile: 'settings/isolated-test.js', format: 'iife', define: production })
])
const frame = frameDocument(join(root, 'assets/tianai/tac'))
writeFileSync(join(client, 'frame-' + createHash('sha256').update(frame).digest('hex').slice(0, 16) + '.html'), frame)
for (const name of readdirSync(client)) {
  const content = readFileSync(join(client, name))
  writeFileSync(join(client, name + '.br'), brotliCompressSync(content))
  writeFileSync(join(client, name + '.gz'), gzipSync(content, { level: 9 }))
}
