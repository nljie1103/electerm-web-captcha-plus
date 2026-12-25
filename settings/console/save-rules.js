// Why the current draft cannot be saved yet, checked in priority order.
// Returns a reason id, or '' when nothing blocks saving. The console turns
// the id into localized text (see saveBlockMessages).
import { validTotpProof } from '../../ui/security-form-fields.js'
import { invalidLimitField } from '../../limits/policy.js'
import { securityFields } from '../schema.js'

// The numbers with a range of their own: the CAPTCHA validity period and the
// emailed codes. The same rule as settings/validation.js.
const numbers = Object.keys(securityFields).filter(key => ['validity', 'factor'].includes(securityFields[key].group))
export function validNumber(field, value) {
  const [min, max] = securityFields[field].range
  return /^[0-9]{1,4}$/.test(String(value)) && Number(value) >= min && Number(value) <= max
}

export function saveBlockReason(draft) {
  const {
    data,
    dirty,
    restoreRequirements,
    whitelistEnabled,
    ipSourceReady,
    whitelistEntries,
    selectedProviders,
    invalidTianai,
    mfaEnabled,
    policy,
    needsEmailProof,
    emailReady,
    needsTotpProof,
    totpProof,
    patch,
    enrollmentUri
  } = draft
  if (!data || !dirty) return ''
  if (restoreRequirements) return 'restore-pending'
  if (whitelistEnabled && (!ipSourceReady || !whitelistEntries.length)) return 'whitelist-incomplete'
  if (selectedProviders.includes('tianai') && invalidTianai) return 'tianai-type-missing'
  if (mfaEnabled && policy.ENABLE_EMAIL_2FA !== '1' && policy.ENABLE_TOTP !== '1') return 'second-factor-missing'
  if (needsEmailProof && !emailReady) return 'email-binding-incomplete'
  if (needsTotpProof && (!validTotpProof(totpProof) || (Object.hasOwn(patch, 'TOTP_SECRET') && !enrollmentUri))) return 'totp-enrollment-incomplete'
  if (policy && invalidLimitField(policy)) return 'rate-limit-invalid'
  if (Object.hasOwn(patch || {}, 'CAPTCHA_VALIDITY_SECONDS') && !validNumber('CAPTCHA_VALIDITY_SECONDS', patch.CAPTCHA_VALIDITY_SECONDS)) return 'validity-invalid'
  if (numbers.some(key => Object.hasOwn(patch || {}, key) && !validNumber(key, patch[key]))) return 'code-setting-invalid'
  return ''
}

export const saveBlockMessages = {
  'restore-pending': ['Complete or cancel the restore first.', '请先完成或取消配置恢复。'],
  'whitelist-incomplete': ['Complete the IP whitelist and trusted IP source in Access protection.', '请在访问防护中完善 IP 白名单和可信 IP 来源。'],
  'tianai-type-missing': ['Select at least one Tianai verification type.', '请至少选择一种天爱验证码。'],
  'second-factor-missing': ['Select at least one second factor.', '请选择至少一种二次验证方式。'],
  'email-binding-incomplete': ['Complete email binding in Two-factor authentication.', '请在二次验证栏目完成邮箱绑定。'],
  'totp-enrollment-incomplete': ['Complete authenticator enrollment in Two-factor authentication.', '请在二次验证栏目完成身份验证器绑定。'],
  'validity-invalid': ['Correct the CAPTCHA verification validity period.', '请修正验证码验证有效期。'],
  'code-setting-invalid': ['Correct the marked value in Email verification at sign-in.', '请修正“邮箱二次登录验证”中标出的数值。'],
  'rate-limit-invalid': ['Correct the highlighted limit in Rate Limiting & Resource Protection.', '请在限流与资源保护中修正标出的限制。']
}
