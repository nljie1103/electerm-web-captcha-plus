// The login form's own texts, English and Simplified Chinese. The login page
// is shown before the host's configuration (and its language) is loaded, so
// they cannot come from the host.

const en = {
  signIn: 'Sign in',
  password: 'Password',
  passwordRequired: 'Enter your password.',
  incorrectPassword: 'Incorrect password. Try again.',
  tooManyAttempts: 'Too many sign-in attempts. Wait a moment and try again.',
  loginFailed: 'Could not complete sign-in. Please try again.',
  loginTimeout: 'The network is slow and sign-in timed out. Please try again.',
  refreshCaptcha: 'Refresh verification',
  captchaRateLimited: 'Too many requests. Please wait a moment before trying again.',
  serverBusy: 'The server is busy. Please wait a moment before trying again.',
  captchaRequired: 'Complete the verification first.',
  captchaUnavailable: 'Could not load verification. Refresh and try again.',
  emailCode: 'Email verification code',
  totpCode: 'Authenticator code',
  emailUnavailable: 'Could not send the email code. Try again later.',
  auditUnavailable: 'Sign-in unavailable: security audit storage failed. Contact the administrator.',
  extensionUnavailable: 'Login extension unavailable. Try again later.',
  serviceUnavailable: 'Sign-in service unavailable. Try again later.',
  mfaExpired: 'Second-factor verification expired. Sign in again.',
  incorrectCaptcha: 'CAPTCHA incorrect or expired. Complete a new verification.',
  incorrectMfa: 'Two-factor code incorrect or expired. Retry or restart sign-in.',
  loadingCaptcha: 'Loading verification…',
  backToLogin: 'Back to password sign-in'
}

const zh = {
  signIn: '登录',
  password: '密码',
  passwordRequired: '请输入密码。',
  incorrectPassword: '密码错误，请重试。',
  tooManyAttempts: '登录尝试过于频繁，请稍后再试。',
  loginFailed: '登录未成功，请重试。',
  loginTimeout: '网络较慢，登录请求超时，请重试。',
  refreshCaptcha: '刷新验证码',
  captchaRateLimited: '请求过于频繁，请稍后再试。',
  serverBusy: '服务器繁忙，请稍后再试。',
  captchaRequired: '请先完成验证码。',
  captchaUnavailable: '验证码加载失败，请刷新重试。',
  emailCode: '邮箱验证码',
  totpCode: '身份验证器验证码',
  emailUnavailable: '邮件发送失败，请稍后重试。',
  auditUnavailable: '安全审计存储不可用，无法登录，请联系管理员。',
  extensionUnavailable: '登录扩展服务不可用，请稍后重试。',
  serviceUnavailable: '登录服务暂不可用，请稍后重试。',
  mfaExpired: '二次验证已过期，请重新登录。',
  incorrectCaptcha: '验证码错误或已过期，请重新验证。',
  incorrectMfa: '二次验证码错误或已过期，请重试或重新登录。',
  loadingCaptcha: '正在加载验证码…',
  backToLogin: '返回密码登录'
}

const LANGS = { en, zh }

// The host's pre-login language picker keeps the visitor's choice under this
// key (src/client/simple-auth/login-i18n.js). Only the pre-login screens read
// it: once the config is in, the app's own language setting takes over.
const STORE_KEY = 'electermWebLoginLang'

function stored() {
  try {
    return window.localStorage.getItem(STORE_KEY)
  } catch (e) {
    // storage disabled (private mode, blocked cookies)
    return null
  }
}

// The app's locale ids are zh_cn / zh_tw / en_us / ..., and until the config
// lands there is nothing but the visitor's own choice and the browser.
export function loginLang() {
  const { store } = window
  const set = store && store.config && store.config.language
  const lang = String(stored() || set || navigator.language || '')
  return /^zh/i.test(lang) ? 'zh' : 'en'
}

export function loginText(lang) {
  return LANGS[lang] || LANGS[loginLang()] || en
}
