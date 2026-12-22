// Installation self-test of the fallback character CAPTCHA renderers: one
// challenge from each, checked as the health monitor checks them. Prints one
// line; exit 0 when the pure JavaScript renderer works (it needs no native
// module, fonts or network), 1 when it does not. The native renderer is an
// optional dependency, so its absence is reported, not fatal.
import { generateCharacterCaptcha } from '../captcha/character.js'
import { generateCharacterCaptchaJs } from '../captcha/character-js.js'
import { rendererSelfTest } from '../captcha/health-probes.js'

const native = await rendererSelfTest(generateCharacterCaptcha)
const js = await rendererSelfTest(generateCharacterCaptchaJs)
const text = r => r.result === 'ok' ? 'ok' : 'unavailable (' + r.code + ')'
console.log('Fallback CAPTCHA self-test: native ' + text(native) + '; pure JavaScript ' + text(js))
process.exit(js.result === 'ok' ? 0 : 1)
