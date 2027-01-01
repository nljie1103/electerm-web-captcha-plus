// What the administrator can check when a CAPTCHA test fails. The vendors do
// not say why they refuse; where several causes are possible, all are named.
import { commercialFields } from './schema.js'

const credentials = {
  turnstile: ['Check the site key and the secret key: both belong to the same Turnstile widget and neither was rotated or deleted.', '请检查站点密钥与服务端密钥：两者须属于同一个 Turnstile 组件，且未被轮换或删除。'],
  hcaptcha: ['Check the site key and the secret of your hCaptcha account.', '请检查 hCaptcha 站点密钥与账户密钥。'],
  recaptcha: ['Check the project ID, the site key and the API key, and that the reCAPTCHA Enterprise API is enabled for the project.', '请检查项目 ID、站点密钥与 API 密钥，并确认项目已启用 reCAPTCHA Enterprise API。'],
  tencent: ['Check CaptchaAppId and AppSecretKey, the SecretId and SecretKey of the API, and the region.', '请检查 CaptchaAppId 与 AppSecretKey、云 API 的 SecretId 与 SecretKey，以及所选地域。'],
  geetest: ['Check the CAPTCHA ID and its key.', '请检查验证 ID 与对应的 Key。']
}
const network = ['This browser could not load the provider\'s script. Check the network and any content blocker, then start again.', '浏览器未能加载该平台的脚本。请检查网络与内容拦截扩展，然后重新测试。']
const shown = ['Look at the widget: if it shows an error of its own, the provider does not accept this site key or this domain. Otherwise complete it, or start again.', '请查看验证组件：如果组件内自行显示了错误，说明平台不接受当前站点密钥或域名；否则请完成验证或重新测试。']
const codes = {
  'tencent-1002': ['Tencent documents this code as "the call to show() timed out" and gives no cause; it is not proof of a wrong key. The attempt has ended: a challenge that appears after it does not count, start again for a new one. If it keeps happening, compare another browser and another network, and check that the browser reaches the servers of the region chosen here.', '腾讯对此错误码的说明是“调用 show 方法超时”，没有给出原因，也不能据此认定密钥有误。本次测试已结束，之后才出现的验证不会计入，请重新测试。若反复出现，请换用其他浏览器或网络对比，并确认浏览器可以访问此处所选地域的腾讯服务器。'],
  'tencent-1006': ['Tencent answers with this code when it cannot deliver the configuration of the CAPTCHA, and does not say why. Check in its console: the CaptchaAppId (and the region chosen here), the domains allowed for it, the balance of the account, and that forced AppId encryption is off. If all are right, it is a network or service problem: try again.', '腾讯在无法下发验证码配置时返回此错误码，且不说明原因。请在腾讯云控制台检查：CaptchaAppId 是否正确且与此处所选地域一致、授权域名是否包含当前域名、账户是否欠费、是否开启了 AppId 强制加密校验。若均无误，则可能是网络或服务暂时异常，请稍后重试。'],
  'geetest-offline': ['GeeTest\'s script runs but its servers gave no challenge for this ID. Check the CAPTCHA ID and its domain list in GeeTest\'s console, and that this browser reaches gcaptcha4.geetest.com. It does not say which of them it is.', '极验脚本已运行，但其服务器没有为此 ID 下发验证。请在极验后台检查验证 ID 与域名设置，并确认浏览器可以访问 gcaptcha4.geetest.com；极验不会说明具体是哪一种原因。'],
  'widget-missing': ['The script runs, but nothing to verify with appeared within 30 seconds. Check the site key, the domains allowed for it, and any content blocker.', '脚本已运行，但 30 秒内没有出现可用的验证组件。请检查站点密钥、授权域名以及内容拦截扩展。']
}
const refused = /^(?:credentials-rejected|captcha-config|turnstile-config|recaptcha-configuration|turnstile-sdk-(?:1101[01]0|400020|400021|400070))$/

/** [en, zh], or null when the code says enough. */
export function testAdvice(part, complete) {
  const found = ['connectivity', 'sdk', 'widget', 'challenge', 'token', 'verification'].map(stage => part[stage] === 'failed' && part[stage + 'Code']).filter(Boolean)
  for (const code of found) if (Object.hasOwn(codes, code)) return codes[code]
  if (found.some(code => refused.test(code))) return credentials[part.provider] || null
  if (part.sdk === 'failed') return network
  if (part.widget === 'failed') return credentials[part.provider] ? [credentials[part.provider][0] + ' Its console must also list this domain.', credentials[part.provider][1] + '并确认平台后台已授权当前域名。'] : null
  return complete === 'stalled' && ['shown', 'closed'].includes(part.widget) && Object.hasOwn(commercialFields, part.provider) ? shown : null
}
