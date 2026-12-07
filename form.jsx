import CaptchaGroup, { captchaParts, partComplete } from './ui/captcha-group.jsx'
import useCaptchaVerification from './ui/use-captcha-verification.js'
import { setHost } from './ui/host.js'

export function createForm ({ React, Input, Button }) {
  const { useEffect, useRef, useState } = React
  return function VerificationForm ({ lang, text, busy, login, url }) {
    setHost({ React, Input, Button, url })
    const t = { ...text, ...labels[lang] }
    const zh = lang === 'zh'
    const [password, setPassword] = useState('')
    const [captcha, setCaptcha] = useState(null)
    const [answers, setAnswers] = useState({})
    const [pending, setPending] = useState(null)
    const [method, setMethod] = useState('totp')
    const [emailCode, setEmailCode] = useState('')
    const [totpCode, setTotpCode] = useState('')
    const [error, setError] = useState('')
    const [loading, setLoading] = useState(true)
    const [sending, setSending] = useState(false)
    const [retryAt, setRetryAt] = useState(0)
    const [retrySeconds, setRetrySeconds] = useState(0)
    useEffect(()=>{
      const tick=()=>setRetrySeconds(Math.max(0,Math.ceil((retryAt-Date.now())/1000)))
      tick();if(!retryAt)return
      const timer=setInterval(tick,250);return()=>clearInterval(timer)
    },[retryAt])
    const submitting = useRef(false)
    const generation = useRef(0)
    const staged = captcha && !['none', 'image'].includes(captcha.type)
    const progress = useCaptchaVerification(staged ? captcha : null, answers, setAnswers, () => setError('incorrectVerification'), () => setError('incorrectVerification'), url)
    async function refresh () {
      const version = ++generation.current
      setLoading(true)
      setCaptcha(null)
      setAnswers({})
      try {
        const res = await fetch(url('/api/login/challenge'), {
          method: 'POST', cache: 'no-store', headers: {'Content-Type':'application/json'},
          body: JSON.stringify({browser:true,refresh:true})
        })
        if (!res.ok) throw new Error()
        const data = await res.json()
        if(version!==generation.current)return
        setCaptcha(data)
      } catch {
        if(version===generation.current)setError('captchaUnavailable')
      } finally {
        if(version===generation.current)setLoading(false)
      }
    }
    useEffect(() => { refresh(); return () => { generation.current++ } }, [])
    function restart () {
      setPending(null); setPassword(''); setEmailCode(''); setTotpCode(''); setError(''); setMethod('totp'); refresh()
    }
    // Vendor scripts run on the login document. On success navigate to a fresh
    // document instead of initializing the authenticated terminal in this one.
    async function signIn (body) {
      try {
        const r=await fetch(url('/api/login'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
        if(r.status===202)return await r.json()
        if(r.status===401)return 'incorrectPassword'
        if(r.status===429){setRetryAt(Date.now()+Math.max(1,Math.min(86400,Number(r.headers.get('Retry-After'))||1))*1000);return 'tooManyAttempts'}
        if(!r.ok)return 'loginFailed'
        window.location.reload()
        return ''
      }catch{return 'loginFailed'}
    }
    const ready = captcha && (captcha.type==='none'||(staged?!!progress.receipt&&progress.expires>Date.now():captchaParts(captcha).every(p=>partComplete(p,answers))))
    async function submit (event) {
      event.preventDefault()
      if (busy || submitting.current || Date.now()<retryAt || (!pending && !ready)) return
      submitting.current = true
      setSending(true)
      setError('')
      try {
        const result = await signIn(pending
          ? { password, challengeId: pending.challengeId, emailCode, totpCode, mfaMethod:method }
          : { password, captchaId:captcha?.id, ...(staged?{captchaReceipt:progress.receipt}:{captchaAnswer:answers[captcha?.type]}) })
        if (typeof result === 'object' && result?.challengeId) {
          setPending(result);setCaptcha(null);setAnswers({})
        } else if (result) {
          setError(result === 'incorrectPassword' ? 'incorrectVerification' : result)
          if (!pending && result!=='tooManyAttempts') await refresh()
        }
      } finally { submitting.current = false;setSending(false) }
    }
    async function sendEmail () {
      if(submitting.current||busy||Date.now()<retryAt)return
      submitting.current=true;setSending(true);setError('')
      try{
        const result=await signIn({password,challengeId:pending.challengeId,mfaAction:'send-email'})
        if(typeof result==='object'&&result?.challengeId)setPending(result)
        else setError(result||'loginFailed')
      }finally{submitting.current=false;setSending(false)}
    }
    const codeInput = (label, value, update, recovery = false) => <Input aria-label={label} placeholder={label} value={value} inputMode={recovery ? 'text' : 'numeric'} autoComplete='one-time-code' required pattern={recovery ? '(?:[0-9]{6}|[a-f0-9]{32})' : '[0-9]{6}'} maxLength={recovery ? 32 : 6} onChange={e=>update(e.target.value)} />
    return <form onSubmit={submit} style={{display:'grid',gap:8,padding:8,minWidth:0}}>
      {!pending&&<div style={{display:'flex',width:'100%',gap:0,alignItems:'stretch'}}>
        <Input.Password style={{flex:1,minWidth:0,borderRadius:'4px 0 0 4px'}} aria-label={t.password} placeholder={t.password} value={password} autoComplete='current-password' required readOnly={busy||sending} onChange={e=>setPassword(e.target.value)}/>
        <Button htmlType='submit' aria-label={t.signIn} title={t.signIn} style={{borderRadius:'0 4px 4px 0',marginLeft:-1}} disabled={busy||sending||!ready||retrySeconds>0}>→</Button>
      </div>}
      {!pending&&captcha&&<CaptchaGroup key={captcha.id||'none'} challenge={captcha} answers={answers} setAnswers={setAnswers} lang={lang} progress={staged?progress:null} disabled={busy||sending||loading} onRefresh={refresh} onError={()=>{setError('incorrectVerification')}}/>}
      {!pending&&captcha?.ipWhitelisted&&<div role='status'>{zh?'当前 IP 已命中白名单，仅需登录密码':'Trusted IP matched. Only the login password is required.'}</div>}
      {!pending&&captcha?.type!=='none'&&<Button disabled={loading||busy||sending} onClick={()=>{setError('');refresh()}}>{t.refreshCaptcha}</Button>}
      {pending?.mode==='any'&&<select aria-label={zh?'验证方式':'Verification method'} value={method} onChange={e=>setMethod(e.target.value)}><option value='totp'>{t.totpCode}</option><option value='email'>{t.emailCode}</option></select>}
      {pending?.email&&(pending.mode!=='any'||method==='email')&&<>{pending.mode==='any'&&!pending.emailSent?<Button disabled={busy||sending||retrySeconds>0} onClick={sendEmail}>{zh?'发送邮箱验证码':'Send email code'}</Button>:codeInput(t.emailCode,emailCode,setEmailCode)}</>}
      {pending?.totp&&(pending.mode!=='any'||method==='totp')&&codeInput(pending.recovery ? (zh?'身份验证器或恢复码':'Authenticator or recovery code') : t.totpCode,totpCode,setTotpCode,pending.recovery)}
      {pending&&<Button htmlType='submit' type='primary' disabled={busy||sending||retrySeconds>0||(pending.mode==='any'&&method==='email'&&!pending.emailSent)}>{t.signIn}</Button>}
      {pending&&<Button disabled={busy||sending} onClick={restart}>{t.backToLogin}</Button>}
      {retrySeconds>0&&<div role='status'>{zh?'请等待 '+retrySeconds+' 秒再试':'Retry in '+retrySeconds+' seconds'}</div>}
      {error&&<div role='alert'>{t[error]||t.loginFailed||error}</div>}
    </form>
  }
}

const labels = {
  en: {
    captchaLabel: 'Enter the characters in the image',
    sliderLabel: 'Slide the puzzle piece into the gap',
    refreshCaptcha: 'Refresh verification',
    captchaUnavailable: 'Could not load verification. Refresh and try again.',
    emailCode: 'Email verification code',
    totpCode: 'Authenticator code',
    incorrectVerification: 'Incorrect or expired credentials or verification. Try again or restart sign-in.',
    backToLogin: 'Back to password sign-in'
  },
  zh: {
    captchaLabel: '请输入图片中的字符',
    sliderLabel: '滑动拼图至缺口',
    refreshCaptcha: '刷新验证码',
    captchaUnavailable: '验证码加载失败，请刷新重试。',
    emailCode: '邮箱验证码',
    totpCode: '身份验证器验证码',
    incorrectVerification: '凭据或验证码错误或过期，请重试或重新登录。',
    backToLogin: '返回密码登录'
  }
}
