// The final fallback character CAPTCHA: a raster PNG drawn with Node.js
// built-ins only (no canvas module, fonts, Java or network). Answers and
// verification are shared with captcha/character.js; only the image differs.
//
// Glyphs are original stroke drawings in a 10 x 14 box, rendered as
// antialiased thick lines after a random per-character transform, a gentle
// wave and interference strokes. It is a human-readable last resort, not
// OCR-proof, and bounded in size and work (one 200 x 64 image, a fixed
// number of strokes, synchronous and short).
import { randomInt } from 'node:crypto'
import { deflateSync, inflateSync } from 'node:zlib'

export const width = 200
export const height = 64
const maxPng = 64 * 1024

// Look-alike letters (B, G, I, O, Q, S, V, Z) are left out; their digit
// partners stay. Every answer matches the shared verification pattern.
const glyphs = {
  A: [[[0, 14], [5, 0], [10, 14]], [[2, 9], [8, 9]]],
  C: [[[10, 2], [8, 0], [3, 0], [0, 3], [0, 11], [3, 14], [8, 14], [10, 12]]],
  D: [[[0, 0], [0, 14], [6, 14], [10, 10], [10, 4], [6, 0], [0, 0]]],
  E: [[[10, 0], [0, 0], [0, 14], [10, 14]], [[0, 7], [7, 7]]],
  F: [[[10, 0], [0, 0], [0, 14]], [[0, 7], [7, 7]]],
  H: [[[0, 0], [0, 14]], [[10, 0], [10, 14]], [[0, 7], [10, 7]]],
  J: [[[3, 0], [10, 0]], [[8, 0], [8, 11], [5, 14], [2, 14], [0, 11]]],
  K: [[[0, 0], [0, 14]], [[10, 0], [0, 8]], [[3, 6], [10, 14]]],
  L: [[[0, 0], [0, 14], [10, 14]]],
  M: [[[0, 14], [0, 0], [5, 8], [10, 0], [10, 14]]],
  N: [[[0, 14], [0, 0], [10, 14], [10, 0]]],
  P: [[[0, 14], [0, 0], [7, 0], [10, 2], [10, 5], [7, 7], [0, 7]]],
  R: [[[0, 14], [0, 0], [7, 0], [10, 2], [10, 5], [7, 7], [0, 7]], [[5, 7], [10, 14]]],
  T: [[[0, 0], [10, 0]], [[5, 0], [5, 14]]],
  U: [[[0, 0], [0, 11], [3, 14], [7, 14], [10, 11], [10, 0]]],
  W: [[[0, 0], [2, 14], [5, 6], [8, 14], [10, 0]]],
  X: [[[0, 0], [10, 14]], [[10, 0], [0, 14]]],
  Y: [[[0, 0], [5, 7], [10, 0]], [[5, 7], [5, 14]]],
  2: [[[0, 3], [2, 0], [8, 0], [10, 3], [10, 5], [0, 14], [10, 14]]],
  3: [[[0, 1], [2, 0], [8, 0], [10, 2], [10, 5], [7, 7], [3, 7]], [[7, 7], [10, 9], [10, 12], [8, 14], [2, 14], [0, 13]]],
  4: [[[7, 14], [7, 0], [0, 10], [10, 10]]],
  5: [[[10, 0], [1, 0], [0, 6], [7, 6], [10, 8], [10, 12], [8, 14], [2, 14], [0, 12]]],
  6: [[[9, 1], [7, 0], [3, 0], [0, 4], [0, 11], [3, 14], [7, 14], [10, 11], [10, 9], [7, 7], [3, 7], [0, 9]]],
  7: [[[0, 0], [10, 0], [4, 14]]],
  8: [[[3, 7], [0, 5], [0, 2], [2, 0], [8, 0], [10, 2], [10, 5], [7, 7], [3, 7], [0, 9], [0, 12], [2, 14], [8, 14], [10, 12], [10, 9], [7, 7]]],
  9: [[[10, 5], [7, 7], [3, 7], [0, 5], [0, 2], [2, 0], [8, 0], [10, 3], [10, 10], [7, 14], [3, 14], [1, 13]]]
}
export const alphabet = Object.keys(glyphs).join('')

// Uniform in [a, b] from the CSPRNG (layout randomness need not be secret,
// but one source keeps the module simple).
const uniform = (a, b) => a + (b - a) * (randomInt(1 << 24) / (1 << 24))

