// The text of a CAPTCHA error code, or '' when there is none. Only fixed
// codes reach the page, never a vendor's own message.
import { hostnameMessage, turnstileErrorText } from './turnstile-errors.js'

const messages = {
  // The vendor's script could not be fetched, or not in time. A visitor may
  // be behind a slow network or a content blocker; neither relaxes anything.
  'sdk-unavailable': ['验证组件加载失败，可能是网络不通或被浏览器扩展拦截，请重试。', 'The verification widget could not be loaded. The network or a content blocker may be blocking it. Retry.'],
  'sdk-timeout': ['网络较慢，验证组件加载超时，请重试。', 'The network is slow and the verification widget did not load in time. Retry.'],
  // The vendor's script runs but its widget reports an error.
  'widget-error': ['验证组件运行异常，请重试。', 'The verification widget reported an error. Retry.'],
  // The server asked and got no answer: not a wrong or rejected answer.
  'captcha-unavailable': ['验证服务暂时无法响应，请稍后重试。', 'The verification service did not respond. Try again later.'],
  'captcha-rate-limited': ['验证服务请求过于频繁，请稍后重试。', 'The verification service received too many requests. Try again later.'],
  // Settings of this site, not an outage and not a wrong answer.
  'captcha-config': ['验证码平台配置有误，请联系管理员。', 'The verification service is not configured correctly. Contact the administrator.'],
  'captcha-expired': ['验证已过期，请重新完成此项验证。', 'This verification has expired. Verify again.'],
  // The part changed on the server meanwhile (another tab, a late answer).
  'captcha-state-changed': ['验证状态已变化，请重新完成此项验证。', 'The verification state changed. Verify again.'],
  // This server's own limits, not the vendor's.
  'request-rate-limited': ['请求过于频繁，请稍后重试。', 'Too many requests. Try again in a moment.'],
  'request-failed': ['网络请求失败，请检查网络后重试。', 'The request failed. Check the network and retry.'],
  'hostname-not-authorized': hostnameMessage,
  'request-timeout': ['网络较慢，请求超时，请重试。', 'The network is slow and the request timed out. Retry.']
}

export function captchaErrorText(code, lang) {
  if (typeof code !== 'string') return ''
  if (Object.hasOwn(messages, code)) return messages[code][lang === 'zh' ? 0 : 1]
  if (/^tencent-10[0-9]{2}$/.test(code)) return lang === 'zh' ? '腾讯验证码加载失败（' + code.slice(8) + '），请重试。' : 'Tencent verification failed (' + code.slice(8) + '). Retry.'
  return turnstileErrorText(code, lang)
}

// The visitor's hostname is not allowed: reported by the server, by the
// vendor's verification or by the widget itself (Cloudflare 110200).
export const isHostnameError = code => ['hostname-not-authorized', 'turnstile-hostname', 'turnstile-sdk-110200', 'recaptcha-hostname-mismatch'].includes(code)

// Codes a widget may report for its own part (use-captcha-verification.js).
export const isCaptchaErrorCode = code => captchaErrorText(code, 'en') !== '' || code === 'tencent-provider-error' || code === 'tencent-region-reload'
