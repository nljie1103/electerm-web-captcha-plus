import React, { useState, Input, Button, assetUrl } from './host.js'
import AltchaCaptcha from './altcha-captcha.jsx'
import NativeCaptcha from './native-captcha.jsx'
import TencentCaptcha from './tencent-captcha.jsx'
import GeeTestCaptcha from './geetest-captcha.jsx'
import CloudCaptcha from './cloud-captcha.jsx'
import { turnstileErrorText } from './turnstile-errors.js'

export function captchaParts (challenge) {
  return !challenge || challenge.type === 'none' ? [] : challenge.type === 'multiple' ? challenge.challenges : [challenge]
}
export const answerKey = part => part.answerKey || part.type
export function partComplete (part, answers) {
  if (part.type === 'image') return typeof answers.image === 'string' && /^[A-HJ-NP-Z2-9]{5}$/i.test(answers.image)
  if (part.type === 'slider') return Number.isInteger(answers.slider)
  return Object.hasOwn(answers, answerKey(part)) && !!answers[answerKey(part)] && typeof answers[answerKey(part)] === 'object'
}
const names = { image: ['Character CAPTCHA','字符验证码'], slider:['Slider','滑块'], altcha:['ALTCHA','ALTCHA'], tianai:['Tianai','天爱'], tencent:['Tencent Cloud','腾讯云'], geetest:['GeeTest GT4','极验 GT4'], turnstile:['Cloudflare Turnstile','Cloudflare Turnstile'], hcaptcha:['hCaptcha','hCaptcha'], recaptcha:['Google reCAPTCHA','Google reCAPTCHA'] }

function Slider ({part, value, setValue, lang, disabled}) {
  return <div style={{width:'100%',maxWidth:part.width}}>
    <div style={{position:'relative'}}>
      <img src={part.image} alt='' style={{width:'100%',display:'block'}} />
      <img src={part.piece} alt='' style={{position:'absolute',left:(100*(value||0)/part.width)+'%',top:(100*part.top/part.height)+'%',width:(100*part.pieceWidth/part.width)+'%'}} />
    </div>
    <input type='range' style={{width:'100%'}} aria-label={lang==='zh'?'滑动拼图至缺口':'Slide the puzzle piece into the gap'} min={0} max={part.width-part.pieceWidth} value={value||0} disabled={disabled} onChange={e=>setValue(Number(e.target.value))}/>
  </div>
}
export default function CaptchaGroup ({challenge, answers, setAnswers, lang, progress, disabled, onRefresh, onError}) {
  const zh=lang==='zh'
  const [drafts,setDrafts]=useState({})
  const parts=captchaParts(challenge).map(p=>progress?.replacements?.[answerKey(p)]||p)
  const update=(key,value)=>setAnswers(prev=>({...prev,[key]:value}))
  const clear=key=>setAnswers(prev=>{const next={...prev};delete next[key];return next})
  return <div style={{display:'grid',gap:10,width:'100%',minWidth:0}}>
    {parts.length>1&&<div role='status'>{zh?'必须完成全部验证码':'Complete every CAPTCHA'} · {progress?.verified.length||0}/{parts.length}</div>}
    {progress?.failed?<div role='alert'>{zh?'验证失败或已过期':'Verification failed or expired'}</div>:parts.map(part=>{
      const key=answerKey(part)
      const name=names[part.type]?.[zh?1:0]||part.type
      const error=code=>{clear(key);if(progress&&challenge.type==='multiple')progress.markPartFailed?.(key,code);else onError(code)}
      const common={challenge:part,lang,disabled,onProof:proof=>update(key,proof),onError:error,onReset:()=>clear(key),onRefresh,refreshLabel:zh?'刷新验证码':'Refresh verification'}
      let content
      if(progress?.verified.includes(key))content=<span role='status'>✓ {zh?'验证成功':'Verified'}</span>
      else if(progress?.pending===key)content=<span role='status'>{zh?'正在验证…':'Verifying…'}</span>
      else if(progress?.failedParts?.includes(key)||part.deferred)content=<><span>{turnstileErrorText(progress?.partErrors?.[key],lang)||(part.deferred?'':zh?'此项验证失败或过期':'This verification failed or expired')}</span><Button disabled={disabled||!!progress?.pending||!!progress?.retrying||progress?.retryAt>Date.now()} onClick={()=>{setDrafts(prev=>({...prev,[key]:undefined}));progress.retryPart(key)}}>{part.deferred?(zh?'点击进行验证':'Click to verify'):(zh?'重试此项':'Retry this CAPTCHA')}</Button></>
      else if(part.type==='image')content=<><img src={part.image} alt={name} style={{maxWidth:'100%',justifySelf:'center'}}/><Input aria-label={zh?'请输入图片中的字符':'Enter the characters in the image'} value={(progress?drafts[key]:answers[key])||''} autoComplete='off' maxLength={5} disabled={disabled} onChange={e=>progress?setDrafts(prev=>({...prev,[key]:e.target.value})):update(key,e.target.value)}/>{progress&&<Button disabled={disabled||!drafts[key]} onClick={()=>update(key,drafts[key])}>{zh?'验证':'Verify characters'}</Button>}</>
      else if(part.type==='slider')content=<><Slider part={part} lang={lang} disabled={disabled} value={progress?drafts[key]:answers[key]} setValue={v=>progress?setDrafts(prev=>({...prev,[key]:v})):update(key,v)}/>{progress&&<Button disabled={disabled||!Number.isInteger(drafts[key])} onClick={()=>update(key,drafts[key])}>{zh?'验证':'Verify slider'}</Button>}</>
      else if(part.type==='altcha')content=<AltchaCaptcha {...common}/>
      else if(part.type==='tencent')content=<TencentCaptcha {...common}/>
      else if(part.type==='geetest')content=<GeeTestCaptcha {...common}/>
      else if(part.type==='tianai')content=<CloudCaptcha {...common} verified={false}/>
      else content=<NativeCaptcha {...common} mode={document.documentElement.dataset.theme==='dark'?'dark':'light'}/>
      return <div key={part.id} style={{display:'grid',gap:6,width:'100%',minWidth:0}}><span style={{fontSize:12,opacity:.8}}>{name}{part.subtype?' · '+part.subtype:''}</span>{content}</div>
    })}
  </div>
}
