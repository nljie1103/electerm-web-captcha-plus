"""Generate login UI from the pinned Plus source, with only host adaptations."""
import sys
sys.exit('Archived Electerm Web Plus synchronization tool. It must not be run: '
         'the current runtime sources are authoritative. See tools/legacy/README.md.')
from pathlib import Path
import sys
root=Path(sys.argv[1]).resolve()
import subprocess
assert subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()=='99667c8172daafbaaafae2b0c296789f0c3d9309', 'Use the pinned Plus commit or explicitly update the baseline.'
src=root/'src/client/simple-auth'
def read(n):return subprocess.check_output(['git','-C',str(root),'show','HEAD:src/client/simple-auth/'+n],text=True)
def put(n,s):Path(n).write_text(s)
def adapt(s):
    import re
    s=re.sub(r"import (\{[^}]+\}) from 'react'",r"import \1 from './host.js'",s)
    s=re.sub(r"import (\{[^}]+\}) from 'antd'",r"import \1 from './host.js'",s)
    s=s.replace("from '@ant-design/icons'","from './icons.jsx'")
    s=s.replace("window.et.basePath + '/plus-tianai/tac/images/logo.png'","assetUrl('images/logo.png')")
    return "import React from './host.js'\n"+s
for n in ['altcha-captcha.jsx','native-captcha.jsx','tencent-captcha.jsx','geetest-captcha.jsx','captcha-status.jsx','turnstile-errors.js','security-form-fields.js','login-i18n.js','login-state.js']:
    s=read(n)
    if n.endswith('.jsx'):s=adapt(s)
    if n=='captcha-status.jsx':
        s="import { assetUrl } from './host.js'\n"+s
        s=s.replace("const brands = { image:","const brands = { slider: 'CAPTCHA Plus', image:")
    if n=='security-form-fields.js':s=s.replace("  ['image',","  ['slider', 'Legacy slider', '旧版滑块'],\n  ['image',",1)
    put('ui/'+n,s)
for n in ['captcha-group.styl','web-login.styl','plus-security-settings.styl']:put('ui/'+n,read(n))
# Preserve only extension-specific legacy slider renderer.
s=adapt(read('captcha-group.jsx')).replace("import './captcha-group.styl'","import Slider from './legacy-slider.jsx'")
# The extension deliberately does not adopt the Plus experimental isolation renderer.
s=s.replace("import IsolatedTestCaptcha from './isolated-test-captcha.jsx'\n","").replace("isolatedTest = false, ","")
s=s.replace("                        : test && isolatedTest && ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'].includes(part.type)\n                          ? <IsolatedTestCaptcha challenge={part} lang={lang} mode={mode} disabled={disabled} verified={!!answers[answerKey(part)]} onProof={proof => update(answerKey(part), proof)} onError={code => error(answerKey(part), code)} />\n                          : part.type === 'tencent'","                        : part.type === 'tencent'")

