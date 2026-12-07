import { randomInt, timingSafeEqual } from 'node:crypto'

const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
const width = 200
const height = 64

// Load the optional feature only when requested. No remote fonts, images or
// user-controlled drawing options are ever passed to the native renderer.
export async function generateCharacterCaptcha () {
  const { createCaptcha } = await import('captcha-canvas')
  const answer = Array.from({ length: 5 }, () => alphabet[randomInt(alphabet.length)]).join('')
  const { image, text } = createCaptcha(width, height, {
    captcha: {
      text: answer,
      characters: 5,
      size: 36,
      skew: true,
      rotate: 23,
      colors: ['#243b53', '#57416e', '#145c58', '#803b36', '#394b26']
    },
    trace: { color: '#526579', size: 2, opacity: 0.72 },
    decoy: { total: 24, size: 13, color: '#687d89', opacity: 0.42 }
  })
  if (text !== answer) throw new Error('CAPTCHA renderer text mismatch')
  const png = Buffer.from(await image)
  if (png.length < 24 || png.length > 256 * 1024 ||
    png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a' ||
    png.readUInt32BE(16) !== width || png.readUInt32BE(20) !== height) throw new Error('Invalid CAPTCHA image')
  return { answer, publicData: { type: 'image', image: 'data:image/png;base64,' + png.toString('base64') } }
}

export function verifyCharacterCaptcha (answer, proof) {
  if (typeof answer !== 'string' || !/^[A-HJ-NP-Z2-9]{5}$/.test(answer) ||
    typeof proof !== 'string' || proof.length !== 5 || !/^[A-HJ-NP-Z2-9]{5}$/i.test(proof)) return false
  return timingSafeEqual(Buffer.from(answer), Buffer.from(proof.toUpperCase()))
}