// Split polylines into short pieces so the wave bends them smoothly.
function segments(lines, step = 2.5) {
  const out = []
  for (const line of lines) {
    for (let i = 1; i < line.length; i++) {
      const [x0, y0] = line[i - 1]
      const [x1, y1] = line[i]
      const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / step))
      for (let k = 0; k < n; k++) out.push([x0 + (x1 - x0) * k / n, y0 + (y1 - y0) * k / n, x0 + (x1 - x0) * (k + 1) / n, y0 + (y1 - y0) * (k + 1) / n])
    }
  }
  return out
}

// Coverage of one thick antialiased stroke set into a mask (max, not sum,
// so joints do not darken).
function stroke(mask, pieces, half) {
  for (const [ax, ay, bx, by] of pieces) {
    const x0 = Math.max(0, Math.floor(Math.min(ax, bx) - half - 1))
    const x1 = Math.min(width - 1, Math.ceil(Math.max(ax, bx) + half + 1))
    const y0 = Math.max(0, Math.floor(Math.min(ay, by) - half - 1))
    const y1 = Math.min(height - 1, Math.ceil(Math.max(ay, by) + half + 1))
    const dx = bx - ax
    const dy = by - ay
    const length2 = dx * dx + dy * dy || 1e-9
    for (let y = y0; y <= y1; y++) {
      for (let x = x0; x <= x1; x++) {
        const px = x + 0.5 - ax
        const py = y + 0.5 - ay
        const t = Math.max(0, Math.min(1, (px * dx + py * dy) / length2))
        const d = Math.hypot(px - t * dx, py - t * dy)
        const coverage = Math.max(0, Math.min(1, half + 0.5 - d))
        const index = y * width + x
        if (coverage > mask[index]) mask[index] = coverage
      }
    }
  }
}

function blend(pixels, mask, [r, g, b]) {
  for (let i = 0; i < mask.length; i++) {
    const a = mask[i]
    if (!a) continue
    pixels[i * 3] += (r - pixels[i * 3]) * a
    pixels[i * 3 + 1] += (g - pixels[i * 3 + 1]) * a
    pixels[i * 3 + 2] += (b - pixels[i * 3 + 2]) * a
    mask[i] = 0
  }
}

// The image for `answer`: RGB values in a Float32Array (width * height * 3).
export function render(answer) {
  const pixels = new Float32Array(width * height * 3)
  const mask = new Float32Array(width * height)
  // A light, slightly tinted background gradient.
  const base = [uniform(232, 248), uniform(232, 248), uniform(232, 248)]
  const tint = [uniform(-14, 14), uniform(-14, 14), uniform(-14, 14)]
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const f = x / width
      for (let c = 0; c < 3; c++) pixels[(y * width + x) * 3 + c] = base[c] + tint[c] * f
    }
  }
  // Background noise dots.
  for (let i = 0; i < 160; i++) {
    const index = randomInt(width * height)
    const shade = uniform(150, 215)
    for (let c = 0; c < 3; c++) pixels[index * 3 + c] = shade
  }
  const wave = { amplitude: uniform(1.2, 2.6), length: uniform(60, 110), phase: uniform(0, Math.PI * 2) }
  const bend = (x, y) => [x, y + wave.amplitude * Math.sin(2 * Math.PI * x / wave.length + wave.phase)]
  const pitch = (width - 24) / answer.length
  const colors = [[36, 59, 83], [87, 65, 110], [20, 92, 88], [128, 59, 54], [57, 75, 38], [40, 40, 48]]
  for (const [index, character] of [...answer].entries()) {
    const lines = glyphs[character]
    if (!lines) throw new Error('No glyph')
    const scale = uniform(2.25, 2.6)
    const angle = uniform(-0.3, 0.3)
    const shear = uniform(-0.18, 0.18)
    const cx = 12 + pitch * (index + 0.5) + uniform(-3, 3)
    const cy = height / 2 + uniform(-4, 4)
    const cos = Math.cos(angle)
    const sin = Math.sin(angle)
    const place = ([x, y]) => {
      const u = (x - 5 + shear * (y - 7)) * scale
      const v = (y - 7) * scale
      return bend(cx + u * cos - v * sin, cy + u * sin + v * cos)
    }
    const pieces = segments(lines).map(([x0, y0, x1, y1]) => [...place([x0, y0]), ...place([x1, y1])])
    stroke(mask, pieces, uniform(1.45, 1.85))
    blend(pixels, mask, colors[randomInt(colors.length)])
  }
  // Decoys: short strokes in text colors, thinner than any character.
  for (let i = 0; i < 8; i++) {
    const x = uniform(8, width - 8)
    const y = uniform(8, height - 8)
    const angle = uniform(0, Math.PI)
    const length = uniform(5, 11)
    stroke(mask, [[x, y, x + length * Math.cos(angle), y + length * Math.sin(angle)]], uniform(0.6, 0.9))
    blend(pixels, mask, colors[randomInt(colors.length)])
  }
  // Interference: thin curves across the text, in text-like colors.
  for (let i = 0; i < 3; i++) {
    const points = []
    const y0 = uniform(10, height - 10)
    const y1 = uniform(10, height - 10)
    const lift = uniform(-18, 18)
    for (let k = 0; k <= 24; k++) {
      const t = k / 24
      points.push([t * width, (1 - t) * (1 - t) * y0 + 2 * (1 - t) * t * (height / 2 + lift) + t * t * y1])
    }
    stroke(mask, segments([points], 8), uniform(0.55, 0.85))
    blend(pixels, mask, [uniform(70, 130), uniform(70, 130), uniform(70, 130)])
  }
  return pixels
}

