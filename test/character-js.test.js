import { test } from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { alphabet, crc32, encodePng, generateCharacterCaptchaJs, height, render, validatePng, width } from '../captcha/character-js.js'
import { verifyCharacterCaptcha } from '../captcha/character.js'

const png = data => Buffer.from(data.image.split(',')[1], 'base64')

test('pure JavaScript CAPTCHA: valid bounded PNG, server-side answer only', () => {
  for (let i = 0; i < 50; i++) {
    const { answer, publicData } = generateCharacterCaptchaJs()
    assert.match(answer, /^[A-HJ-NP-Z2-9]{5}$/)
    assert.ok([...answer].every(c => alphabet.includes(c)))
    assert.deepEqual(Object.keys(publicData), ['type', 'image'])
    assert.match(publicData.image, /^data:image\/png;base64,[A-Za-z0-9+/=]+$/)
    const image = png(publicData)
    assert.equal(validatePng(image), true)
    assert.equal(image.readUInt32BE(16), width)
    assert.equal(image.readUInt32BE(20), height)
    assert.ok(image.length < 64 * 1024)
    // Exactly IHDR, IDAT, IEND: no text or metadata chunk could carry the answer.
    assert.equal(image.includes(Buffer.from('tEXt')) || image.includes(Buffer.from('iTXt')) || image.includes(Buffer.from('zTXt')), false)
    assert.equal(verifyCharacterCaptcha(answer, answer.toLowerCase()), true)
    assert.equal(verifyCharacterCaptcha(answer, answer.slice(1) + (answer[0] === 'A' ? 'C' : 'A')), false)
  }
})

test('pure JavaScript CAPTCHA: independent random answers without ambiguous letters', () => {
  const answers = new Set()
  const seen = new Set()
  for (let i = 0; i < 400; i++) {
    const { answer } = generateCharacterCaptchaJs()
    answers.add(answer)
    for (const c of answer) seen.add(c)
  }
  assert.ok(answers.size >= 399)
  assert.equal(seen.size, alphabet.length)
  for (const ambiguous of 'BGIOQSVZ01') assert.equal(alphabet.includes(ambiguous), false)
  assert.ok(alphabet.length ** 5 > 2 ** 23)
})

test('PNG validation rejects corrupted or oversized output', () => {
  const good = encodePng(render('A2C4E'))
  assert.equal(validatePng(good), true)
  const flipped = Buffer.from(good)
  flipped[40] ^= 0xff
  assert.equal(validatePng(flipped), false)
  assert.equal(validatePng(good.subarray(0, good.length - 4)), false)
  assert.equal(validatePng(Buffer.concat([good, Buffer.alloc(4)])), false)
  assert.equal(validatePng(Buffer.alloc(70 * 1024)), false)
  assert.equal(validatePng('not a buffer'), false)
  assert.equal(crc32(Buffer.from('IEND')), 0xae426082)
  assert.throws(() => render('AB0'), /No glyph/)
})

test('pure JavaScript CAPTCHA: bounded time and memory, concurrent use', async () => {
  const before = process.memoryUsage().heapUsed
  const start = process.hrtime.bigint()
  const results = await Promise.all(Array.from({ length: 100 }, async () => generateCharacterCaptchaJs()))
  const ms = Number(process.hrtime.bigint() - start) / 1e6
  assert.equal(new Set(results.map(r => r.answer)).size >= 99, true)
  assert.ok(ms / 100 < 40, `average ${ms / 100} ms`)
  assert.ok(process.memoryUsage().heapUsed - before < 64 * 1024 * 1024)
})

test('pure JavaScript CAPTCHA works with every native renderer and the network unavailable', () => {
  const blocker = 'data:text/javascript,' + encodeURIComponent(`
    export async function resolve(specifier, context, next) {
      if (/^(captcha-canvas|@napi-rs\\/canvas|skia-canvas|node-puzzle)(\\/|$)/.test(specifier)) throw new Error('native module unavailable: ' + specifier)
      return next(specifier, context)
    }`)
  const script = `
    import { register } from 'node:module'
    register(${JSON.stringify(blocker)})
    const net = await import('node:net')
    net.Socket.prototype.connect = () => { throw new Error('network disabled') }
    globalThis.fetch = () => { throw new Error('network disabled') }
    const native = await import(${JSON.stringify(new URL('../captcha/character.js', import.meta.url).href)})
    let nativeFailed = false
    try { await native.generateCharacterCaptcha() } catch { nativeFailed = true }
    const js = await import(${JSON.stringify(new URL('../captcha/character-js.js', import.meta.url).href)})
    const { answer, publicData } = js.generateCharacterCaptchaJs()
    console.log(JSON.stringify({ nativeFailed, ok: native.verifyCharacterCaptcha(answer, answer), image: publicData.image.length }))
  `
  const run = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
    cwd: fileURLToPath(new URL('..', import.meta.url)),
    encoding: 'utf8',
    // No fonts or font configuration either.
    env: { PATH: process.env.PATH, FONTCONFIG_FILE: '/nonexistent', FONTCONFIG_PATH: '/nonexistent', JAVA_HOME: '/nonexistent' }
  })
  assert.equal(run.status, 0, run.stderr)
  const result = JSON.parse(run.stdout.trim().split('\n').pop())
  assert.equal(result.nativeFailed, true)
  assert.equal(result.ok, true)
  assert.ok(result.image > 1000)
})

test('installation self-test reports both fallback renderers', () => {
  const script = fileURLToPath(new URL('../scripts/check-fallback.js', import.meta.url))
  const result = spawnSync(process.execPath, [script], { encoding: 'utf8', timeout: 60_000 })
  assert.equal(result.status, 0, result.stderr)
  assert.match(result.stdout, /^Fallback CAPTCHA self-test: native (ok|unavailable \([a-z-]+\)); pure JavaScript ok\n$/)
})
