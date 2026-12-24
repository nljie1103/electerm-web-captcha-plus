// The text of a CAPTCHA error code, or '' when there is none. Only fixed
// codes reach the page, never a vendor's own message.
import { turnstileErrorText } from './turnstile-errors.js'

const messages = {
  // The vendor's script could not be fetched, or not in time. A visitor may
  // be behind a slow network or a content blocker; neither relaxes anything.
  'sdk-unavailable': ['验证组件加载失败，可能是网络不通或被浏览器扩展拦截，请重试。', 'The verification widget could not be loaded. The network or a content blocker may be blocking it. Retry.'],
  'sdk-timeout': ['网络较慢，验证组件加载超时，请重试。', 'The network is slow and the verification widget did not load in time. Retry.'],
  // The server asked and got no answer: not a wrong or rejected answer.
  'captcha-unavailable': ['验证服务暂时无法响应，请稍后重试。', 'The verification service did not respond. Try again later.'],
  'request-timeout': ['网络较慢，请求超时，请重试。', 'The network is slow and the request timed out. Retry.']
}

export function captchaErrorText(code, lang) {
  if (typeof code !== 'string') return ''
  if (Object.hasOwn(messages, code)) return messages[code][lang === 'zh' ? 0 : 1]
  if (/^tencent-10[0-9]{2}$/.test(code)) return lang === 'zh' ? '腾讯验证码加载失败（' + code.slice(8) + '），请重试。' : 'Tencent verification failed (' + code.slice(8) + '). Retry.'
  return turnstileErrorText(code, lang)
}

// Codes a widget may report for its own part (use-captcha-verification.js).
export const isCaptchaErrorCode = code => captchaErrorText(code, 'en') !== '' || code === 'tencent-provider-error' || code === 'tencent-region-reload'
