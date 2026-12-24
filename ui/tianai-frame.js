// The sandboxed document that shows a Tianai challenge: one self-contained
// file named by its content hash (scripts/build.js), because a sandboxed
// document's own requests are never served from the browser's cache.
import { assetUrl } from './host.js'

export function frameUrl(part) {
  return assetUrl(/^frame-[a-f0-9]{16}\.html$/.test(part?.frame || '') ? part.frame : 'frame.html')
}

const preloaded = new Set()
/**
 * Bring the document into the browser's cache while the visitor reads. Its
 * scripts run on the page's own thread, so it waits until the page is idle.
 */
export function preloadFrame(part) {
  const url = frameUrl(part)
  if (preloaded.has(url)) return
  preloaded.add(url)
  const load = () => {
    const frame = document.createElement('iframe')
    frame.setAttribute('sandbox', 'allow-scripts')
    frame.setAttribute('aria-hidden', 'true')
    frame.tabIndex = -1
    frame.style.display = 'none'
    frame.onload = () => frame.remove()
    frame.src = url
    document.body.append(frame)
  }
  if (window.requestIdleCallback) window.requestIdleCallback(load, { timeout: 500 })
  else setTimeout(load, 100) // Safari
}
