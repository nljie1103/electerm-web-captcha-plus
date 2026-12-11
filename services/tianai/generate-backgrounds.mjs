// Original procedural illustrations. No downloaded photography or external assets.
// Run from the repository root with the installed skia-canvas dependency.
import { Canvas } from 'skia-canvas'
import { mkdir } from 'node:fs/promises'
import { join } from 'node:path'
const dir = 'services/tianai/src/main/resources/plus-backgrounds'
await mkdir(dir, { recursive: true })
const palettes = [
  ['#254b79', '#81c5e2', '#d1b485', '#517b5e', '#344b40'],
  ['#38265c', '#ce99c0', '#f0b47d', '#85609b', '#3c435e'],
  ['#1d5351', '#95d3bb', '#f2ce75', '#659e91', '#27645d'],
  ['#a64728', '#f0be8a', '#e5c77a', '#8a6644', '#794738'],
  ['#335272', '#bbc9d8', '#e9eff4', '#66839b', '#334755'],
  ['#514a36', '#c4ae77', '#efe1ab', '#7f884e', '#455d3c'],
  ['#284264', '#9eb7d7', '#f5cc8e', '#54738c', '#22394b'],
  ['#773d50', '#e9a6a0', '#ffe0aa', '#aa7561', '#623d44'],
  ['#225b73', '#a4e4e7', '#e5dbaa', '#518c91', '#304c68'],
  ['#484359', '#c3b1dd', '#ebd5cf', '#927e9e', '#544968'],
  ['#5d4d28', '#d9ce85', '#e9ae5e', '#a67c44', '#6e6339'],
  ['#244f3f', '#b4d4a8', '#f2e6b4', '#5d9572', '#345e4a'],
  ['#463570', '#a4a3d6', '#f7c2c5', '#7677a5', '#433e67'],
  ['#375367', '#9dcac6', '#e2d6af', '#7c938a', '#3f625f'],
  ['#674332', '#d59a6e', '#e9b888', '#ac7350', '#644d47'],
  ['#29464b', '#8bb8c9', '#e4d8b8', '#62888d', '#314e55']
]
const W = 720
const H = 432
for (let index = 0; index < palettes.length; index++) {
  let state = (index + 1) * 92773
  const rand = () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0
    return state / 4294967296
  }
  const c = new Canvas(W, H)
  const g = c.getContext('2d')
  const [sky, light, sun, hill, near] = palettes[index]
  const gradient = g.createLinearGradient(0, 0, 0, H)
  gradient.addColorStop(0, sky)
  gradient.addColorStop(0.72, light)
  gradient.addColorStop(1, hill)
  g.fillStyle = gradient
  g.fillRect(0, 0, W, H)
  g.fillStyle = sun
  g.beginPath()
  g.arc(80 + rand() * 560, 55 + rand() * 80, 24 + rand() * 28, 0, Math.PI * 2)
  g.fill()
  for (let layer = 0; layer < 4; layer++) {
    g.fillStyle = [light, hill, sky, near][layer]
    g.beginPath()
    g.moveTo(-20, H)
    for (let x = -20; x <= W + 40; x += 30) {
      const y = 140 + layer * 57 + Math.sin(x / (45 + layer * 14) + index) * 32 + rand() * 35
      g.lineTo(x, y)
    }
    g.lineTo(W + 40, H)
    g.closePath()
    g.fill()
  }
  // Small structured foreground forms and textured detail keep the local
  // contrast needed by image-cut puzzles across the whole frame.
  for (let n = 0; n < 44; n++) {
    const x = rand() * W
    const y = 210 + rand() * 222
    const h = 8 + rand() * 40
    g.fillStyle = n % 3 === 0 ? sun : n % 3 === 1 ? hill : sky
    if (index % 3 === 0) {
      g.beginPath()
      g.moveTo(x, y - h)
      g.lineTo(x - h * 0.34, y)
      g.lineTo(x + h * 0.34, y)
      g.closePath()
      g.fill()
    } else if (index % 3 === 1) {
      g.fillRect(x, y - h, h * 0.45, h)
      g.fillStyle = light
      g.fillRect(x + 2, y - h + 3, 3, h * 0.22)
    } else {
      g.beginPath()
      g.ellipse(x, y, h * 0.35, h * 0.19, rand() * Math.PI, 0, Math.PI * 2)
      g.fill()
    }
  }
  for (let n = 0; n < 12500; n++) {
    g.fillStyle = rand() < 0.5 ? 'rgba(255,255,255,.08)' : 'rgba(0,0,0,.08)'
    g.fillRect(rand() * W, rand() * H, 1 + rand() * 3, 1 + rand() * 2)
  }
  await c.toFile(join(dir, 'background-' + String(index + 1).padStart(2, '0') + '.jpg'), { quality: 0.86 })
}