const crcTable = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})
export function crc32(buffer) {
  let c = 0xffffffff
  for (const byte of buffer) c = crcTable[(c ^ byte) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

function chunk(type, data) {
  const head = Buffer.alloc(8)
  head.writeUInt32BE(data.length, 0)
  head.write(type, 4, 'latin1')
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), data])), 0)
  return Buffer.concat([head, data, crc])
}

// Truecolor 8-bit PNG, filter 0 on every row, no metadata chunks.
export function encodePng(pixels) {
  const raw = Buffer.alloc(height * (1 + width * 3))
  for (let y = 0; y < height; y++) {
    const row = y * (1 + width * 3)
    for (let i = 0; i < width * 3; i++) raw[row + 1 + i] = Math.max(0, Math.min(255, Math.round(pixels[y * width * 3 + i])))
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(width, 0)
  ihdr.writeUInt32BE(height, 4)
  ihdr.set([8, 2, 0, 0, 0], 8)
  return Buffer.concat([
    Buffer.from('89504e470d0a1a0a', 'hex'),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(raw, { level: 6 })),
    chunk('IEND', Buffer.alloc(0))
  ])
}

// Structural check of our own output before it reaches a browser: signature,
// exactly IHDR/IDAT/IEND with valid CRCs, the expected header, and image data
// that inflates to exactly the expected size.
export function validatePng(png) {
  if (!Buffer.isBuffer(png) || png.length < 57 || png.length > maxPng || png.subarray(0, 8).toString('hex') !== '89504e470d0a1a0a') return false
  const types = []
  let offset = 8
  let idat
  while (offset + 12 <= png.length) {
    const length = png.readUInt32BE(offset)
    const type = png.toString('latin1', offset + 4, offset + 8)
    if (offset + 12 + length > png.length) return false
    const data = png.subarray(offset + 8, offset + 8 + length)
    if (crc32(png.subarray(offset + 4, offset + 8 + length)) !== png.readUInt32BE(offset + 8 + length)) return false
    types.push(type)
    if (type === 'IHDR' && (length !== 13 || data.readUInt32BE(0) !== width || data.readUInt32BE(4) !== height || data.compare(Buffer.from([8, 2, 0, 0, 0]), 0, 5, 8, 13) !== 0)) return false
    if (type === 'IDAT') idat = data
    offset += 12 + length
  }
  if (offset !== png.length || types.join(',') !== 'IHDR,IDAT,IEND') return false
  try {
    const raw = inflateSync(idat, { maxOutputLength: height * (1 + width * 3) })
    return raw.length === height * (1 + width * 3) && [...Array(height).keys()].every(y => raw[y * (1 + width * 3)] === 0)
  } catch { return false }
}

// Same contract as generateCharacterCaptcha: the answer stays on the server;
// the browser gets only the raster image.
export function generateCharacterCaptchaJs() {
  const answer = Array.from({ length: 5 }, () => alphabet[randomInt(alphabet.length)]).join('')
  const png = encodePng(render(answer))
  if (!validatePng(png)) throw new Error('Invalid fallback CAPTCHA image')
  return { answer, publicData: { type: 'image', image: 'data:image/png;base64,' + png.toString('base64') } }
}
