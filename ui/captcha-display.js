// Keep the vendor's own visual state; only server receipts unlock login.
// progress.pending and progress.retrying list the parts with a request in
// flight.
const commercial = new Set(['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])
export const commercialCaptcha = type => commercial.has(type)
export function captchaDisplay(type, progress, key, hasProof) {
  const native = commercialCaptcha(type)
  if (progress?.verified?.includes(key)) {
    if (!native) return 'verified'
    return hasProof ? 'native-verified' : 'native-restored'
  }
  if (progress?.retrying?.includes(key)) return native ? 'native-retrying' : 'loading'
  if (progress?.pending?.includes(key)) return native ? 'native-pending' : 'loading'
  return 'widget'
}
