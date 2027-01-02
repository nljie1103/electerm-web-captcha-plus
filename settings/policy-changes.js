// What a change of settings means for protection: the audit events the server
// records for it, and what the console asks the administrator to confirm.
// Both sides import this list, so neither can know less than the other.
const on = (env, key, fallback = '0') => ['1', 'true'].includes(String(env[key] || fallback))
const types = env => new Set(String(env.CAPTCHA_TYPE || 'none').split(',').map(type => type.trim()).filter(type => type && type !== 'none'))

/** Event names of settings/store.js for the step from one policy to another. */
export function policyChanges(before, after) {
  const changes = []
  const flag = (key, name, fallback) => {
    if (on(before, key, fallback) !== on(after, key, fallback)) changes.push(name + (on(after, key, fallback) ? '-enabled' : '-disabled'))
  }
  flag('CAPTCHA_FAILOVER', 'captcha-failover')
  flag('CAPTCHA_FAILOVER_REACHABILITY', 'captcha-failover-reachability')
  flag('ENABLE_CONSOLE_PASSWORD', 'console-password', '1')
  flag('ENABLE_EMAIL_2FA', 'email-2fa')
  flag('ENABLE_TOTP', 'totp')
  flag('ENABLE_IP_WHITELIST', 'ip-whitelist')
  const was = types(before), is = types(after)
  if ([...was].some(type => !is.has(type))) changes.push(is.size ? 'captcha-provider-removed' : 'captcha-disabled')
  if (on(before, 'ENABLE_TOTP') && on(after, 'ENABLE_TOTP') && before.TOTP_SECRET !== after.TOTP_SECRET) changes.push('totp-replaced')
  if (on(before, 'ENABLE_IP_WHITELIST') && on(after, 'ENABLE_IP_WHITELIST') && (before.IP_WHITELIST || '') !== (after.IP_WHITELIST || '')) changes.push('ip-whitelist-changed')
  return changes
}

/** Settings that can end signed-in sessions (login/sessions.js). */
export const sessionFields = Object.freeze(['ENABLE_EMAIL_2FA', 'AUTH_EMAIL', 'ENABLE_TOTP', 'TOTP_SECRET', 'MFA_MODE', 'ENABLE_IP_WHITELIST', 'IP_WHITELIST'])

/**
 * The changes that lower or redirect protection, with the text the console
 * shows before saving them. A new authenticator is not among them: its own
 * code confirms it, and fallback has its own dialog.
 */
export const weakening = Object.freeze({
  'captcha-disabled': ['Turn off every CAPTCHA at sign-in', '关闭登录页的全部验证码'],
  'captcha-provider-removed': ['Remove a required CAPTCHA', '移除一项必须完成的验证码'],
  'console-password-disabled': ['Open this console without the Electerm password', '进入安全控制台时不再验证密码'],
  'email-2fa-disabled': ['Turn off email verification at sign-in', '关闭邮箱二次登录验证'],
  'totp-disabled': ['Turn off the authenticator at sign-in; its recovery codes stop working', '关闭身份验证器，对应恢复码随之失效'],
  'ip-whitelist-enabled': ['Let allowlisted addresses skip CAPTCHA and two-factor verification', '允许白名单地址跳过验证码和二次验证'],
  'ip-whitelist-changed': ['Change which addresses skip CAPTCHA and two-factor verification', '修改可跳过验证码和二次验证的地址']
})
