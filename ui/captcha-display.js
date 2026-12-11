// Keep the vendor's own visual state; only server receipts unlock login.
const commercial = new Set(['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])
export const commercialCaptcha = type => commercial.has(type)
export function captchaDisplay(type, progress, key, hasProof) {
  const native = commercialCaptcha(type)
  if (progress?.verified?.includes(key)) {
    if (!native) return 'verified'
    return hasProof ? 'native-verified' : 'native-restored'
  }
  if (progress?.retrying === key) return native ? 'native-retrying' : 'loading'
  if (progress?.pending === key) return native ? 'native-pending' : 'loading'
  return 'widget'
}
