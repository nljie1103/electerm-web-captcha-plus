// What Tencent's SDK may still draw for an attempt that is over.
//
// destroy() takes away what is there. While the SDK is still loading the parts
// of its widget there is nothing yet, and it goes on loading; what comes later
// belongs to an attempt whose answer nobody takes any more. In the page itself
// that is harmless, because the attempt's element is gone (tencent-captcha.jsx).
// A challenge that the SDK opens as a layer over the whole page is not in that
// element, and only the SDK object that opened it can take it away properly.
//
// So an attempt that ended without an answer is kept for a while and told once
// more to take its own away when such a layer appears. It is let go
//   - when a layer was its own and is gone: nothing else is to come;
//   - lateMs after its end: Tencent's script reports 1002 after some 20 seconds
//     and goes on loading; a request that got no answer for minutes is given up
//     by the browser itself, so nothing of it is still to come then;
//   - when mostKept later ones are kept, so that no number of retries adds up:
//     with some 20 seconds each, that is more than lateMs has room for.
// With the last of them the observer and every timer are gone too: a page that
// has no attempt to wait for is not watched. A layer that comes even later stays
// until the visitor closes it; its answer is not used, like any other old one.
//
// Tencent documents the class of the layer, and that destroy() may be called
// again. The layer of the attempt that counts stays: it is not one of these.
// Only the layer's own element is looked at, never what it shows.
const layer = '.tcaptcha-transform'
export const lateMs = 300_000
export const mostKept = 16
// SDK object -> the timer that lets it go; the oldest first.
const kept = new Map()
let watching = null

function destroy(widget) {
  try {
    widget.destroy?.()
  } catch { /* Tencent already took it away. */ }
}

function letGo(widget) {
  clearTimeout(kept.get(widget))
  kept.delete(widget)
  if (kept.size) return
  watching?.disconnect()
  watching = null
}

// New layers over the page: each attempt is told once, the latest first, until
// all of them are gone. What is there after that belongs to somebody else.
function appeared(layers) {
  for (const widget of [...kept.keys()].reverse()) {
    const there = layers.filter(element => element.isConnected)
    if (!there.length) return
    destroy(widget)
    if (there.some(element => !element.isConnected)) letGo(widget)
  }
}

// Also below an element that was there before; which of them the genuine
// script uses is not documented. A widget in its own place in the form
// (tencent-captcha.jsx) is not a layer over the page.
function look(changes) {
  const layers = new Set()
  for (const { addedNodes } of changes) {
    for (const node of addedNodes) {
      if (node.nodeType !== 1) continue
      if (node.matches(layer)) layers.add(node)
      node.querySelectorAll(layer).forEach(found => layers.add(found))
    }
  }
  appeared([...layers].filter(found => !found.closest('.plus-tencent-embed')))
}

/** The attempt failed, was answered or was replaced: nothing of its SDK object
 *  stays. answered: it was drawn completely, so nothing more is to come. */
export function endAttempt(widget, answered = false) {
  if (!widget) return
  destroy(widget)
  if (answered || kept.has(widget)) return
  if (kept.size >= mostKept) letGo(kept.keys().next().value)
  kept.set(widget, setTimeout(letGo, lateMs, widget))
  if (watching) return
  watching = new MutationObserver(look)
  watching.observe(document.body, { childList: true, subtree: true })
}
