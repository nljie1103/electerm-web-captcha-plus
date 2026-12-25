// Cloudflare client error codes are not evidence of a specific attack.
// Only fixed categories and six-digit SDK codes may reach the UI.
// The visitor's hostname is not one the provider (or this site) allows. It is
// a setting, not an outage: there is no fallback and no point in retrying.
export const hostnameMessage = ['当前访问域名未获得该验证码平台授权，请通过正确的登录域名访问，或联系管理员。', 'This domain is not authorized for the verification service. Use the correct sign-in domain or contact the administrator.']
const messages = {
  'sdk-unavailable': ['Cloudflare 验证组件加载失败，请检查网络连接。', 'Cloudflare widget could not load. Check the network.'],
  'sdk-timeout': ['Cloudflare 验证组件加载超时，请稍后重试。', 'Cloudflare widget loading timed out. Retry later.'],
  'widget-error': ['Cloudflare 验证组件初始化异常，请重试。', 'Cloudflare widget initialization failed. Retry.'],
  'unsupported': ['当前浏览器不受 Cloudflare 验证支持。', 'This browser is not supported by Cloudflare verification.'],
  'timeout': ['Cloudflare 本次验证超时，请重新验证。', 'Cloudflare challenge timed out. Verify again.'],
  'expired': ['Cloudflare 验证凭证已过期，请重新验证。', 'Cloudflare verification expired. Verify again.'],
  'security': ['Cloudflare 安全验证未通过，请重新验证。', 'Cloudflare security check failed. Verify again.'],
  'config': ['Cloudflare 验证配置异常，请联系管理员。', 'Cloudflare verification configuration is invalid. Contact the administrator.'],
  'hostname': hostnameMessage,
  'sitekey': ['Cloudflare 站点密钥无效或已停用，请联系管理员。', 'The Cloudflare site key is invalid or disabled. Contact the administrator.'],
  'clock': ['Cloudflare 检测到时间或缓存异常，请检查系统时间。', 'Cloudflare detected a clock or cache issue. Check the system clock.'],
  'iframe': ['Cloudflare 验证框加载失败，请检查网络连接。', 'Cloudflare verification frame could not load. Check the network.'],
  'rejected': ['Cloudflare 服务端核验未通过，请重新验证。', 'Cloudflare server verification was rejected. Verify again.'],
  'service-unavailable': ['Cloudflare 核验服务暂时不可用，请稍后重试。', 'Cloudflare verification service is temporarily unavailable. Retry later.'],
  'request-failed': ['无法连接登录核验服务，请检查网络后重试。', 'Could not reach the sign-in verification service. Check the network.'],
  'rate-limited': ['验证码请求过于频繁，请稍后重试。', 'Too many verification requests. Retry later.'],
  'state-changed': ['Cloudflare 验证状态已变化，请重新验证。', 'Cloudflare verification state changed. Verify again.']
}

// The codes for which Cloudflare documents that Turnstile tries again by
// itself. A wrong site key or hostname and a wrong clock stay as they are;
// for a code that is not documented the visitor decides.
export const turnstileRetries = value => /^(?:1106[02]0|200500|[36]00\d{3})$/.test(String(value))

export function turnstileSdkError(value) {
  const code = typeof value === 'string' || typeof value === 'number' ? String(value) : ''
  if (!/^\d{6}$/.test(code)) return 'turnstile-widget-error'
  return 'turnstile-sdk-' + code
}

const recaptchaMessages = {
  'token-invalid': ['Google 验证凭据无效或已过期，请重新验证。', 'Google verification token is invalid or expired. Retry.'],
  'token-expired': ['Google 验证凭据已过期或已被使用，请重新验证。', 'Google verification has expired or was already used. Verify again.'],
  'hostname-mismatch': hostnameMessage,
  'action-mismatch': ['Google 返回了不匹配的操作名称。', 'Google returned an unexpected action.'],
  'risk-score-rejected': ['Google 风险评分低于阈值或未返回有效评分。', 'Google risk score was below the threshold or unavailable.'],
  'configuration': ['Google 评估接口拒绝请求，请检查项目 ID、API 密钥、权限及 API 启用状态。', 'Google rejected the assessment request. Check project ID, API key, permissions and API activation.'],
  'rate-limited': ['Google API 请求额度或频率受限。', 'Google API quota or rate limit reached.'],
  'service-unavailable': ['无法完成 Google 服务端评估，请检查服务器网络。', 'Google assessment unavailable. Check server connectivity.'],
  'widget-error': ['Google 组件加载或初始化失败，请检查网络、密钥类型及域名。', 'Google widget failed to load or initialize. Check network, key type and domain.']
}
export function turnstileErrorText(value, lang) {
  if (typeof value === 'string' && value.startsWith('recaptcha-')) {
    const key = value.slice(10)
    return Object.hasOwn(recaptchaMessages, key) ? recaptchaMessages[key][lang === 'zh' ? 0 : 1] : ''
  }
  if (typeof value !== 'string' || !value.startsWith('turnstile-')) return ''
  let key = value.slice(10)
  let suffix = ''
  if (/^sdk-\d{6}$/.test(key)) {
    const code = key.slice(4)
    suffix = ' (' + code + ')'
    // Cloudflare's published client-side error codes.
    key = code === '110200'
      ? 'hostname'
      : ['110100', '110110', '400020', '400070'].includes(code)
          ? 'sitekey'
          : code === '400021'
            ? 'config'
            : ['110600', '110620'].includes(code)
                ? 'timeout'
                : code === '200100'
                  ? 'clock'
                  : code === '200500'
                    ? 'iframe'
                    : /^(300|600)/.test(code) ? 'security' : 'widget-error'
  }
  return Object.hasOwn(messages, key) ? messages[key][lang === 'zh' ? 0 : 1] + suffix : ''
}
