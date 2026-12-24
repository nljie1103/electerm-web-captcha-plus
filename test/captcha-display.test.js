import test from 'node:test'
import assert from 'node:assert/strict'
import { captchaDisplay, commercialCaptcha } from '../ui/captcha-display.js'

test('commercial providers keep native widget during server verification and on success', () => {
  for (const type of ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha']) {
    assert.equal(commercialCaptcha(type), true)
    assert.equal(captchaDisplay(type, {}, type, false), 'widget')
    assert.equal(captchaDisplay(type, { pending: [type] }, type, true), 'native-pending')
    assert.equal(captchaDisplay(type, { verified: [type] }, type, true), 'native-verified')
    assert.equal(captchaDisplay(type, { verified: [type] }, type, false), 'native-restored')
    assert.equal(captchaDisplay(type, { retrying: [type] }, type, false), 'native-retrying')
  }
})

test('local verification retains its waiting and success cards', () => {
  for (const type of ['image', 'slider', 'altcha', 'tianai']) {
    assert.equal(captchaDisplay(type, { pending: [type] }, type, true), 'loading')
    assert.equal(captchaDisplay(type, { verified: [type] }, type, true), 'verified')
  }
})

test('a request for one part never changes how another part is shown', () => {
  const progress = { pending: ['turnstile'], retrying: ['tianai:SLIDER'], verified: ['altcha'] }
  assert.equal(captchaDisplay('hcaptcha', progress, 'hcaptcha', false), 'widget')
  assert.equal(captchaDisplay('image', progress, 'image', false), 'widget')
  assert.equal(captchaDisplay('tianai', progress, 'tianai:ROTATE', false), 'widget')
  assert.equal(captchaDisplay('tianai', progress, 'tianai:SLIDER', false), 'loading')
})
