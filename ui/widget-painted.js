// Whether a vendor's widget is on the page. Its SDK saying so is not enough:
// an SDK whose own servers refuse it may report that it is ready and draw
// nothing, or leave an empty box. Whether the widget also works, only its
// first answer shows.

// Smaller than any vendor's widget, larger than a border or a hidden input.
const smallest = 16
const everyMs = 200
// How long an SDK that is loaded may take until its widget can be used, in
// all: its own start, its own resources (from its reserve hosts if it has to)
// and drawing. What it says in between does not start this again.
export const paintLimitMs = 30_000

function drawn(element) {
  const box = element.getBoundingClientRect()
  if (box.width < smallest || box.height < smallest) return false
  const style = getComputedStyle(element)
  return style.visibility === 'visible' && style.display !== 'none' && Number(style.opacity) > 0
}
// A frame that has arrived at another origin; until then, and if it never
// does, its empty document can be read from here.
function arrived(frame) {
  try {
    return !frame.contentDocument
  } catch {
    return true
  }
}
// Something in the page itself to click or to reach with the keyboard. The
// links to the vendor's own pages are not it.
const usable = element => element.tagName !== 'A' && !element.disabled && (element.tabIndex >= 0 || getComputedStyle(element).cursor === 'pointer')

/**
 * What can be told of the widget below the element this extension made:
 *   'control'  its control is there;
 *   'closed'   its frame is there, or for Turnstile, which keeps its frame in
 *              a closed shadow root, a box of its size. What they show cannot
 *              be read from this page, so it may be an error of the vendor's;
 *   null       nothing yet, or nothing to verify with.
 */
export function painted(root, provider) {
  const elements = [...root.querySelectorAll('*')].filter(drawn)
  if (elements.some(e => e.tagName === 'IFRAME' ? arrived(e) : provider === 'turnstile')) return 'closed'
  return elements.some(e => e.tagName !== 'IFRAME' && usable(e)) ? 'control' : null
}

/**
 * Looks until the widget is there: onPainted('control' | 'closed'), or after
 * the limit onMissing, once. Returns a function that stops looking.
 * @param {() => (string | null)} seen
 */
export function whenPainted(seen, onPainted, onMissing, limit = paintLimitMs) {
  let left = limit
  let last = Date.now()
  let timer
  const look = () => {
    const found = seen()
    if (found) return onPainted(found)
    // A page nobody sees may not draw, and neither does a sleeping computer:
    // only the time between two looks of a page in view counts, and no more
    // of it than a busy page needs.
    const now = Date.now()
    if (document.visibilityState !== 'hidden') left -= Math.min(Math.max(now - last, 0), 1000)
    last = now
    if (left <= 0) return onMissing()
    timer = setTimeout(look, everyMs)
  }
  timer = setTimeout(look, 0)
  return () => clearTimeout(timer)
}
