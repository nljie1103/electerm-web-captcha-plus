// The Tianai widget as one self-contained document, built from the reviewed
// files in assets/tianai/tac: the SDK, its style and images, and frame.js.
// A sandboxed document has no origin, so the browser never reuses its cached
// scripts or styles; in one file, the document itself is cached.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

export function frameDocument(dir) {
  const text = name => readFileSync(join(dir, name), 'utf8')
  const data = (name, type) => 'data:' + type + ';base64,' + readFileSync(join(dir, name)).toString('base64')
  // Function replacements: file contents may contain replacement patterns.
  const css = text('css/tac.css').replaceAll('url(../../tac/images/dun.jpeg)', () => 'url(' + data('images/dun.jpeg', 'image/jpeg') + ')')
  const scripts = [text('js/tac.min.js'), text('frame.js')]
  if (/url\((?!data:)/.test(css)) throw new Error('The Tianai style refers to a file outside the document')
  if ([css, ...scripts].some(part => /<\/(script|style)/i.test(part))) throw new Error('A Tianai file cannot be inlined')
  const html = text('frame.html')
    .replace('<!--style-->', () => '<style>' + css + '</style>')
    // The SDK looks for a script URL to load further files from, which it
    // never does, and stops without one. This element is data, never run.
    .replace('<!--scripts-->', () => '<script type="text/plain" src="about:blank"></script>' + scripts.map(script => '<script>' + script + '</script>').join(''))
    .replace('<!--logo-->', () => data('images/logo.png', 'image/png'))
  if (html.includes('<!--')) throw new Error('assets/tianai/tac/frame.html lost a placeholder')
  return html
}
