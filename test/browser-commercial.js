import test from 'node:test'
import assert from 'node:assert/strict'
import { build } from 'esbuild'
import { fileURLToPath } from 'node:url'
import { requireTool } from './tools.js'

const { chromium } = requireTool('playwright')

const root = fileURLToPath(new URL('../', import.meta.url))
test('commercial widgets remain mounted throughout pending and successful server states', { timeout: 30000 }, async (t) => {
  const { outputFiles } = await build({stdin: {resolveDir: root, loader: 'jsx', contents:
    'import React,{useState,useEffect} from \'react\'; import {createRoot} from \'react-dom/client\'; import {setHost} from \'./ui/host.js\'; import CaptchaGroup from \'./ui/captcha-group.jsx\'; setHost({React,Button:p=><button {...p}/>,Input:p=><input {...p}/>,url:p=>p}); const challenge={id:\'fixture\',type:window.fixtureType,sitekey:\'fixture\',captchaAppId:\'fixture\',captchaId:\'fixture\'}; function App(){const [answers,setAnswers]=useState({});const [progress,setProgress]=useState({verified:[]});useEffect(()=>{window.fixtureProgress=setProgress},[]);return <CaptchaGroup challenge={challenge} answers={answers} setAnswers={setAnswers} progress={progress} lang=\'en\' mode=\'light\' labels={{refreshCaptcha:\'Refresh\'}} onError={()=>{window.fixtureErrors++}} onRefresh={()=>{}}/>} createRoot(document.getElementById(\'root\')).render(<App/>);'}, bundle: true, write: false, format: 'iife', loader: { '.png': 'dataurl' }, define: { 'process.env.NODE_ENV': '"production"' }})
  const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL, executablePath: process.env.CHROMIUM_PATH })
  t.after(() => browser.close())
  for (const type of ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha']) {
    const page = await browser.newPage()
    try {
      await page.setContent('<div id="root"></div>')
      await page.evaluate((type) => {
        window.fixtureType = type
        window.fixtureErrors = 0
        window.fixtureMounts = 0
        const mount = (root, callback) => {
          window.fixtureMounts++
          const button = document.createElement('button')
          button.textContent = 'Vendor widget'
          button.onclick = () => {
            button.textContent = 'Vendor success'
            callback()
          }
          root.append(button)
          window.fixtureOriginal = button
        }
        const render = (root, options) => {
          mount(root, () => options.callback('fixture-token'))
          return 1
        }
        window.turnstile = { render, remove() {} }
        window.hcaptcha = { render, remove() {} }
        window.grecaptcha = { enterprise: { render, reset() {} } }
        window.TencentCaptcha = function (root, _id, callback) {
          this.show = () => mount(root, () => callback({ ret: 0, ticket: 'fixture-ticket', randstr: 'fixture-rand' }))
          this.destroy = () => {}
        }
        window.initGeetest4 = (_options, callback) => {
          const widget = { onError() {}, onReady(fn) {
            this.ready = fn
          }, onSuccess(fn) { this.success = fn }, getValidate() {
            return { lot_number: 'fixture', captcha_output: 'fixture', pass_token: 'fixture', gen_time: 'fixture' }
          }, appendTo(root) {
            mount(root, () => this.success())
            this.ready()
          }, destroy() {} }
          callback(widget)
        }
      }, type)
      await page.route('https://turing.captcha.qcloud.com/**', route => route.fulfill({ contentType: 'application/javascript', body: '// fixture SDK already loaded' }))
      await page.addScriptTag({ content: outputFiles[0].text })
      const widget = page.getByRole('button', { name: 'Vendor widget' })
      await widget.waitFor()
      assert.equal(await page.locator('.plus-verification-card').count(), 0)
      await widget.click()
      await page.evaluate(type => window.fixtureProgress({ verified: [], pending: type }), type)
      await page.waitForFunction(() => document.querySelector('[inert]') !== null)
      assert.equal(await page.locator('.plus-verification-card').count(), 0)
      await page.evaluate(type => window.fixtureProgress({ verified: [type], pending: null }), type)
      await page.waitForFunction(() => document.querySelector('[inert]') !== null)
      assert.equal(await page.locator('.plus-verification-card').count(), 0)
      assert.equal(await page.evaluate(() => window.fixtureOriginal.isConnected && window.fixtureMounts === 1 && window.fixtureErrors === 0), true)
    } finally { await page.close() }
  }
})
