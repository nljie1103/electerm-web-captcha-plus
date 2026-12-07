export const captchaTypes = Object.freeze(['image', 'slider', 'altcha', 'tianai', 'tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])

// All selected providers are required. Legacy slider remains supported.
export function parseCaptchaTypes (value = 'none') {
  if (value === '' || value === 'none') return []
  if (typeof value !== 'string') throw new TypeError('Invalid CAPTCHA_TYPE')
  const types = value.split(',')
  if (types.length > captchaTypes.length || new Set(types).size !== types.length ||
    types.some(type => !captchaTypes.includes(type))) throw new TypeError('Invalid CAPTCHA_TYPE')
  return types
}
