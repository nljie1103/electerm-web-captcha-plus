// Installation self-test of the fallback character CAPTCHA renderers: one
// challenge from each, checked as the health monitor checks them. Prints one
// line; exit 0 when the pure JavaScript renderer works (it needs no native
// module, fonts or network), 1 when it does not. The native renderer is an
// optional dependency, so its absence is reported, not fatal.
import { generateCharacterCaptcha } from '../captcha/character.js'
import { generateCharacterCaptchaJs } from '../captcha/character-js.js'
import { rendererSelfTest } from '../captcha/health-probes.js'
import { say } from './say.js'

const native = await rendererSelfTest(generateCharacterCaptcha)
const js = await rendererSelfTest(generateCharacterCaptchaJs)
const text = (r, good, bad) => r.result === 'ok' ? good : bad + ' (' + r.code + ')'
say(
  'Fallback CAPTCHA self-test: native ' + text(native, 'ok', 'unavailable') + '; pure JavaScript ' + text(js, 'ok', 'unavailable'),
  '备用字符验证码自检：原生 ' + text(native, '正常', '不可用') + '；纯 JavaScript ' + text(js, '正常', '不可用')
)
process.exit(js.result === 'ok' ? 0 : 1)
