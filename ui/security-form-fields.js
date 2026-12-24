import { isSecretField } from '../settings/schema.js'

export { providers } from './provider-names.js'

// [field, English label, Chinese label, example, secret]; secrecy comes from
// the settings schema so the console and the server cannot disagree.
const withSecrecy = fields => fields.map(([key, en, zh, example]) => [key, en, zh, example, isSecretField(key)])
export const providerFields = Object.fromEntries(Object.entries({
  tencent: [
    ['TENCENT_APP_ID', 'CAPTCHA application ID', '验证码应用 ID', 'CaptchaAppId'],
    ['TENCENT_APP_SECRET', 'Application secret', '验证码应用密钥', 'AppSecretKey'],
    ['TENCENT_SECRET_ID', 'API access ID', 'API 访问密钥 ID', 'SecretId'],
    ['TENCENT_SECRET_KEY', 'API access secret', 'API 访问密钥', 'SecretKey'],
    ['TENCENT_HOSTNAME', 'Login hostnames', '登录域名', 'login.example.com']
  ],
  geetest: [
    ['GEETEST_ID', 'CAPTCHA ID', '验证码 ID', 'captcha_id'],
    ['GEETEST_KEY', 'CAPTCHA secret', '验证码密钥', 'captcha_key'],
    ['GEETEST_HOSTNAME', 'Login hostnames', '登录域名', 'login.example.com']
  ],
  turnstile: [
    ['TURNSTILE_SITE_KEY', 'Site key', '站点密钥', 'Sitekey'],
    ['TURNSTILE_SECRET_KEY', 'Secret key', '服务端验证密钥', 'Secret key'],
    ['TURNSTILE_HOSTNAME', 'Login hostnames', '登录域名', 'login.example.com']
  ],
  hcaptcha: [
    ['HCAPTCHA_SITE_KEY', 'Site key', '站点密钥', 'Sitekey (UUID)'],
    ['HCAPTCHA_SECRET_KEY', 'Secret key', '服务端验证密钥', 'Secret'],
    ['HCAPTCHA_HOSTNAME', 'Login hostnames', '登录域名', 'login.example.com']
  ],
  recaptcha: [
    ['RECAPTCHA_PROJECT_ID', 'Google Cloud project ID', '谷歌云项目 ID', 'Project ID'],
    ['RECAPTCHA_SITE_KEY', 'Checkbox key ID', '网站密钥 ID（复选框）', 'Site key'],
    ['RECAPTCHA_API_KEY', 'Google Cloud API key', '谷歌云 API 密钥', 'API key'],
    ['RECAPTCHA_HOSTNAME', 'Login hostnames', '登录域名', 'login.example.com'],
    ['RECAPTCHA_MIN_SCORE', 'Minimum risk score', '最低风险评分', '0.5 (0.1–1.0)']
  ]
}).map(([provider, fields]) => [provider, withSecrecy(fields)]))
export const emailFields = withSecrecy([
  ['SMTP_HOST', 'SMTP server', 'SMTP 邮件服务器', 'smtp.example.com'],
  ['SMTP_PORT', 'SMTP port', 'SMTP 端口', '587 / 465'],
  ['SMTP_USER', 'SMTP username', 'SMTP 登录账号', 'user@example.com'],
  ['SMTP_PASS', 'SMTP password', 'SMTP 密码或授权码', ''],
  ['SMTP_FROM', 'Sender email', '发件人邮箱', 'sender@example.com'],
  ['AUTH_EMAIL', 'Recipient email', '管理员收件邮箱', 'admin@example.com']
])

export function requiresTotpConfirmation(savedPolicy, patch) {
  const enabled = (patch.ENABLE_TOTP ?? savedPolicy?.ENABLE_TOTP) === '1'
  return enabled && (savedPolicy?.ENABLE_TOTP !== '1' || Object.hasOwn(patch, 'TOTP_SECRET'))
}

export function validTotpProof(proof) {
  return typeof proof === 'string' && /^[0-9]{6}$/.test(proof)
}

// Fields a provider works without: the risk score has a default, and without
// login hostnames the visitor's hostname is not checked (and gets no
// fallback). Only Turnstile and reCAPTCHA report it, so there it is required.
export const optionalFields = Object.freeze(['RECAPTCHA_MIN_SCORE', 'TENCENT_HOSTNAME', 'GEETEST_HOSTNAME', 'HCAPTCHA_HOSTNAME'])

// "Complete" means required fields are filled, not that the provider has
// been tested.
export function providerProgress(id, status, patch) {
  const fields = (providerFields[id] || []).filter(([key]) => !optionalFields.includes(key))
  const total = fields.length
  const filled = fields.filter(([key]) => Object.hasOwn(patch, key) ? !!patch[key].trim() : !!status?.[key]?.configured).length
  return { total, filled }
}
