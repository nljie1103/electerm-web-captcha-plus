// The wait for a vendor's widget (ui/widget-painted.js) by the clock alone;
// test/browser-widgets.js has it in the browser, with everything that is drawn.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { painted, paintLimitMs, whenPainted } from '../ui/widget-painted.js'

const element = (tagName, more = {}) => ({ tagName, tabIndex: -1, style: { cursor: 'auto' }, getBoundingClientRect: () => ({ width: 260, height: 46 }), ...more })
const root = (...elements) => ({ querySelectorAll: () => elements })
function page(t) {
  const before = { document: globalThis.document, getComputedStyle: globalThis.getComputedStyle }
  globalThis.document = { visibilityState: 'visible' }
  globalThis.getComputedStyle = e => ({ visibility: 'visible', display: 'block', opacity: '1', ...e.style })
  t.after(() => Object.assign(globalThis, before))
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 })
  const seconds = (n) => {
    for (let i = 0; i < n * 5; i++) t.mock.timers.tick(200)
  }
  const said = []
  const wait = seen => whenPainted(seen, kind => said.push(kind), () => said.push('missing'))
  return { seconds, said, wait }
}

test('something to click, a frame that arrived, or nothing', (t) => {
  page(t)
  const refusing = element('IFRAME')
  Object.defineProperty(refusing, 'contentDocument', {
    get() {
      throw new Error('another origin')
    }
  })
  for (const [name, provider, elements, expected] of [
    ['nothing', 'geetest', [], null],
    ['an empty box', 'geetest', [element('DIV')], null],
    ['a loading note', 'geetest', [element('DIV'), element('svg'), element('SPAN')], null],
    ['the link to the vendor alone', 'geetest', [element('DIV'), element('A', { tabIndex: 0, style: { cursor: 'pointer' } })], null],
    ['a control not in use yet', 'geetest', [element('BUTTON', { tabIndex: 0, disabled: true })], null],
    ['an invisible control', 'geetest', [element('BUTTON', { tabIndex: 0, style: { opacity: '0' } })], null],
    ['a control', 'geetest', [element('DIV'), element('DIV', { tabIndex: 0 })], 'control'],
    ['a control for the pointer only', 'tencent', [element('DIV', { style: { cursor: 'pointer' } })], 'control'],
    ['a frame still empty', 'hcaptcha', [element('IFRAME', { tabIndex: 0, contentDocument: {} })], null],
    ['the vendor\'s frame', 'hcaptcha', [element('IFRAME', { tabIndex: 0, contentDocument: null })], 'closed'],
    ['the same where asking is an error', 'recaptcha', [refusing], 'closed'],
    ['Turnstile\'s box around a closed root', 'turnstile', [element('DIV')], 'closed'],
    ['the same box of another vendor', 'hcaptcha', [element('DIV')], null]
  ]) assert.equal(painted(root(...elements), provider), expected, name)
})

test('one limit, whatever is announced in between and however late', (t) => {
  const { seconds, said, wait } = page(t)
  let announced = false
  const elements = []
  wait(() => announced ? painted(root(...elements), 'geetest') : null)
  seconds(25)
  announced = true
  elements.push(element('DIV'))
  assert.deepEqual(said, [])
  seconds(paintLimitMs / 1000 - 25 + 0.4)
  assert.deepEqual(said, ['missing'])
  // Once is all it says.
  elements.push(element('BUTTON', { tabIndex: 0 }))
  seconds(60)
  assert.deepEqual(said, ['missing'])
})

test('only time in view counts, and a clock that jumps ends nothing', (t) => {
  const { seconds, said, wait } = page(t)
  const elements = []
  wait(() => painted(root(...elements), 'geetest'))
  seconds(10)
  globalThis.document.visibilityState = 'hidden'
  seconds(600)
  globalThis.document.visibilityState = 'visible'
  seconds(5)
  // Asleep: the timer is an hour late.
  t.mock.timers.setTime(Date.now() + 3_600_000)
  seconds(10)
  assert.deepEqual(said, [])
  elements.push(element('BUTTON', { tabIndex: 0 }))
  seconds(0.4)
  assert.deepEqual(said, ['control'])
})

test('nothing is said after it was stopped', (t) => {
  const { seconds, said, wait } = page(t)
  const stop = wait(() => null)
  seconds(5)
  stop()
  seconds(60)
  assert.deepEqual(said, [])
})
