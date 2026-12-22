import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createTianai } from '../captcha/tianai.js'

const env = { TIANAI_TOKEN: 'fixture-token-not-for-real-use-1234', TIANAI_URL: 'http://127.0.0.1:8081' }
const sample = { code: 200, data: { id: 'SLIDER_fixture', type: 'SLIDER', backgroundImage: 'data:image/png;base64,AAAA', backgroundImageWidth: 600, extra: 'not-public' } }
const json = value => new Response(JSON.stringify(value), { headers: { 'content-type': 'application/json' } })

test('Tianai uses fixed private service, bearer authentication and strict response validation', async () => {
  let calls = 0
  const provider = createTianai(env, async (url, options) => {
    assert.equal(url.origin, 'http://127.0.0.1:8081')
    assert.equal(options.headers.Authorization, 'Bearer ' + env.TIANAI_TOKEN)
    assert.equal(options.redirect, 'error')
    assert.equal(options.method, 'POST')
    calls++
    if (url.pathname === '/generate') {
      assert.deepEqual(JSON.parse(options.body), { type: 'SLIDER' })
      return json(sample)
    }
    assert.equal(url.pathname, '/verify')
    assert.deepEqual(JSON.parse(options.body), { id: 'SLIDER_fixture', data: { trackList: [] } })
    return json({ ok: true })
  })
  const generated = await provider.generate()
  assert.equal(generated.id, 'SLIDER_fixture')
  assert.equal(generated.data.extra, undefined)
  assert.equal(await provider.verify(generated.id, { trackList: [] }), true)
  assert.equal(await provider.verify(generated.id, { unexpected: true }), false)
  assert.equal(calls, 2)
  for (const url of ['https://example.com', 'http://127.0.0.1:8081/private', 'http://user:pass@127.0.0.1']) {
    assert.throws(() => createTianai({ ...env, TIANAI_URL: url }), /Invalid/)
  }
  assert.throws(() => createTianai({ ...env, TIANAI_TOKEN: 'short' }), /Invalid/)
  assert.throws(() => createTianai({ ...env, TIANAI_TYPE: 'unknown' }), /Invalid/)
})

test('Tianai denies malformed data, external image URLs and provider errors', async () => {
  await assert.rejects(createTianai(env, async () => json({ ...sample, data: { ...sample.data, backgroundImage: 'https://example.com/image' } })).generate(), /Invalid/)
  await assert.rejects(createTianai(env, async () => new Response('unavailable', { status: 503 })).generate(), /unavailable/)
  const broken = createTianai(env, async () => {
    throw new Error('offline')
  })
  // An outage is not a rejection: the engine must be able to tell them apart.
  await assert.rejects(broken.verify('SLIDER_fixture', {}), { name: 'ProviderUnavailable', code: 'network' })
  await assert.rejects(createTianai(env, async () => new Response('x', { status: 502 })).verify('SLIDER_fixture', {}), { name: 'ProviderUnavailable', code: 'http-502' })
  assert.equal(await createTianai(env, async () => json({ ok: 'true' })).verify('SLIDER_fixture', {}), false)
})
