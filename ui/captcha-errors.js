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
  // The script is there and draws nothing, or its widget says "done" without an answer.
  'widget-missing': ['验证组件没有显示出来，请重试。', 'The verification widget did not appear. Retry.'],
  'widget-no-answer': ['验证组件没有返回有效结果，请重新验证。', 'The verification widget gave no usable answer. Verify again.'],
  // GeeTest's own servers gave no challenge; which of the two, it does not say.
  'geetest-offline': ['极验没有提供验证：可能暂时无法访问，也可能拒绝了本站的验证 ID。请重试；若仍出现，请联系管理员。', 'GeeTest offers no challenge: it cannot be reached, or it refuses this site\'s CAPTCHA ID. Retry; if it stays, contact the administrator.'],
  // Tencent documents this as "the call to show() timed out" and names no cause.
  'tencent-1002': ['腾讯验证码没有在规定时间内显示（1002）。请重试，每次重试都会重新获取验证；若反复出现，请稍后再试或联系管理员。', 'Tencent\'s CAPTCHA was not shown in time (1002). Retry: every retry gets a new one. If it keeps happening, try again later or contact the administrator.'],
  // Tencent's documentation names several causes for this one code.
  'tencent-1006': ['腾讯验证码未能取得验证配置（1006）：可能是网络或服务暂时异常，也可能是本站的验证码设置有误。请重试；若仍出现，请联系管理员。', 'Tencent could not load this CAPTCHA\'s configuration (1006). It may be a temporary network or service problem, or a setting of this site. Retry; if it stays, contact the administrator.'],
  // The server asked and got no answer: not a wrong or rejected answer.
  'captcha-unavailable': ['验证服务暂时无法响应，请稍后重试。', 'The verification service did not respond. Try again later.'],
  // GeeTest's own emergency mode: nobody was verified.
  'captcha-bypassed': ['验证平台暂时处于应急状态，没有真正完成验证，请重试；若仍出现，请稍后再试或联系管理员。', 'The verification service is in its emergency mode and verified nothing. Retry; if it stays, try later or contact the administrator.'],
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