s=s.replace("  if (part.type === 'image') return", "  if (part.type === 'slider') return Number.isInteger(answers.slider) && answers.slider >= 0 && answers.slider <= part.width - part.pieceWidth\n  if (part.type === 'image') return",1)
s=s.replace("  const [imageDraft, setImageDraft] = useState('')","  const [imageDraft, setImageDraft] = useState('')\n  const [sliderDraft, setSliderDraft] = useState(null)")
s=s.replace("part.deferred && part.type === 'tianai'","part.deferred && ['tianai','slider'].includes(part.type)").replace("<CaptchaStatus type='tianai' lang={lang} state='waiting'","<CaptchaStatus type={part.type} lang={lang} state='waiting'")
s=s.replace(": part.type === 'image'\n", """: part.type === 'slider'
                      ? <><Slider part={part} lang={lang} disabled={disabled} value={progress ? sliderDraft : answers.slider} setValue={v => progress ? setSliderDraft(v) : update('slider',v)} />{progress && <Button disabled={disabled || !partComplete(part,{slider:sliderDraft})} onClick={() => update('slider',sliderDraft)}>{lang==='zh'?'验证':'Verify slider'}</Button>}</>
                      : part.type === 'image'
""")
s=s.replace("if (part.type === 'image') setImageDraft('');","if (part.type === 'image') setImageDraft(''); if (part.type === 'slider') setSliderDraft(null);")
put('ui/captcha-group.jsx',s)
s=adapt(read('use-captcha-verification.js')).replace("import React from './host.js'\n","").replace("endpoint = '/api/login-captcha'","url, request = fetch").replace("fetch(window.et.url(endpoint + '/verify'),","request(url('/api/login/challenge'),").replace("fetch(window.et.url(endpoint),","request(url('/api/login/challenge'),").replace("JSON.stringify({ captchaId: id, part: key,","JSON.stringify({ action: 'verify', captchaId: id, part: key,")
put('ui/use-captcha-verification.js',s)
# The fixed local Tianai frame is an extension-specific adapter, not generated.
# Extract the actual native login state and JSX, not a separate implementation.
s=read('web-login.jsx')
state=s[s.index('  const [passwordVisible'):s.index('  // Shown while the auth check')]
state=state.replace("window.et.captchaType && window.et.captchaType !== 'none'","false").replace("  const [lang, setLang] = useState(loginLang)\n  const [mode, setMode] = useState(readLoginTheme)","  const mode = document.querySelector('.login-page')?.dataset.theme || 'dark'")
state=state.replace("  const t = loginText(lang)","  const t = loginText(lang)")
state=state.replace("() => refreshCaptcha(true))","() => refreshCaptcha(true), url)")
a=state.index("  useEffect(() => {\n    window.localStorage");b=state.index("  const refreshCaptcha",a);state=state[:a]+state[b:]
state=state.replace("window.et.url('/api/login-captcha')","url('/api/login/challenge')").replace("body: '{}'","body: JSON.stringify({browser:true,refresh:true})")
a=state.index("  useEffect(() => {\n    if (authChecked");b=state.index("  useEffect(() => {\n    if (refreshAfterCooldown",a);state=state[:a]+"  useEffect(() => { refreshCaptcha(true) }, [])\n\n"+state[b:]
state=state.replace("  const restart = (expired = false) => {","  const restart = (expired = false) => {\n    pendingPassword.current = ''")
state=state.replace("store.login({ challengeId: pending.challengeId, mfaAction: 'send-email' })","signIn({ password:pendingPassword.current, challengeId: pending.challengeId, mfaAction: 'send-email' })").replace("store.login(pending","signIn(pending").replace("? { challengeId: pending.challengeId, emailCode, totpCode,","? { password:pendingPassword.current, challengeId: pending.challengeId, emailCode, totpCode,").replace("store.loginRetryAfter","retryAfter.current").replace("store.loginCaptchaConsumed","captchaConsumed.current")
state=state.replace("        setPending(result)\n        setMfaMethod","        if (!pending) pendingPassword.current = password\n        setPending(result)\n        setMfaMethod")
state=state.replace("    submitting.current = true\n    setError('')","    submitting.current = true\n    setSending(true)\n    setError('')").replace("finally { submitting.current = false }","finally { submitting.current = false; setSending(false) }")
state=state.replace("      submitting.current = false\n    }","      submitting.current = false\n      setSending(false)\n    }")
jsx=s[s.index("        <div className='pd2x aligncenter'>"):s.index("\n\n        <div>\n          <Spin",s.index("        <div className='pd2x aligncenter'>"))]
jsx=jsx.replace("                {window.et.memberModeEnabled && <Button type='link' href={window.et.url('/member')}>{lang === 'zh' ? '普通用户登录（用户名和密码）' : 'Member sign-in (username and password)'}</Button>}\n","")
jsx=jsx.replace("aria-label={t.totpCode} placeholder={pending.recovery", "aria-label={t.totpCode} placeholder={pending.recovery")
# Official host requires password again during pending MFA. Store only in memory.
head="""// Generated from Plus web-login.jsx; official host adapter only.
import React, {setHost,useState,useEffect,useRef,Button,Input,Radio,Spin,Typography} from './ui/host.js'
import {ArrowRightOutlined,EyeOutlined,EyeInvisibleOutlined} from './ui/icons.jsx'
import CaptchaGroup from './ui/captcha-group.jsx'
import useCaptchaVerification from './ui/use-captcha-verification.js'
import {turnstileErrorText} from './ui/turnstile-errors.js'
import {loginText} from './ui/login-i18n.js'
import {canRefreshVerification,mfaExpiresAt,loginServiceError} from './ui/login-state.js'
import styles from './ui/login.css'
export function createForm(host) {
  return function PlusLogin({lang,busy,url}) {
    setHost({...host,url})
    const [sending,setSending]=useState(false)
    const logining=busy||sending, fetchingUser=false
    const pendingPassword=useRef('')
    const retryAfter=useRef(1)
    const captchaConsumed=useRef(false)
    useEffect(()=>{
      const node=document.createElement('style');node.textContent=styles
      document.head.append(node);return()=>{node.remove();pendingPassword.current=''}
    },[])
    async function signIn(body){
      try{
        const r=await fetch(url('/api/login'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        captchaConsumed.current=false
        if(r.status===202)return await r.json()
        if(!r.ok){
          const detail=await r.json().catch(()=>({}))
          captchaConsumed.current=detail?.captchaConsumed===true
          if(r.status===429){retryAfter.current=Math.max(1,Math.min(86400,Number(r.headers.get('Retry-After'))||1));return 'tooManyAttempts'}
          if(r.status===401)return detail?.error==='mfa-expired'?'mfaExpired':body.challengeId?'incorrectMfa':'incorrectPassword'
          if(r.status===503)return loginServiceError(detail?.error)
          return 'loginFailed'
        }
        pendingPassword.current='';window.location.reload();return ''
      }catch{return 'loginFailed'}
    }
"""
put('form.jsx',head+state+'\n    return (\n'+jsx+'\n    )\n  }\n}\n')
