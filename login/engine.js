// The login engine behind the host's login hooks: CAPTCHA challenges before
// the password, then the optional second factor (see docs/architecture.md).
import { createCaptchaChallenges, parseCaptchaPolicy } from './captcha.js'
import { createSecondFactor, parseSecondFactorPolicy } from './second-factor.js'

export function createLoginMfa(env, options = {}) {
  const captchaPolicy = parseCaptchaPolicy(env)
  const factorPolicy = parseSecondFactorPolicy(env)
  const { email, totp } = factorPolicy
  const active = captchaPolicy.types.length > 0 || email || totp
  if (active && !['1', 'true'].includes(env.ENABLE_AUTH)) throw new Error('MFA requires ENABLE_AUTH')
  // Both parts keep their counters in one state object, which callers may
  // share across engine instances (see index.js).
  const shared = { ...options, securityState: options.securityState || {} }
  const { challenge, verifyCaptcha, verifyCaptchaPart, captchaState, connectivity } = createCaptchaChallenges(env, captchaPolicy, shared)
  const { start, hasPending, verify, sendAlternativeEmail } = createSecondFactor(env, factorPolicy, shared)
  return { active, type: captchaPolicy.type, email, totp, challenge, verifyCaptcha, verifyCaptchaPart, captchaState, connectivity, start, hasPending, verify, sendAlternativeEmail }
}
