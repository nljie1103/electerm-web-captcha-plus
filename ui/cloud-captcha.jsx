import React from './host.js'
import CaptchaStatus from './captcha-status.jsx'
import { useEffect, useMemo, useRef, useState } from './host.js'
import { Button } from './host.js'
import { CheckCircleOutlined, SafetyOutlined, CloseOutlined } from './icons.jsx'
import { assetUrl } from './host.js'

// Tianai/Tencent/GeeTest retain opaque-origin frames. Only the native
// provider challenge is visible; the hosted wrapper is transparent.
function frameDocument (challenge, nonce, language) {
  const local = challenge.type === 'tianai'
  const assetBase = local ? new URL(assetUrl(''), window.location.origin).href : null
  const wasm = local && challenge.challenge?.type === 'POW' ? " 'wasm-unsafe-eval'" : ''
  const localCsp = local ? '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'' + wasm + ' ' + window.location.origin + '; style-src \'unsafe-inline\' ' + window.location.origin + '; img-src data: ' + window.location.origin + '; worker-src blob:; connect-src \'none\'; base-uri \'none\'; form-action \'none\'">' : ''
  const config = JSON.stringify({
    provider: challenge.type,
    id: challenge.captchaAppId || challenge.captchaId || challenge.sitekey,
    action: challenge.action,
    cdata: challenge.cdata,
    targetOrigin: ['turnstile', 'hcaptcha', 'recaptcha'].includes(challenge.type) ? window.location.origin : '*',
    nonce,
    language,
    tianai: challenge.type === 'tianai' ? challenge.challenge : null,
    assetBase
  }).replace(/</g, '\\u003c')
  return `<!doctype html><html><head><meta charset="utf-8">${localCsp}<meta name="viewport" content="width=device-width, initial-scale=1"><style>html,body{margin:0;background:transparent}body{font:14px system-ui;text-align:center}#start,#status{display:none}#tac-root{display:flex;justify-content:center;padding:2px 0}</style></head><body><button id="start" disabled></button><p id="status" role="status"></p><script>
const config = ${config};
const start = document.getElementById('start');
const status = document.getElementById('status');
start.textContent = config.language === 'zh' ? '开始验证' : 'Start verification';
let settled = false;
let timer;
const send = (kind, proof) => {
  if (settled) return;
  settled = true;
  clearTimeout(timer);
  start.disabled = true;
  parent.postMessage({nonce: config.nonce, kind, proof}, config.targetOrigin);
};
const fail = () => { status.textContent = config.language === 'zh' ? '验证加载失败，请刷新' : 'Verification unavailable; refresh'; send('error'); };
const ready = () => { if (!settled) { clearTimeout(timer); start.disabled = false; parent.postMessage({nonce: config.nonce, kind: 'ready'}, config.targetOrigin); } };
const launch = fn => () => {
  if (settled) return;
  try { fn(); } catch { fail(); }
};
const script = document.createElement('script');
if (config.provider === 'tianai') {
  const css = document.createElement('link');
  css.rel = 'stylesheet';
  css.href = new URL('css/tac.css', config.assetBase).href;
  document.head.appendChild(css);
}

script.src = new URL('js/tac.min.js', config.assetBase).href;
script.onerror = fail;
timer = setTimeout(fail, 15000);
script.onload = () => {
  if (settled) return;
  try {
    if (config.provider === 'tianai') {
      const root = document.createElement('div');
      root.id = 'tac-root';
      document.body.appendChild(root);
      const tacConfig = new CaptchaConfig({
        bindEl: '#tac-root',
        requestCaptchaDataUrl: 'unused',
        validCaptchaUrl: 'unused',
        btnRefreshFun: () => send('refresh'),
        btnCloseFun: () => send('cancel')
      });
      tacConfig.requestCaptchaData = () => Promise.resolve({code: 200, data: config.tianai});
      tacConfig.validCaptcha = (id, track) => {
        if (id !== config.tianai.id || !track || typeof track !== 'object') return fail();
        send('proof', track);
      };
      const tac = new TAC(tacConfig, {logoUrl: new URL('images/logo.png', config.assetBase).href});
      ready();
      launch(() => tac.init())();
    } else fail();
  } catch { fail(); }
};
document.head.appendChild(script);
</script></body></html>`
}

export default function CloudCaptcha ({ challenge, lang, disabled, onProof, onError, verified, refreshLabel, onRefresh }) {
  const frame = useRef(null)
  const nonce = useMemo(() => Array.from(window.crypto.getRandomValues(new Uint32Array(4)), n => n.toString(16).padStart(8, '0')).join(''), [challenge.id])
  const [failed, setFailed] = useState(false)
  const [opened, setOpened] = useState(false)
  const [loading, setLoading] = useState(false)
  const local = challenge.type === 'tianai'
  const handlers = useRef({ onProof, onError, onRefresh })
  handlers.current = { onProof, onError, onRefresh }
  useEffect(() => {
    setFailed(false)
    setLoading(local)
    setOpened(false)
    const receive = event => {
      if (event.source !== frame.current?.contentWindow || event.origin !== 'null' || event.data?.nonce !== nonce) return
      if (event.data.kind === 'refresh' && local) {
        handlers.current.onRefresh()
      } else if (event.data.kind === 'ready') {
        setLoading(false)
      } else if (event.data.kind === 'cancel') {
        setOpened(false)
        if (local) handlers.current.onError()
      } else if (event.data.kind === 'error') {
        setOpened(false)
        setFailed(true)
        handlers.current.onError(event.data.proof)
      } else if (event.data.kind === 'proof' && event.data.proof && typeof event.data.proof === 'object') {
        setOpened(false)
        handlers.current.onProof(event.data.proof)
      }
    }
    window.addEventListener('message', receive)
    const expiry = window.setTimeout(() => {
      setOpened(false)
      setFailed(true)
      handlers.current.onError()
    }, 120000)
    return () => {
      window.clearTimeout(expiry)
      window.removeEventListener('message', receive)
    }
  }, [nonce, local])
  useEffect(() => {
    if (!opened) return
    const close = event => { if (event.key === 'Escape') setOpened(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [opened])
  const doc = useMemo(() => local ? frameDocument(challenge, nonce, lang) : undefined, [challenge, nonce, lang, local])
  if (failed) return <CaptchaStatus type={challenge.type} lang={lang} state='failed' disabled={disabled} onClick={onRefresh} />
  if (verified) return <span className='plus-captcha-complete' role='status'><CheckCircleOutlined /> {lang === 'zh' ? '验证数据已提交' : 'Verification data submitted'}</span>
  if (local) return <div className='plus-tianai-widget'>{loading && <CaptchaStatus type='tianai' lang={lang} state='loading' />}<iframe className='plus-tianai-inline' ref={frame} title={lang === 'zh' ? '天爱验证码' : 'Tianai CAPTCHA'} sandbox='allow-scripts' srcDoc={doc} inert={disabled ? true : undefined} /></div>
  return null // Other providers use their native components.
}
